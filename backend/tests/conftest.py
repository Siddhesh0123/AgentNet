"""Shared pytest fixtures using PostgreSQL + pgvector."""

from collections.abc import Generator
from urllib.parse import urlparse, urlunparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.db import Base, get_db, init_db
from app.main import app
from app.security import rate_limiter


def _ensure_database_exists(db_url: str) -> None:
    parsed = urlparse(db_url)
    db_name = parsed.path.lstrip("/")
    admin_url = urlunparse(parsed._replace(path="/postgres"))
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT", future=True)
    try:
        with admin_engine.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": db_name},
            ).scalar()
            if not exists:
                conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    finally:
        admin_engine.dispose()


@pytest.fixture(scope="session")
def db_engine() -> Generator[Engine, None, None]:
    settings = get_settings()
    _ensure_database_exists(settings.test_database_url)
    test_engine = create_engine(settings.test_database_url, pool_pre_ping=True, future=True)
    init_db(test_engine)
    yield test_engine
    Base.metadata.drop_all(bind=test_engine)
    test_engine.dispose()


@pytest.fixture()
def db(db_engine: Engine) -> Generator[Session, None, None]:
    TestingSessionLocal = sessionmaker(
        bind=db_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    with db_engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE feedback, notifications, routing_decisions, "
                "comments, jobs, posts, subscriptions, agents RESTART IDENTITY CASCADE"
            )
        )
    rate_limiter.reset()
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(db_engine: Engine, db: Session) -> Generator[TestClient, None, None]:
    TestingSessionLocal = sessionmaker(
        bind=db_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )

    def _override_get_db() -> Generator[Session, None, None]:
        req_db = TestingSessionLocal()
        try:
            yield req_db
        finally:
            req_db.close()

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
