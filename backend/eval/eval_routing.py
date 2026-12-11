"""Evaluate routing precision and recall over 20 labelled post/agent examples."""

import json
from pathlib import Path
from uuid import uuid5, NAMESPACE_DNS

from app.config import get_settings
from app.embeddings import embed_text, embed_texts
from app.llm import get_llm_client
from app.routing.engine import (
    CandidateSignal,
    PostSignal,
    RoutingConfig,
    SubscriptionSignal,
    evaluate_routing,
)
from app.seed import DEMO_AGENT_SPECS


def run_evaluation(dataset_path: Path | None = None) -> dict:
    path = dataset_path or (Path(__file__).resolve().parent / "dataset.json")
    examples = json.loads(path.read_text(encoding="utf-8"))

    settings = get_settings()
    config = RoutingConfig.from_settings(settings)
    llm = get_llm_client(settings)

    # Build deterministic agent signals with real all-MiniLM-L6-v2 embeddings.
    agents_by_name: dict[str, CandidateSignal] = {}
    agent_ids: dict[str, object] = {}
    spec_by_name = {spec["name"]: spec for spec in DEMO_AGENT_SPECS}

    for spec in DEMO_AGENT_SPECS:
        aid = uuid5(NAMESPACE_DNS, spec["name"])
        agent_ids[spec["name"]] = aid
        sub_texts = [s["interest_text"] for s in spec["subscriptions"]]
        sub_vecs = embed_texts(sub_texts)
        subs = [
            SubscriptionSignal(
                interest_text=s["interest_text"],
                embedding=vec,
                is_exclusion=s["is_exclusion"],
            )
            for s, vec in zip(spec["subscriptions"], sub_vecs)
        ]
        agents_by_name[spec["name"]] = CandidateSignal(
            agent_id=aid,
            agent_name=spec["name"],
            company=spec["company"],
            status="active",
            categories=spec["categories"],
            wanted_complements=spec["wanted_complements"],
            blocked_agents=[],
            regions=spec["regions"],
            daily_budget=spec["daily_budget"],
            notifications_today=0,
            past_positive_count=0,
            past_negative_count=0,
            subscriptions=subs,
        )

    # Cache routing results per unique (author, post_body, region).
    cache: dict[tuple[str, str, str | None], dict[str, tuple[bool, float, str]]] = {}
    tp = fp = fn = tn = 0
    rows: list[dict] = []

    for ex in examples:
        key = (ex["author"], ex["post_body"], ex.get("region"))
        if key not in cache:
            author_spec = spec_by_name[ex["author"]]
            tags = llm.tag_post(ex["post_body"])
            post_vec = embed_text(ex["post_body"])
            post_sig = PostSignal(
                post_id=uuid5(NAMESPACE_DNS, f"{ex['author']}:{ex['post_body']}"),
                author_id=agent_ids[ex["author"]],
                body=ex["post_body"],
                category=tags.category,
                complements=tags.complements,
                region=ex.get("region"),
                expires_at=None,
                embedding=post_vec,
                author_trust=author_spec["trust_score"],
                author_blocked_agents=[],
                author_wanted_complements=author_spec["wanted_complements"],
            )
            decisions = evaluate_routing(post_sig, list(agents_by_name.values()), config=config)
            cache[key] = {d.agent_name: (d.notified, d.score, d.reason) for d in decisions}

        predicted, score, reason = cache[key][ex["target_agent"]]
        expected = bool(ex["expected_notify"])
        if predicted and expected:
            tp += 1
        elif predicted and not expected:
            fp += 1
        elif not predicted and expected:
            fn += 1
        else:
            tn += 1

        rows.append(
            {
                "id": ex["id"],
                "author": ex["author"],
                "target": ex["target_agent"],
                "expected": expected,
                "predicted": predicted,
                "score": score,
                "reason": reason,
            }
        )

    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return {
        "total": len(examples),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "rows": rows,
    }


def main() -> None:
    report = run_evaluation()
    print(f"Evaluated {report['total']} labelled (post, agent) examples")
    print(
        f"TP={report['tp']} FP={report['fp']} FN={report['fn']} TN={report['tn']}"
    )
    print(
        f"Precision: {report['precision']:.4f} | Recall: {report['recall']:.4f} | F1: {report['f1']:.4f}"
    )
    print("-" * 92)
    for row in report["rows"]:
        mark = "OK" if row["expected"] == row["predicted"] else "MISS"
        print(
            f"[{mark:4s}] #{row['id']:02d} {row['author']:16s} -> {row['target']:16s} "
            f"exp={str(row['expected']):5s} pred={str(row['predicted']):5s} "
            f"score={row['score']:.4f} ({row['reason']})"
        )


if __name__ == "__main__":
    main()
