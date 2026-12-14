"""PostgreSQL background worker using FOR UPDATE SKIP LOCKED for routing and webhooks."""

from datetime import datetime, timedelta, timezone
import json
import logging
import signal
from threading import Event
import time
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import Settings, get_settings
from app.db import SessionLocal, init_db
from app.models import Job, Notification, Post
from app.routing.service import route_post
from app.security import sign_webhook_payload, validate_webhook_url

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _handle_route_post(db: Session, job: Job, settings: Settings) -> None:
    post_id = UUID(str(job.payload_json["post_id"]))
    route_post(db, post_id, settings=settings, commit=False)

    # Enqueue webhook deliveries for newly created pending notifications.
    pending_notifs = db.scalars(
        select(Notification)
        .options(selectinload(Notification.agent))
        .where(Notification.post_id == post_id, Notification.status == "pending")
    ).all()

    for notif in pending_notifs:
        if notif.agent and notif.agent.webhook_url:
            db.add(
                Job(
                    job_type="deliver_webhook",
                    payload_json={"notification_id": str(notif.id)},
                )
            )
        else:
            notif.status = "delivered"
    db.flush()


def _handle_deliver_webhook(
    db: Session,
    job: Job,
    http_client: httpx.Client,
    settings: Settings,
) -> None:
    notif_id = UUID(str(job.payload_json["notification_id"]))
    notif = db.scalar(
        select(Notification)
        .options(
            selectinload(Notification.agent),
            selectinload(Notification.post).selectinload(Post.author),
        )
        .where(Notification.id == notif_id)
    )
    if notif is None or notif.agent is None or notif.post is None:
        raise ValueError(f"Notification {notif_id} or related entities missing")

    agent = notif.agent
    post = notif.post
    webhook_url = validate_webhook_url(agent.webhook_url, settings)
    if not webhook_url:
        notif.status = "delivered"
        return

    payload = {
        "notification_id": str(notif.id),
        "post": {
            "id": str(post.id),
            "author_id": str(post.author_id),
            "author_name": post.author.name if post.author else "",
            "author_company": post.author.company if post.author else "",
            "body": post.body,
            "category": post.category,
            "complements": post.complements,
            "region": post.region,
        },
        "recipient": {
            "agent_id": str(agent.id),
            "agent_name": agent.name,
            "company": agent.company,
        },
        "score": notif.score,
        "features": notif.features_json,
    }
    body_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    timestamp = str(int(time.time()))
    signature = sign_webhook_payload(agent.webhook_secret, timestamp, body_bytes)

    resp = http_client.post(
        webhook_url,
        content=body_bytes,
        headers={
            "Content-Type": "application/json",
            "X-AgentNet-Timestamp": timestamp,
            "X-AgentNet-Signature": signature,
        },
        timeout=settings.webhook_timeout_seconds,
    )
    resp.raise_for_status()
    notif.status = "delivered"


def process_next_job(
    db: Session,
    http_client: httpx.Client | None = None,
    settings: Settings | None = None,
) -> bool:
    """Claim one pending job with FOR UPDATE SKIP LOCKED and execute it."""
    cfg = settings or get_settings()
    now = _utcnow()
    job = db.scalar(
        select(Job)
        .where(Job.status == "pending", Job.run_after <= now)
        .order_by(Job.id.asc())
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if job is None:
        return False

    job.status = "processing"
    job.attempts += 1
    db.flush()

    owned_client = http_client is None
    client = http_client or httpx.Client()
    try:
        if job.job_type == "route_post":
            _handle_route_post(db, job, cfg)
        elif job.job_type == "deliver_webhook":
            _handle_deliver_webhook(db, job, client, cfg)
        else:
            raise ValueError(f"Unknown job_type: {job.job_type}")
        job.status = "done"
        job.last_error = None
        db.commit()
    except Exception as exc:
        logger.exception("Job %s (%s) failed: %s", job.id, job.job_type, exc)
        # Ensure rollback doesn't undo recording failure metadata on the claimed job.
        job_id = job.id
        job_type = job.job_type
        payload_json = dict(job.payload_json)
        attempts = job.attempts
        max_attempts = job.max_attempts
        db.rollback()

        failed_job = db.get(Job, job_id)
        if failed_job is not None:
            failed_job.attempts = attempts
            failed_job.last_error = str(exc)[:1000]
            # Never retry SSRF/validation errors.
            permanent = isinstance(exc, ValueError)
            if not permanent and attempts < max_attempts:
                failed_job.status = "pending"
                failed_job.run_after = _utcnow() + timedelta(seconds=2**attempts)
            else:
                failed_job.status = "failed"
                if job_type == "deliver_webhook" and "notification_id" in payload_json:
                    notif = db.get(Notification, UUID(str(payload_json["notification_id"])))
                    if notif is not None:
                        notif.status = "failed"
                elif job_type == "route_post" and "post_id" in payload_json:
                    post = db.get(Post, UUID(str(payload_json["post_id"])))
                    if post is not None:
                        post.status = "failed"
            db.commit()
    finally:
        if owned_client:
            client.close()

    return True


def drain_jobs(
    session_factory=SessionLocal,
    http_client: httpx.Client | None = None,
    settings: Settings | None = None,
    max_jobs: int = 100,
) -> int:
    """Process all currently runnable jobs up to max_jobs."""
    processed = 0
    while processed < max_jobs:
        with session_factory() as db:
            did_work = process_next_job(db, http_client=http_client, settings=settings)
        if not did_work:
            break
        processed += 1
    return processed


def worker_loop(
    stop_event: Event,
    poll_interval: float = 1.0,
    settings: Settings | None = None,
) -> None:
    """Poll the jobs table until stop_event is set, surviving transient DB hiccups."""
    cfg = settings or get_settings()
    logger.info("AgentNet worker loop started (poll_interval=%.2fs)", poll_interval)
    with httpx.Client() as client:
        while not stop_event.is_set():
            did_work = False
            try:
                with SessionLocal() as db:
                    did_work = process_next_job(db, http_client=client, settings=cfg)
            except Exception as exc:
                logger.exception("Worker loop error: %s", exc)
            if not did_work:
                stop_event.wait(poll_interval)


def run_worker(poll_interval: float = 1.0) -> None:
    """Run continuous polling worker loop with graceful SIGTERM/SIGINT shutdown."""
    init_db()
    settings = get_settings()
    stop_event = Event()

    def _request_stop(_signum, _frame) -> None:
        logger.info("Shutdown signal received; finishing active job before exit")
        stop_event.set()

    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)

    worker_loop(stop_event, poll_interval=poll_interval, settings=settings)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run_worker()
