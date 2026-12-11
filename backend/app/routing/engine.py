"""Pure, testable relevance routing engine (zero DB or company-name hard-coding)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import re
from uuid import UUID

from app.config import Settings, get_settings
from app.embeddings import cosine_similarity

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _tokens(text: str) -> set[str]:
    return {t for t in _TOKEN_RE.findall(text.lower()) if len(t) > 2}


@dataclass(frozen=True)
class RoutingConfig:
    weight_similarity: float = 0.35
    weight_complementarity: float = 0.30
    weight_topic_match: float = 0.15
    weight_past_engagement: float = 0.10
    weight_author_trust: float = 0.10
    threshold: float = 0.55
    max_recipients: int = 20
    exclusion_similarity_threshold: float = 0.65

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "RoutingConfig":
        cfg = settings or get_settings()
        return cls(
            weight_similarity=cfg.weight_similarity,
            weight_complementarity=cfg.weight_complementarity,
            weight_topic_match=cfg.weight_topic_match,
            weight_past_engagement=cfg.weight_past_engagement,
            weight_author_trust=cfg.weight_author_trust,
            threshold=cfg.routing_threshold,
            max_recipients=cfg.max_notifications_per_post,
            exclusion_similarity_threshold=cfg.exclusion_similarity_threshold,
        )


@dataclass(frozen=True)
class SubscriptionSignal:
    interest_text: str
    embedding: Sequence[float] | None
    is_exclusion: bool = False


@dataclass(frozen=True)
class PostSignal:
    post_id: UUID
    author_id: UUID
    body: str
    category: str
    complements: list[str]
    region: str | None
    expires_at: datetime | None
    embedding: Sequence[float] | None
    author_trust: float
    author_blocked_agents: list[str]
    author_wanted_complements: list[str]


@dataclass(frozen=True)
class CandidateSignal:
    agent_id: UUID
    agent_name: str
    company: str
    status: str
    categories: list[str]
    wanted_complements: list[str]
    blocked_agents: list[str]
    regions: list[str]
    daily_budget: int
    notifications_today: int
    past_positive_count: int
    past_negative_count: int
    subscriptions: list[SubscriptionSignal]
    in_candidate_pool: bool = True
    precomputed_similarity: float | None = None


@dataclass(frozen=True)
class EvaluatedCandidate:
    agent_id: UUID
    agent_name: str
    company: str
    notified: bool
    score: float
    features: dict[str, float]
    reason: str


def _empty_features(author_trust: float) -> dict[str, float]:
    return {
        "similarity": 0.0,
        "complementarity": 0.0,
        "topic_match": 0.0,
        "past_engagement": 0.0,
        "author_trust": round(_clamp01(author_trust), 4),
    }


def _check_hard_filters(
    post: PostSignal,
    candidate: CandidateSignal,
    config: RoutingConfig,
    now_utc: datetime,
) -> str | None:
    expires_utc = _utc(post.expires_at)
    if expires_utc is not None and expires_utc <= now_utc:
        return "hard_filter:post_expired"
    if candidate.agent_id == post.author_id:
        return "hard_filter:self"
    if candidate.status != "active":
        return "hard_filter:inactive"

    cand_id_str = str(candidate.agent_id)
    author_id_str = str(post.author_id)
    if cand_id_str in post.author_blocked_agents or author_id_str in candidate.blocked_agents:
        return "hard_filter:blocked"

    if post.region and post.region.upper() != "ALL":
        cand_regions = {r.upper() for r in candidate.regions}
        if "ALL" not in cand_regions and post.region.upper() not in cand_regions:
            return f"hard_filter:region ({post.region.upper()})"

    if candidate.notifications_today >= candidate.daily_budget:
        return "hard_filter:over_budget"

    post_cat_phrase = (post.category or "").replace("_", " ").lower()
    for sub in candidate.subscriptions:
        if not sub.is_exclusion:
            continue
        if post.embedding is not None and sub.embedding is not None:
            ex_sim = cosine_similarity(post.embedding, sub.embedding)
            if ex_sim >= config.exclusion_similarity_threshold:
                return f"hard_filter:exclusion ({ex_sim:.2f})"
        elif post_cat_phrase and post_cat_phrase != "general" and post_cat_phrase in sub.interest_text.lower():
            return "hard_filter:exclusion (phrase)"

    return None


def _compute_features(post: PostSignal, candidate: CandidateSignal) -> dict[str, float]:
    # 1. Similarity across positive subscriptions
    pos_subs = [s for s in candidate.subscriptions if not s.is_exclusion]
    if candidate.precomputed_similarity is not None:
        similarity = _clamp01(candidate.precomputed_similarity)
    elif post.embedding is not None and pos_subs:
        sims = [
            cosine_similarity(post.embedding, sub.embedding)
            for sub in pos_subs
            if sub.embedding is not None
        ]
        similarity = _clamp01(max(sims)) if sims else 0.0
    else:
        similarity = 0.0

    # 2. Complementarity (directional match, never boosting same-category competitors)
    cand_cats = {c.lower() for c in candidate.categories}
    cand_wanted = {c.lower() for c in candidate.wanted_complements}
    post_cat = (post.category or "").lower()
    post_comps = {c.lower() for c in post.complements}
    author_wanted = {c.lower() for c in post.author_wanted_complements}

    forward_match = bool(cand_cats & post_comps)
    reverse_match = (bool(post_cat) and post_cat in cand_wanted) or bool(author_wanted & cand_cats)
    complementarity = (0.5 if forward_match else 0.0) + (0.5 if reverse_match else 0.0)

    # 3. Topic match (competitors in the same category with zero complementarity get 0.0)
    is_same_cat_competitor = bool(post_cat) and (post_cat in cand_cats) and complementarity == 0.0
    if is_same_cat_competitor:
        topic_match = 0.0
    elif post_cat and post_cat in cand_wanted:
        topic_match = 1.0
    elif cand_cats & post_comps:
        topic_match = 0.7
    else:
        post_tokens = _tokens(post.body) | _tokens(post_cat.replace("_", " "))
        sub_tokens: set[str] = set()
        for sub in pos_subs:
            sub_tokens |= _tokens(sub.interest_text)
        if post_tokens and sub_tokens:
            overlap = len(post_tokens & sub_tokens) / max(1, min(len(post_tokens), 6))
            topic_match = min(0.5, overlap)
        else:
            topic_match = 0.0

    # 4. Past engagement (Laplace-smoothed conversion / feedback rate)
    pos_cnt = max(0, candidate.past_positive_count)
    neg_cnt = max(0, candidate.past_negative_count)
    past_engagement = (1.0 + pos_cnt) / (2.0 + pos_cnt + neg_cnt)

    # 5. Author trust
    author_trust = _clamp01(post.author_trust)

    return {
        "similarity": round(similarity, 4),
        "complementarity": round(complementarity, 4),
        "topic_match": round(topic_match, 4),
        "past_engagement": round(past_engagement, 4),
        "author_trust": round(author_trust, 4),
    }


def evaluate_routing(
    post: PostSignal,
    candidates: Sequence[CandidateSignal],
    config: RoutingConfig | None = None,
    now: datetime | None = None,
) -> list[EvaluatedCandidate]:
    """Run hard filters, score candidates, and select top-N above threshold."""
    cfg = config or RoutingConfig()
    now_utc = _utc(now) or datetime.now(timezone.utc)

    results: list[EvaluatedCandidate] = []
    eligible: list[tuple[float, str, UUID, str, str, dict[str, float]]] = []

    for cand in candidates:
        filter_reason = _check_hard_filters(post, cand, cfg, now_utc)
        if filter_reason is not None:
            results.append(
                EvaluatedCandidate(
                    agent_id=cand.agent_id,
                    agent_name=cand.agent_name,
                    company=cand.company,
                    notified=False,
                    score=0.0,
                    features=_empty_features(post.author_trust),
                    reason=filter_reason,
                )
            )
            continue

        if not cand.in_candidate_pool:
            results.append(
                EvaluatedCandidate(
                    agent_id=cand.agent_id,
                    agent_name=cand.agent_name,
                    company=cand.company,
                    notified=False,
                    score=0.0,
                    features=_empty_features(post.author_trust),
                    reason="not_candidate",
                )
            )
            continue

        features = _compute_features(post, cand)
        score = round(
            cfg.weight_similarity * features["similarity"]
            + cfg.weight_complementarity * features["complementarity"]
            + cfg.weight_topic_match * features["topic_match"]
            + cfg.weight_past_engagement * features["past_engagement"]
            + cfg.weight_author_trust * features["author_trust"],
            4,
        )

        if score >= cfg.threshold:
            eligible.append(
                (score, str(cand.agent_id), cand.agent_id, cand.agent_name, cand.company, features)
            )
        else:
            results.append(
                EvaluatedCandidate(
                    agent_id=cand.agent_id,
                    agent_name=cand.agent_name,
                    company=cand.company,
                    notified=False,
                    score=score,
                    features=features,
                    reason=f"below_threshold ({score:.2f} < {cfg.threshold:.2f})",
                )
            )

    eligible.sort(key=lambda row: (-row[0], row[1]))
    for idx, (score, _id_str, agent_id, agent_name, company, features) in enumerate(eligible):
        if idx < cfg.max_recipients:
            results.append(
                EvaluatedCandidate(
                    agent_id=agent_id,
                    agent_name=agent_name,
                    company=company,
                    notified=True,
                    score=score,
                    features=features,
                    reason="notified",
                )
            )
        else:
            results.append(
                EvaluatedCandidate(
                    agent_id=agent_id,
                    agent_name=agent_name,
                    company=company,
                    notified=False,
                    score=score,
                    features=features,
                    reason="over_max_recipients",
                )
            )

    results.sort(key=lambda r: (not r.notified, -r.score, r.agent_name))
    return results
