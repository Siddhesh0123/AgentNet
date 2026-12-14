"""Database engine, session management, and pgvector initialization."""

from collections.abc import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


def create_db_engine(database_url: str | None = None) -> Engine:
    url = database_url or get_settings().database_url
    # PgBouncer transaction poolers (e.g. Neon -pooler) conflict with psycopg3 auto-prepare.
    connect_args = {"prepare_threshold": None} if "-pooler." in url else {}
    return create_engine(url, pool_pre_ping=True, future=True, connect_args=connect_args)


engine = create_db_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def init_db(target_engine: Engine | None = None) -> None:
    """Enable pgvector extension and create all database tables."""
    # Import models so metadata is populated before create_all.
    import app.models  # noqa: F401

    eng = target_engine or engine
    with eng.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(bind=eng)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a scoped SQLAlchemy session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
