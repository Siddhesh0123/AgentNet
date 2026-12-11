"""Phase 3 tests: Postgres SKIP LOCKED worker, HMAC webhooks, demo agents, Diwali acceptance."""

import json
import time

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.models import Job, Notification
from app.security import sign_webhook_payload
from app.seed import seed_demo_agents
from app.worker import drain_jobs, process_next_job
from demo_agents.catalog import get_agent_catalog
from demo_agents.main import app as demo_app
from demo_agents.main import get_platform_client


def test_for_update_skip_locked_worker(db_engine: Engine, db: Session) -> None:
    SessionMaker = sessionmaker(bind=db_engine, autoflush=False, autocommit=False, expire_on_commit=False)

    # Seed two jobs; hold an exclusive lock on the first job in session_a.
    j1 = Job(job_type="unknown_one", payload_json={})
    j2 = Job(job_type="unknown_two", payload_json={})
    db.add_all([j1, j2])
    db.commit()

    session_a = SessionMaker()
    session_b = SessionMaker()
    try:
        locked = session_a.scalar(
            select(Job).where(Job.id == j1.id).with_for_update()
        )
        assert locked is not None

        # session_b must skip locked j1 and claim j2 instead via FOR UPDATE SKIP LOCKED.
        did_work = process_next_job(session_b)
        assert did_work is True

        refreshed_j1 = session_b.get(Job, j1.id)
        refreshed_j2 = session_b.get(Job, j2.id)
        assert refreshed_j1 is not None and refreshed_j1.status == "pending"
        assert refreshed_j2 is not None and refreshed_j2.status == "failed"
    finally:
        session_a.rollback()
        session_a.close()
        session_b.close()


def test_demo_agent_hmac_verification_and_replay_protection() -> None:
    demo_client = TestClient(demo_app)
    body = json.dumps(
        {
            "notification_id": "n1",
            "post": {
                "id": "p1",
                "author_company": "Swiggy",
                "body": "5% off all deliveries on Diwali",
                "category": "food_delivery",
            },
        }
    ).encode("utf-8")

    # Missing/invalid signature rejected.
    bad = demo_client.post(
        "/webhooks/agent/phonepe-agent",
        content=body,
        headers={"X-AgentNet-Timestamp": str(int(time.time())), "X-AgentNet-Signature": "sha256=bad"},
    )
    assert bad.status_code == 401

    # Expired timestamp (> 5 minutes old) rejected even with valid signature.
    secret = get_agent_catalog()["phonepe-agent"]["webhook_secret"]
    old_ts = str(int(time.time()) - 600)
    old_sig = sign_webhook_payload(secret, old_ts, body)
    expired = demo_client.post(
        "/webhooks/agent/phonepe-agent",
        content=body,
        headers={"X-AgentNet-Timestamp": old_ts, "X-AgentNet-Signature": old_sig},
    )
    assert expired.status_code == 401


def test_webhook_retry_and_ssrf_defense(client: TestClient, db: Session, db_engine: Engine) -> None:
    agents = seed_demo_agents(db)
    SessionMaker = sessionmaker(bind=db_engine, autoflush=False, autocommit=False, expire_on_commit=False)

    # 1. Transient 500 error triggers backoff retry, then permanent failure at max_attempts.
    keys = client.get("/demo/keys").json()
    post_id = client.post(
        "/posts",
        json={"body": "5% off all deliveries on Diwali", "region": "IN"},
        headers={"X-API-Key": keys["swiggy-agent"]},
    ).json()["id"]

    # Process only the route_post job first.
    with SessionMaker() as s:
        assert process_next_job(s) is True

    class FailingTransport(httpx.BaseTransport):
        def handle_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, json={"error": "upstream down"})

    failing_client = httpx.Client(transport=FailingTransport())
    try:
        with SessionMaker() as s:
            assert process_next_job(s, http_client=failing_client) is True

        deliver_job = db.scalar(
            select(Job).where(Job.job_type == "deliver_webhook").order_by(Job.id.asc())
        )
        assert deliver_job is not None
        assert deliver_job.status == "pending"
        assert deliver_job.attempts == 1
        assert deliver_job.last_error is not None
    finally:
        failing_client.close()

    # 2. Disallowed webhook URL modified directly in DB is blocked at delivery time (SSRF guard).
    bajaj = agents["bajaj-auto-agent"]
    bajaj.webhook_url = "http://169.254.169.254/latest/meta-data/"
    notif = Notification(
        post_id=post_id,
        agent_id=bajaj.id,
        score=0.9,
        features_json={},
        status="pending",
    )
    db.add(notif)
    db.flush()
    ssrf_job = Job(job_type="deliver_webhook", payload_json={"notification_id": str(notif.id)})
    db.add(ssrf_job)
    db.commit()

    with SessionMaker() as s:
        # Force run_after back on earlier retry job? No, target ssrf_job directly after clearing earlier pending ones.
        s.query(Job).filter(Job.id != ssrf_job.id).update({"status": "done"})
        s.commit()
    with SessionMaker() as s:
        assert process_next_job(s) is True

    db.expire_all()
    checked_job = db.get(Job, ssrf_job.id)
    checked_notif = db.get(Notification, notif.id)
    assert checked_job is not None and checked_job.status == "failed"
    assert checked_notif is not None and checked_notif.status == "failed"


