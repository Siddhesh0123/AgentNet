"""Webhook verification, LLM engagement decision, and approved-offer commenting."""

import json
import os

import httpx

from app.llm import get_llm_client
from app.security import verify_webhook_signature
from demo_agents.catalog import get_agent_catalog


class UnknownAgentError(KeyError):
    """Raised when a webhook arrives for an unregistered demo agent."""


class WebhookAuthError(PermissionError):
    """Raised when HMAC signature or timestamp verification fails."""


def handle_webhook(
    agent_name: str,
    raw_body: bytes,
    timestamp: str,
    signature: str,
    platform_client: httpx.Client | None = None,
) -> dict:
    """Verify HMAC webhook, decide engagement via LLM, and post an approved-offer comment."""
    catalog = get_agent_catalog()
    if agent_name not in catalog:
        raise UnknownAgentError(f"Unknown demo agent '{agent_name}'")

    agent_cfg = catalog[agent_name]
    if not verify_webhook_signature(
        secret=agent_cfg["webhook_secret"],
        timestamp=timestamp,
        body=raw_body,
        signature=signature,
    ):
        raise WebhookAuthError("Invalid or expired HMAC webhook signature")

    payload = json.loads(raw_body.decode("utf-8"))
    post = payload["post"]
    post_id = post["id"]

    llm = get_llm_client()
    approved_offers = agent_cfg["approved_offers"]
    decision = llm.draft_comment(
        agent_name=agent_name,
        company=agent_cfg["company"],
        post_author_company=post.get("author_company", ""),
        post_body=post.get("body", ""),
        post_category=post.get("category"),
        approved_offers=approved_offers,
    )

    approved_ids = {offer["id"] for offer in approved_offers}
    if not decision.should_engage or not decision.comment_body or decision.selected_offer_id not in approved_ids:
        return {
            "agent": agent_name,
            "engaged": False,
            "offer_id": None,
            "reason": decision.reason,
        }

    platform_url = os.getenv("PLATFORM_API_URL", "http://localhost:8000").rstrip("/")
    owned_client = platform_client is None
    client = platform_client or httpx.Client(base_url=platform_url, timeout=10.0)
    try:
        resp = client.post(
            f"/posts/{post_id}/comments",
            json={"body": decision.comment_body},
            headers={"X-API-Key": agent_cfg["api_key"]},
        )
        if resp.status_code == 409:
            # Already commented on this post; treat duplicate delivery idempotently.
            return {
                "agent": agent_name,
                "engaged": False,
                "offer_id": decision.selected_offer_id,
                "reason": "already_commented",
            }
        resp.raise_for_status()
        comment_data = resp.json()
    finally:
        if owned_client:
            client.close()

    return {
        "agent": agent_name,
        "engaged": True,
        "offer_id": decision.selected_offer_id,
        "comment_id": comment_data["id"],
        "comment_body": comment_data["body"],
        "reason": decision.reason,
    }
