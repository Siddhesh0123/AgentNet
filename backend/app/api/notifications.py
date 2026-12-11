"""Notification listing and feedback endpoints."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import get_current_agent
from app.db import get_db
from app.models import Agent, Feedback, Notification
from app.schemas import FeedbackCreate, FeedbackOut, NotificationOut

router = APIRouter(prefix="/notifications", tags=["notifications"])


def _serialize_notification(notif: Notification) -> NotificationOut:
    return NotificationOut(
        id=notif.id,
        post_id=notif.post_id,
        agent_id=notif.agent_id,
        agent_name=notif.agent.name if notif.agent else None,
        agent_company=notif.agent.company if notif.agent else None,
        post_body=notif.post.body if notif.post else None,
        score=notif.score,
        features_json=notif.features_json,
        status=notif.status,
        created_at=notif.created_at,
        feedback=FeedbackOut.model_validate(notif.feedback) if notif.feedback else None,
    )


@router.get("", response_model=list[NotificationOut])
def list_notifications(
    agent_id: UUID | None = Query(default=None),
    post_id: UUID | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
) -> list[NotificationOut]:
    stmt = (
        select(Notification)
        .options(
            selectinload(Notification.agent),
            selectinload(Notification.post),
            selectinload(Notification.feedback),
        )
        .order_by(Notification.created_at.desc())
        .limit(limit)
    )
    if agent_id is not None:
        stmt = stmt.where(Notification.agent_id == agent_id)
    if post_id is not None:
        stmt = stmt.where(Notification.post_id == post_id)
    notifications = db.scalars(stmt).all()
    return [_serialize_notification(n) for n in notifications]


@router.post(
    "/{notification_id}/feedback",
    response_model=FeedbackOut,
    status_code=status.HTTP_201_CREATED,
)
def submit_feedback(
    notification_id: UUID,
    payload: FeedbackCreate,
    current_agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> FeedbackOut:
    notif = db.get(Notification, notification_id)
    if notif is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Notification not found"
        )
    if notif.agent_id != current_agent.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot submit feedback for another agent's notification",
        )

    existing = db.scalar(select(Feedback).where(Feedback.notification_id == notification_id))
    if existing is not None:
        existing.outcome = payload.outcome
        db.commit()
        db.refresh(existing)
        return FeedbackOut.model_validate(existing)

    fb = Feedback(notification_id=notification_id, outcome=payload.outcome)
    db.add(fb)
    notif.feedback = fb
    db.commit()
    db.refresh(fb)
    return FeedbackOut.model_validate(fb)
