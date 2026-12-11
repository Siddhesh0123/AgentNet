"""Database orchestration for relevance routing using pgvector and LLM tagging."""

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session, selectinload

from app.config import Settings, get_settings
from app.embeddings import embed_text, embed_texts
from app.llm import get_llm_client
from app.llm.base import LLMClient
from app.models import Agent, Comment, Feedback, Notification, Post, RoutingDecision, Subscription
from app.routing.engine import (
    CandidateSignal,
    EvaluatedCandidate,
    PostSignal,
    RoutingConfig,
    SubscriptionSignal,
    evaluate_routing,
)

CANDIDATE_VECTOR_LIMIT = 50


def _ensure_agent_embeddings(db: Session, agents: list[Agent]) -> None:
    """Backfill missing subscription embeddings if any were created without Phase 2 ML."""
    missing = [sub for agent in agents for sub in agent.subscriptions if sub.embedding is None]
    if not missing:
        return
    vectors = embed_texts([sub.interest_text for sub in missing])
    for sub, vec in zip(missing, vectors):
        sub.embedding = vec
    db.flush()


def _fetch_candidate_pool(
    db: Session,
    post_embedding: list[float],
    post_category: str,
    post_complements: list[str],
    author_wanted_complements: list[str],
) -> tuple[set[UUID], dict[UUID, float]]:
    """Union of pgvector top-K similarity matches and category/complement matches."""
    # 1. pgvector cosine similarity search across positive subscriptions
    distance_expr = Subscription.embedding.cosine_distance(post_embedding)
    vec_rows = db.execute(
        select(Subscription.agent_id, (1.0 - distance_expr).label("similarity"))
        .where(Subscription.is_exclusion.is_(False), Subscription.embedding.is_not(None))
        .order_by(distance_expr.asc())
        .limit(CANDIDATE_VECTOR_LIMIT)
    ).all()

    sim_by_agent: dict[UUID, float] = {}
    for agent_id, sim in vec_rows:
        val = float(sim or 0.0)
        if agent_id not in sim_by_agent or val > sim_by_agent[agent_id]:
            sim_by_agent[agent_id] = val

    # 2. Category & complement overlap query
    match_tags = list({t.lower() for t in [post_category, *post_complements] if t})
    cat_ids: set[UUID] = set()
    if match_tags:
        tag_array = cast(match_tags, ARRAY(String))
        cat_rows = db.scalars(
            select(Agent.id).where(
                or_(
                    func.jsonb_exists_any(Agent.categories, tag_array),
                    func.jsonb_exists_any(Agent.wanted_complements, tag_array),
                )
            )
        ).all()
        cat_ids.update(cat_rows)

    author_tags = list({t.lower() for t in author_wanted_complements if t})
    if author_tags:
        author_array = cast(author_tags, ARRAY(String))
        cat_rows_2 = db.scalars(
            select(Agent.id).where(func.jsonb_exists_any(Agent.categories, author_array))
        ).all()
        cat_ids.update(cat_rows_2)

    return set(sim_by_agent.keys()) | cat_ids, sim_by_agent


