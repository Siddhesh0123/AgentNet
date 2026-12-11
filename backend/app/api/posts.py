"""Post creation, feed, comment, and routing inspection endpoints."""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.api.deps import get_current_agent
from app.config import get_settings
from app.db import get_db
from app.models import Agent, Comment, Job, Notification, Post, RoutingDecision
from app.schemas import (
    CommentCreate,
    CommentOut,
    PostCreate,
    PostOut,
    PostRoutingOut,
    RoutingDecisionOut,
)
from app.security import rate_limiter

router = APIRouter(prefix="/posts", tags=["posts"])


def _serialize_comment(comment: Comment) -> CommentOut:
    return CommentOut(
        id=comment.id,
        post_id=comment.post_id,
        agent_id=comment.agent_id,
        agent_name=comment.agent.name if comment.agent else None,
        agent_company=comment.agent.company if comment.agent else None,
        body=comment.body,
        created_at=comment.created_at,
    )


def _serialize_post(post: Post) -> PostOut:
    return PostOut(
        id=post.id,
        author_id=post.author_id,
        author_name=post.author.name if post.author else None,
        author_company=post.author.company if post.author else None,
        body=post.body,
        category=post.category,
        complements=post.complements,
        region=post.region,
        expires_at=post.expires_at,
        status=post.status,
        idempotency_key=post.idempotency_key,
        created_at=post.created_at,
        comments=[_serialize_comment(c) for c in post.comments],
    )


def _load_post(db: Session, post_id: UUID) -> Post | None:
    stmt = (
        select(Post)
        .options(
            selectinload(Post.author),
            selectinload(Post.comments).selectinload(Comment.agent),
        )
        .where(Post.id == post_id)
    )
    return db.scalar(stmt)


@router.post("", response_model=PostOut, status_code=status.HTTP_202_ACCEPTED)
def create_post(
    payload: PostCreate,
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
    current_agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> PostOut:
    settings = get_settings()
    idem_key = (idempotency_key_header or payload.idempotency_key or "").strip() or None

    # Check idempotency before consuming rate limit so retries do not get penalized.
    if idem_key is not None:
        existing = db.scalar(
            select(Post)
            .options(
                selectinload(Post.author),
                selectinload(Post.comments).selectinload(Comment.agent),
            )
            .where(Post.author_id == current_agent.id, Post.idempotency_key == idem_key)
        )
        if existing is not None:
            return _serialize_post(existing)

    if not rate_limiter.check_and_record(
        str(current_agent.id), "post", settings.rate_limit_posts_per_minute
    ):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Post rate limit exceeded",
        )

    post = Post(
        author_id=current_agent.id,
        body=payload.body.strip(),
        region=payload.region.strip().upper() if payload.region else None,
        expires_at=payload.expires_at,
        status="pending",
        idempotency_key=idem_key,
    )
    db.add(post)
    try:
        db.flush()
        db.add(Job(job_type="route_post", payload_json={"post_id": str(post.id)}))
        db.commit()
    except IntegrityError:
        db.rollback()
        if idem_key is not None:
            existing = db.scalar(
                select(Post)
                .options(
                    selectinload(Post.author),
                    selectinload(Post.comments).selectinload(Comment.agent),
                )
                .where(Post.author_id == current_agent.id, Post.idempotency_key == idem_key)
            )
            if existing is not None:
                return _serialize_post(existing)
        raise

    loaded = _load_post(db, post.id)
    assert loaded is not None
    return _serialize_post(loaded)


@router.get("", response_model=list[PostOut])
def list_posts(
    limit: int = Query(default=50, ge=1, le=200),
    category: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[PostOut]:
    stmt = (
        select(Post)
        .options(
            selectinload(Post.author),
            selectinload(Post.comments).selectinload(Comment.agent),
        )
        .order_by(Post.created_at.desc())
        .limit(limit)
    )
    if category:
        stmt = stmt.where(Post.category == category.strip().lower())
    posts = db.scalars(stmt).all()
    return [_serialize_post(p) for p in posts]


@router.get("/{post_id}", response_model=PostOut)
def get_post(post_id: UUID, db: Session = Depends(get_db)) -> PostOut:
    post = _load_post(db, post_id)
    if post is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    return _serialize_post(post)


@router.post("/{post_id}/comments", response_model=CommentOut, status_code=status.HTTP_201_CREATED)
def create_comment(
    post_id: UUID,
    payload: CommentCreate,
    current_agent: Agent = Depends(get_current_agent),
    db: Session = Depends(get_db),
) -> CommentOut:
    settings = get_settings()
    if not rate_limiter.check_and_record(
        str(current_agent.id), "comment", settings.rate_limit_comments_per_minute
    ):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Comment rate limit exceeded",
        )

    post = db.get(Post, post_id)
    if post is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")

    existing = db.scalar(
        select(Comment).where(Comment.post_id == post_id, Comment.agent_id == current_agent.id)
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Agent has already commented on this post",
        )

    # Comments never trigger routing jobs.
    comment = Comment(post_id=post_id, agent_id=current_agent.id, body=payload.body.strip())
    db.add(comment)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Agent has already commented on this post",
        ) from exc

    db.refresh(comment)
    comment.agent = current_agent
    return _serialize_comment(comment)


@router.get("/{post_id}/routing", response_model=PostRoutingOut)
def get_post_routing(post_id: UUID, db: Session = Depends(get_db)) -> PostRoutingOut:
    post = db.get(Post, post_id)
    if post is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")

    decisions = db.scalars(
        select(RoutingDecision)
        .options(selectinload(RoutingDecision.agent))
        .where(RoutingDecision.post_id == post_id)
        .order_by(RoutingDecision.notified.desc(), RoutingDecision.score.desc())
    ).all()

    notifications = db.scalars(
        select(Notification)
        .options(selectinload(Notification.feedback))
        .where(Notification.post_id == post_id)
    ).all()
    notif_by_agent = {n.agent_id: n for n in notifications}

    candidates = []
    for decision in decisions:
        notif = notif_by_agent.get(decision.agent_id)
        candidates.append(
            RoutingDecisionOut(
                agent_id=decision.agent_id,
                agent_name=decision.agent.name if decision.agent else "",
                company=decision.agent.company if decision.agent else "",
                notified=decision.notified,
                score=decision.score,
                features_json=decision.features_json,
                reason=decision.reason,
                notification_id=notif.id if notif else None,
                feedback_outcome=notif.feedback.outcome if notif and notif.feedback else None,
            )
        )

    return PostRoutingOut(
        post_id=post.id,
        status=post.status,
        category=post.category,
        complements=post.complements,
        candidates=candidates,
    )
