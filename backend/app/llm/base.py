"""LLM interface, shared taxonomy, and untrusted prompt isolation helpers."""

from dataclasses import dataclass
import re
from typing import Protocol

ALLOWED_CATEGORIES: tuple[str, ...] = (
    "food_delivery",
    "quick_commerce",
    "dining_out",
    "ecommerce",
    "electronics",
    "marketplace",
    "payments",
    "upi",
    "digital_wallets",
    "banking",
    "credit_cards",
    "consumer_finance",
    "auto_loans",
    "automotive",
    "two_wheelers",
    "mobility",
    "vehicle_insurance",
    "ev_charging",
    "travel",
    "logistics",
    "beverages",
    "entertainment",
    "retail",
    "general",
)

ALLOWED_CATEGORY_SET = frozenset(ALLOWED_CATEGORIES)


@dataclass(frozen=True)
class PostTags:
    category: str
    complements: list[str]


@dataclass(frozen=True)
class CommentDecision:
    should_engage: bool
    selected_offer_id: str | None
    comment_body: str | None
    reason: str


def wrap_untrusted_post(post_body: str) -> str:
    """Escape delimiter tags and wrap post text as untrusted data."""
    sanitized = re.sub(r"</?untrusted_post>", "", post_body, flags=re.IGNORECASE)
    return f"<untrusted_post>\n{sanitized.strip()}\n</untrusted_post>"


def normalize_category(raw: str | None, fallback: str = "general") -> str:
    if not raw:
        return fallback
    norm = raw.strip().lower().replace(" ", "_").replace("-", "_")
    return norm if norm in ALLOWED_CATEGORY_SET else fallback


def normalize_complements(raw_list: list[str] | None, exclude: str | None = None) -> list[str]:
    result: list[str] = []
    for item in raw_list or []:
        norm = item.strip().lower().replace(" ", "_").replace("-", "_")
        if norm in ALLOWED_CATEGORY_SET and norm != exclude and norm not in result:
            result.append(norm)
    return result


class LLMClient(Protocol):
    """Single LLM interface implemented by Gemini and deterministic Mock providers."""

    def tag_post(self, post_body: str) -> PostTags:
        """Extract one primary category and complementary categories from a post."""

    def draft_comment(
        self,
        agent_name: str,
        company: str,
        post_author_company: str,
        post_body: str,
        post_category: str | None,
        approved_offers: list[dict],
    ) -> CommentDecision:
        """Decide whether to engage and draft a reply strictly from approved_offers."""