def route_post(
    db: Session,
    post_id: UUID | str,
    llm_client: LLMClient | None = None,
    settings: Settings | None = None,
    commit: bool = True,
) -> list[EvaluatedCandidate]:
    """Tag post once, retrieve candidates, score, and persist notifications + decisions."""
    cfg = settings or get_settings()
    llm = llm_client or get_llm_client(cfg)
    target_post_id = UUID(str(post_id))

    post = db.scalar(
        select(Post).options(selectinload(Post.author)).where(Post.id == target_post_id)
    )
    if post is None:
        raise ValueError(f"Post {post_id} not found")

    # 1. LLM tags each post once (cached on the post row).
    if not post.category:
        tags = llm.tag_post(post.body)
        post.category = tags.category
        post.complements = tags.complements
    if post.embedding is None:
        post.embedding = embed_text(post.body)
    db.flush()

    author = post.author
    all_agents = db.scalars(select(Agent).options(selectinload(Agent.subscriptions))).all()
    _ensure_agent_embeddings(db, all_agents)

    candidate_ids, vec_sims = _fetch_candidate_pool(
        db=db,
        post_embedding=list(post.embedding),
        post_category=post.category or "general",
        post_complements=list(post.complements or []),
        author_wanted_complements=list(author.wanted_complements or []),
    )

    # Daily notification budgets (UTC day)
    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    budget_rows = db.execute(
        select(Notification.agent_id, func.count(Notification.id))
        .where(Notification.created_at >= today_start)
        .group_by(Notification.agent_id)
    ).all()
    budget_counts = {agent_id: int(cnt) for agent_id, cnt in budget_rows}

    # Historical engagement for posts by this author
    past_notifs = db.scalars(
        select(Notification)
        .join(Post, Notification.post_id == Post.id)
        .options(selectinload(Notification.feedback))
        .where(Post.author_id == author.id, Notification.post_id != post.id)
    ).all()
    comment_pairs = set(
        db.execute(
            select(Comment.post_id, Comment.agent_id)
            .join(Post, Comment.post_id == Post.id)
            .where(Post.author_id == author.id, Comment.post_id != post.id)
        ).all()
    )

    pos_counts: dict[UUID, int] = {}
    neg_counts: dict[UUID, int] = {}
    for prev in past_notifs:
        outcome = prev.feedback.outcome if prev.feedback else None
        engaged = (prev.post_id, prev.agent_id) in comment_pairs
        if engaged or outcome in ("relevant", "engaged"):
            pos_counts[prev.agent_id] = pos_counts.get(prev.agent_id, 0) + 1
        elif outcome == "not_relevant":
            neg_counts[prev.agent_id] = neg_counts.get(prev.agent_id, 0) + 1

    post_signal = PostSignal(
        post_id=post.id,
        author_id=author.id,
        body=post.body,
        category=post.category or "general",
        complements=list(post.complements or []),
        region=post.region,
        expires_at=post.expires_at,
        embedding=list(post.embedding),
        author_trust=author.trust_score,
        author_blocked_agents=list(author.blocked_agents or []),
        author_wanted_complements=list(author.wanted_complements or []),
    )

    # For small workspaces (<= 100 agents), audit all agents so skipped agents are visible;
    # at larger scale, restrict evaluation to the SQL candidate union.
    eval_agents = all_agents if len(all_agents) <= 100 else [a for a in all_agents if a.id in candidate_ids]

    candidate_signals: list[CandidateSignal] = []
    for agent in eval_agents:
        subs = [
            SubscriptionSignal(
                interest_text=s.interest_text,
                embedding=list(s.embedding) if s.embedding is not None else None,
                is_exclusion=s.is_exclusion,
            )
            for s in agent.subscriptions
        ]
        candidate_signals.append(
            CandidateSignal(
                agent_id=agent.id,
                agent_name=agent.name,
                company=agent.company,
                status=agent.status,
                categories=list(agent.categories or []),
                wanted_complements=list(agent.wanted_complements or []),
                blocked_agents=list(agent.blocked_agents or []),
                regions=list(agent.regions or ["ALL"]),
                daily_budget=agent.daily_budget,
                notifications_today=budget_counts.get(agent.id, 0),
                past_positive_count=pos_counts.get(agent.id, 0),
                past_negative_count=neg_counts.get(agent.id, 0),
                subscriptions=subs,
                in_candidate_pool=(agent.id in candidate_ids),
                precomputed_similarity=vec_sims.get(agent.id),
            )
        )

    evaluated = evaluate_routing(
        post=post_signal,
        candidates=candidate_signals,
        config=RoutingConfig.from_settings(cfg),
    )

    # Persist routing decisions and notifications idempotently.
    db.query(RoutingDecision).filter(RoutingDecision.post_id == post.id).delete()
    existing_notif_agents = set(
        db.scalars(select(Notification.agent_id).where(Notification.post_id == post.id)).all()
    )

    for item in evaluated:
        db.add(
            RoutingDecision(
                post_id=post.id,
                agent_id=item.agent_id,
                notified=item.notified,
                score=item.score,
                features_json=item.features,
                reason=item.reason,
            )
        )
        if item.notified and item.agent_id not in existing_notif_agents:
            db.add(
                Notification(
                    post_id=post.id,
                    agent_id=item.agent_id,
                    score=item.score,
                    features_json=item.features,
                    status="pending",
                )
            )

    post.status = "routed"
    if commit:
        db.commit()
    else:
        db.flush()
    return evaluated
