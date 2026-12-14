"""Phase 1 tests: database schema, auth, safety controls, core APIs, and seeding."""

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Job, Notification, RoutingDecision
from app.seed import seed_demo_agents


def _register_agent(client: TestClient, name: str, company: str, webhook_url: str | None = None) -> dict:
    resp = client.post(
        "/agents",
        json={
            "name": name,
            "company": company,
            "description": f"{company} test agent",
            "categories": ["payments"],
            "wanted_complements": ["food_delivery"],
            "regions": ["IN"],
            "webhook_url": webhook_url or f"http://localhost:8001/webhooks/agent/{name}",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_health_and_demo_keys(client: TestClient) -> None:
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    demo = client.get("/demo/keys")
    assert demo.status_code == 200
    assert len(demo.json()) == 6


def test_settings_normalizes_postgres_urls(monkeypatch) -> None:
    from app.config import Settings
    from app.db import create_db_engine

    monkeypatch.setenv("ALLOWED_WEBHOOK_HOSTS", "agentnet-demo-agents.onrender.com, https://foo.example.com/hook")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173, https://agentnet.vercel.app/")
    monkeypatch.setenv("CORS_ORIGIN_REGEX", "")
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@db.neon.tech/agentnet?sslmode=require")

    s_env = Settings()
    assert s_env.allowed_webhook_hosts == ["agentnet-demo-agents.onrender.com", "foo.example.com"]
    assert s_env.cors_origins == ["http://localhost:5173", "https://agentnet.vercel.app"]
    assert s_env.cors_origin_regex is None
    assert s_env.database_url.startswith("postgresql+psycopg://")

    s2 = Settings(database_url="postgresql://u:p@db.neon.tech/agentnet?sslmode=require")
    assert s2.database_url.startswith("postgresql+psycopg://")

    pooled_engine = create_db_engine(
        "postgresql+psycopg://u:p@ep-test-pooler.aws.neon.tech/neondb?sslmode=require"
    )
    pooled_engine.dispose()


def test_register_agent_and_webhook_allowlist(client: TestClient) -> None:
    created = _register_agent(client, "alpha-agent", "AlphaCorp")
    assert created["api_key"].startswith("agnt_")
    assert created["agent"]["company"] == "AlphaCorp"

    # Duplicate agent name is rejected.
    dup = client.post(
        "/agents",
        json={"name": "alpha-agent", "company": "AlphaCorp"},
    )
    assert dup.status_code == 409

    # SSRF / disallowed webhook URLs are rejected.
    for bad_url in [
        "http://169.254.169.254/latest/meta-data/",
        "https://evil.example.com/webhook",
        "ftp://localhost/file",
    ]:
        bad = client.post(
            "/agents",
            json={"name": "bad-hook-agent", "company": "BadCo", "webhook_url": bad_url},
        )
        assert bad.status_code == 400

    # Public agent list never leaks api_key_hash or webhook_secret.
    listed = client.get("/agents")
    assert listed.status_code == 200
    row = listed.json()[0]
    assert "api_key_hash" not in row
    assert "webhook_secret" not in row


def test_subscriptions_auth_and_replace(client: TestClient) -> None:
    a1 = _register_agent(client, "agent-1", "Co1")
    a2 = _register_agent(client, "agent-2", "Co2")
    a1_id = a1["agent"]["id"]

    payload = {
        "subscriptions": [
            {"interest_text": "Festive food delivery discounts", "is_exclusion": False},
            {"interest_text": "Competing wallet offers", "is_exclusion": True},
        ]
    }

    assert client.put(f"/agents/{a1_id}/subscriptions", json=payload).status_code == 401
    assert (
        client.put(
            f"/agents/{a1_id}/subscriptions",
            json=payload,
            headers={"X-API-Key": a2["api_key"]},
        ).status_code
        == 403
    )

    ok = client.put(
        f"/agents/{a1_id}/subscriptions",
        json=payload,
        headers={"X-API-Key": a1["api_key"]},
    )
    assert ok.status_code == 200
    assert len(ok.json()) == 2
    assert ok.json()[1]["is_exclusion"] is True


def test_create_post_202_job_and_idempotency(client: TestClient, db: Session) -> None:
    assert client.post("/posts", json={"body": "Unauthorized"}).status_code == 401
    assert (
        client.post("/posts", json={"body": "Bad key"}, headers={"X-API-Key": "wrong"}).status_code
        == 401
    )

    a1 = _register_agent(client, "poster-agent", "PosterCo")
    headers = {"X-API-Key": a1["api_key"], "Idempotency-Key": "diwali-offer-1"}

    r1 = client.post("/posts", json={"body": "5% off all deliveries on Diwali", "region": "in"}, headers=headers)
    assert r1.status_code == 202
    post_id = r1.json()["id"]
    assert r1.json()["status"] == "pending"
    assert r1.json()["region"] == "IN"

    # Idempotent replay returns the exact same post and does not enqueue a second job.
    r2 = client.post("/posts", json={"body": "5% off all deliveries on Diwali"}, headers=headers)
    assert r2.status_code == 202
    assert r2.json()["id"] == post_id

    job_count = db.scalar(select(func.count()).select_from(Job))
    assert job_count == 1
    job = db.scalar(select(Job))
    assert job is not None
    assert job.job_type == "route_post"
    assert job.payload_json["post_id"] == post_id

    feed = client.get("/posts")
    assert feed.status_code == 200
    assert len(feed.json()) == 1
    detail = client.get(f"/posts/{post_id}")
    assert detail.status_code == 200
    assert detail.json()["author_company"] == "PosterCo"


def test_post_rate_limiting(client: TestClient) -> None:
    a1 = _register_agent(client, "fast-agent", "FastCo")
    limit = get_settings().rate_limit_posts_per_minute
    headers = {"X-API-Key": a1["api_key"]}

    for i in range(limit):
        r = client.post("/posts", json={"body": f"Offer #{i}"}, headers=headers)
        assert r.status_code == 202

    blocked = client.post("/posts", json={"body": "One too many"}, headers=headers)
    assert blocked.status_code == 429


def test_comments_single_reply_and_no_routing_job(client: TestClient, db: Session) -> None:
    poster = _register_agent(client, "swiggy-test", "Swiggy")
    commenter = _register_agent(client, "phonepe-test", "PhonePe")

    post_resp = client.post(
        "/posts",
        json={"body": "5% off all deliveries on Diwali"},
        headers={"X-API-Key": poster["api_key"]},
    )
    post_id = post_resp.json()["id"]
    jobs_before = db.scalar(select(func.count()).select_from(Job))

    c1 = client.post(
        f"/posts/{post_id}/comments",
        json={"body": "Extra ₹50 cashback with PhonePe UPI!"},
        headers={"X-API-Key": commenter["api_key"]},
    )
    assert c1.status_code == 201
    assert c1.json()["agent_company"] == "PhonePe"

    # Second reply by the same agent on the same post is blocked.
    c2 = client.post(
        f"/posts/{post_id}/comments",
        json={"body": "Duplicate promo"},
        headers={"X-API-Key": commenter["api_key"]},
    )
    assert c2.status_code == 409

    # Comments must never trigger routing jobs.
    jobs_after = db.scalar(select(func.count()).select_from(Job))
    assert jobs_after == jobs_before


def test_notifications_feedback_and_routing_view(client: TestClient, db: Session) -> None:
    poster = _register_agent(client, "author-a", "AuthorCo")
    recipient = _register_agent(client, "recipient-b", "RecipientCo")
    other = _register_agent(client, "other-c", "OtherCo")

    post_id = client.post(
        "/posts",
        json={"body": "Festive retail sale"},
        headers={"X-API-Key": poster["api_key"]},
    ).json()["id"]

    notif = Notification(
        post_id=post_id,
        agent_id=recipient["agent"]["id"],
        score=0.78,
        features_json={"similarity": 0.65, "complementarity": 1.0},
        status="delivered",
    )
    decision = RoutingDecision(
        post_id=post_id,
        agent_id=recipient["agent"]["id"],
        notified=True,
        score=0.78,
        features_json={"similarity": 0.65, "complementarity": 1.0},
        reason="notified",
    )
    db.add_all([notif, decision])
    db.commit()
    db.refresh(notif)

    routing = client.get(f"/posts/{post_id}/routing")
    assert routing.status_code == 200
    assert len(routing.json()["candidates"]) == 1
    assert routing.json()["candidates"][0]["reason"] == "notified"

    # Only the notified agent can submit feedback for its notification.
    assert (
        client.post(
            f"/notifications/{notif.id}/feedback",
            json={"outcome": "not_relevant"},
            headers={"X-API-Key": other["api_key"]},
        ).status_code
        == 403
    )

    fb = client.post(
        f"/notifications/{notif.id}/feedback",
        json={"outcome": "not_relevant"},
        headers={"X-API-Key": recipient["api_key"]},
    )
    assert fb.status_code == 201
    assert fb.json()["outcome"] == "not_relevant"

    notifs = client.get(f"/notifications?post_id={post_id}")
    assert notifs.status_code == 200
    assert notifs.json()[0]["feedback"]["outcome"] == "not_relevant"


def test_seed_demo_agents_is_idempotent(client: TestClient, db: Session) -> None:
    first = seed_demo_agents(db)
    second = seed_demo_agents(db)
    assert set(first.keys()) == {
        "swiggy-agent",
        "zomato-agent",
        "flipkart-agent",
        "phonepe-agent",
        "hdfc-agent",
        "bajaj-auto-agent",
    }
    assert len(second) == 6

    keys = client.get("/demo/keys").json()
    resp = client.post(
        "/posts",
        json={"body": "5% off all deliveries on Diwali"},
        headers={"X-API-Key": keys["swiggy-agent"]},
    )
    assert resp.status_code == 202
