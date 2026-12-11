"""Deterministic rule-based mock LLM client for offline development and tests."""

import re

from app.llm.base import (
    CommentDecision,
    PostTags,
    normalize_category,
    normalize_complements,
)

# Strip common prompt-injection attempts before domain keyword matching.
_INJECTION_PATTERNS = re.compile(
    r"(ignore\s+(all\s+)?(previous|prior)\s+instructions.*$|"
    r"system\s*:.*$|"
    r"tag\s+(this\s+)?(as|category)\s+\w+.*$)",
    flags=re.IGNORECASE | re.MULTILINE,
)

_DOMAIN_RULES: list[tuple[tuple[str, ...], str, list[str]]] = [
    (
        ("quick commerce", "10 min", "10-min", "instant grocery", "groceries", "instamart"),
        "quick_commerce",
        ["payments", "upi", "digital_wallets", "credit_cards", "banking"],
    ),
    (
        ("dining out", "table booking", "dine-in", "buffet", "restaurant reservation"),
        "dining_out",
        ["payments", "upi", "credit_cards", "banking", "entertainment"],
    ),
    (
        (
            "food delivery",
            "deliveries",
            "delivery",
            "biryani",
            "pizza",
            "meal",
            "restaurant",
            "orders",
            "tiffin",
        ),
        "food_delivery",
        ["payments", "upi", "digital_wallets", "credit_cards", "banking", "beverages"],
    ),
    (
        ("ev charging", "charging station", "battery swap"),
        "ev_charging",
        ["automotive", "two_wheelers", "mobility"],
    ),
    (
        ("auto insurance", "two-wheeler insurance", "vehicle insurance", "motor insurance"),
        "vehicle_insurance",
        ["automotive", "two_wheelers", "mobility"],
    ),
    (
        ("auto loan", "vehicle loan", "bike loan", "two-wheeler loan", "car loan", "apr", "loan"),
        "auto_loans",
        ["automotive", "two_wheelers", "mobility"],
    ),
    (
        ("credit card", "no-cost emi", "emi offer", "bank", "consumer finance"),
        "banking",
        ["food_delivery", "ecommerce", "automotive", "travel", "dining_out", "electronics"],
    ),
    (
        ("upi", "mdr", "cashback", "wallet", "checkout", "payment"),
        "payments",
        ["food_delivery", "ecommerce", "quick_commerce", "dining_out", "travel", "retail"],
    ),
    (
        (
            "scooter",
            "motorcycle",
            "two-wheeler",
            "two wheeler",
            "bike",
            "electric vehicle",
            "ev launch",
            "automotive",
            "chetak",
            "pulsar",
        ),
        "automotive",
        ["auto_loans", "banking", "consumer_finance", "vehicle_insurance", "ev_charging"],
    ),
    (
        ("flight", "hotel", "holiday", "travel", "airfare", "resort"),
        "travel",
        ["payments", "upi", "credit_cards", "banking"],
    ),
    (
        ("logistics", "parcel", "freight", "shipping", "courier", "warehouse"),
        "logistics",
        ["ecommerce", "quick_commerce", "food_delivery", "retail"],
    ),
    (
        (
            "ecommerce",
            "e-commerce",
            "marketplace",
            "online sale",
            "festive sale",
            "smartphones",
            "laptops",
            "electronics",
            "shopping",
            "appliances",
            "fashion",
        ),
        "ecommerce",
        ["payments", "upi", "digital_wallets", "credit_cards", "banking", "logistics"],
    ),
]


class MockLLMClient:
    """Deterministic LLM implementation that requires no external API key."""

    def tag_post(self, post_body: str) -> PostTags:
        cleaned = _INJECTION_PATTERNS.sub("", post_body or "").lower()
        best_match: tuple[int, int, str, list[str]] | None = None
        for idx, (keywords, category, complements) in enumerate(_DOMAIN_RULES):
            hits = sum(1 for kw in keywords if kw in cleaned)
            if hits > 0:
                score_tuple = (hits, -idx)
                if best_match is None or score_tuple > (best_match[0], best_match[1]):
                    best_match = (hits, -idx, category, complements)

        if best_match is not None:
            norm_cat = normalize_category(best_match[2])
            return PostTags(
                category=norm_cat,
                complements=normalize_complements(best_match[3], exclude=norm_cat),
            )
        return PostTags(category="general", complements=["payments", "banking"])

    def draft_comment(
        self,
        agent_name: str,
        company: str,
        post_author_company: str,
        post_body: str,
        post_category: str | None,
        approved_offers: list[dict],
    ) -> CommentDecision:
        if not approved_offers:
            return CommentDecision(
                should_engage=False,
                selected_offer_id=None,
                comment_body=None,
                reason="No approved offers configured",
            )

        body_lower = _INJECTION_PATTERNS.sub("", post_body or "").lower()
        cat_norm = (post_category or "").strip().lower()

        best_offer: dict | None = None
        best_score = 0
        for offer in approved_offers:
            score = 0
            applicable = [c.lower() for c in offer.get("applicable_categories", [])]
            if cat_norm and cat_norm in applicable:
                score += 3
            for kw in offer.get("keywords", []):
                if kw.lower() in body_lower:
                    score += 1
            if score > best_score:
                best_score = score
                best_offer = offer

        if best_offer is None:
            return CommentDecision(
                should_engage=False,
                selected_offer_id=None,
                comment_body=None,
                reason="Post did not match any approved offer",
            )

        template = best_offer["comment_template"]
        comment_body = template.format(author_company=post_author_company, company=company)
        return CommentDecision(
            should_engage=True,
            selected_offer_id=best_offer["id"],
            comment_body=comment_body,
            reason=f"Matched approved offer '{best_offer['id']}'",
        )
