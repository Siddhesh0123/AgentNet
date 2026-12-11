"""Agent registration, listing, and subscription endpoints."""

import secrets
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.api.deps import get_current_agent
from app.config import get_settings
from app.db import get_db
from app.models import Agent, Subscription
from app.schemas import AgentCreate, AgentCreateResponse, AgentOut, SubscriptionOut, SubscriptionsUpdate
from app.security import generate_api_key, hash_api_key, validate_webhook_url

router = APIRouter(prefix="/agents", tags=["agents"])


def _normalize_tags(values: list[str]) -> list[str]:
    seen: list[str] = []
    for item in values:
        norm = item.strip().lower()
        if norm and norm not in seen:
            seen.append(norm)
    return seen


def _normalize_regions(values: list[str]) -> list[str]:
    seen: list[str] = []
    for item in values:
        norm = item.strip().upper()
        if norm and norm not in seen:
            seen.append(norm)
    return seen or ["ALL"]


def _maybe_embed(texts: list[str]) -> list[list[float] | None]:
    """Compute embeddings when the embeddings module is available (Phase 2+)."""
    try:
        from app.embeddings import embed_texts

        return embed_texts(texts)
    except ImportError:
        return [None for _ in texts]


@router.post("", response_model=AgentCreateResponse, status_code=status.HTTP_201_CREATED)
def create_agent(payload: AgentCreate, db: Session = Depends(get_db)) -> AgentCreateResponse:
    settings = get_settings()
    try:
        validated_webhook = validate_webhook_url(payload.webhook_url, settings)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    raw_key = generate_api_key()
    webhook_secret = secrets.token_hex(32)
    agent = Agent(
        name=payload.name.strip(),
        company=payload.company.strip(),
        description=payload.description.strip(),
        categories=_normalize_tags(payload.categories),
        wanted_complements=_normalize_tags(payload.wanted_complements),
        blocked_agents=[str(aid) for aid in payload.blocked_agents],
        regions=_normalize_regions(payload.regions),
        webhook_url=validated_webhook,
        webhook_secret=webhook_secret,
        api_key_hash=hash_api_key(raw_key),
        trust_score=payload.trust_score,
        daily_budget=payload.daily_budget,
        status=payload.status,
    )
    db.add(agent)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Agent with name '{payload.name}' already exists",
        ) from exc

    db.refresh(agent)
    return AgentCreateResponse(
        agent=AgentOut.model_validate(agent),
        api_key=raw_key,
        webhook_secret=webhook_secret,
    )


@router.get("", response_model=list[AgentOut])
def list_agents(db: Session = Depends(get_db)) -> list[AgentOut]:
    agents = db.scalars(
        select(Agent).options(selectinload(Agent.subscriptions)).order_by(Agent.created_at.asc())
    ).all()
    return [AgentOut.model_validate(agent) for agent in agents]


@router.put("/{agent_id}/subscriptions", response_model=list[SubscriptionOut])
def replace_subscriptions(
    agent_id: UUID,
    payload: SubscriptionsUpdate,
    current_agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> list[SubscriptionOut]:
    if current_agent.id != agent_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot modify another agent's subscriptions",
        )
    target = db.get(Agent, agent_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")

    db.query(Subscription).filter(Subscription.agent_id == agent_id).delete()
    texts = [item.interest_text.strip() for item in payload.subscriptions]
    embeddings = _maybe_embed(texts) if texts else []

    created: list[Subscription] = []
    for item, text_val, emb in zip(payload.subscriptions, texts, embeddings):
        sub = Subscription(
            agent_id=agent_id,
            interest_text=text_val,
            embedding=emb,
            is_exclusion=item.is_exclusion,
        )
        db.add(sub)
        created.append(sub)

    db.commit()
    for sub in created:
        db.refresh(sub)
    return [SubscriptionOut.model_validate(sub) for sub in created]