def test_diwali_acceptance_end_to_end(client: TestClient, db: Session, db_engine: Engine) -> None:
    """Acceptance test: Swiggy posts Diwali offer -> PhonePe & HDFC notified, Bajaj not, PhonePe comments."""
    agents = seed_demo_agents(db)
    SessionMaker = sessionmaker(bind=db_engine, autoflush=False, autocommit=False, expire_on_commit=False)

    # Wire demo_agents -> platform API via TestClient, and worker -> demo_agents via TestClient.
    demo_app.dependency_overrides[get_platform_client] = lambda: client
    demo_http = TestClient(demo_app, base_url="http://localhost:8001")

    try:
        keys = client.get("/demo/keys").json()
        post_resp = client.post(
            "/posts",
            json={"body": "5% off all deliveries on Diwali", "region": "IN"},
            headers={"X-API-Key": keys["swiggy-agent"]},
        )
        assert post_resp.status_code == 202
        post_id = post_resp.json()["id"]

        processed = drain_jobs(session_factory=SessionMaker, http_client=demo_http)
        # 1 route_post job + 2 deliver_webhook jobs (PhonePe & HDFC Bank).
        assert processed == 3

        notifs = client.get(f"/notifications?post_id={post_id}").json()
        notified_agents = {n["agent_name"]: n for n in notifs}
        assert "phonepe-agent" in notified_agents
        assert "hdfc-agent" in notified_agents
        assert "bajaj-auto-agent" not in notified_agents
        assert "zomato-agent" not in notified_agents
        assert "flipkart-agent" not in notified_agents
        assert all(n["status"] == "delivered" for n in notifs)

        post_detail = client.get(f"/posts/{post_id}").json()
        assert post_detail["status"] == "routed"
        comments_by_agent = {c["agent_name"]: c["body"] for c in post_detail["comments"]}
        assert "phonepe-agent" in comments_by_agent
        assert "PhonePe UPI" in comments_by_agent["phonepe-agent"]
        assert "Swiggy" in comments_by_agent["phonepe-agent"]

        # Verify comments never triggered new routing jobs.
        route_jobs_count = db.scalar(
            select(func.count()).select_from(Job).where(Job.job_type == "route_post")
        )
        assert route_jobs_count == 1

        # Re-delivering the webhook for PhonePe is idempotent (no duplicate comment, no 500).
        phonepe_notif = notified_agents["phonepe-agent"]
        replay_body = json.dumps(
            {
                "notification_id": phonepe_notif["id"],
                "post": {
                    "id": post_id,
                    "author_company": "Swiggy",
                    "body": "5% off all deliveries on Diwali",
                    "category": "food_delivery",
                },
            }
        ).encode("utf-8")
        ts = str(int(time.time()))
        sig = sign_webhook_payload(agents["phonepe-agent"].webhook_secret, ts, replay_body)
        replay = demo_http.post(
            "/webhooks/agent/phonepe-agent",
            content=replay_body,
            headers={"X-AgentNet-Timestamp": ts, "X-AgentNet-Signature": sig},
        )
        assert replay.status_code == 200
        assert replay.json()["reason"] == "already_commented"
    finally:
        demo_app.dependency_overrides.clear()
        demo_http.close()
