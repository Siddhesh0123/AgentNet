"""FastAPI application entrypoint for AgentNet."""

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, select

from app.api.agents import router as agents_router
from app.api.notifications import router as notifications_router
from app.api.posts import router as posts_router
from app.config import get_settings
from app.db import SessionLocal, init_db
from app.models import Agent
from app.seed import DEMO_AGENT_SPECS, seed_demo_agents


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    settings = get_settings()
    if settings.auto_seed:
        with SessionLocal() as db:
            count = db.scalar(select(func.count()).select_from(Agent)) or 0
            if count == 0:
                seed_demo_agents(db, webhook_base_url=settings.webhook_base_url)
    yield


app = FastAPI(title="AgentNet API", version="0.1.0", lifespan=lifespan)
_settings = get_settings()

app.add_middleware(
    CORSMiddleware,
    allow_origins=_settings.cors_origins,
    allow_origin_regex=_settings.cors_origin_regex,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(agents_router)
app.include_router(posts_router)
app.include_router(notifications_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/demo/keys")
def get_demo_keys() -> dict[str, str]:
    """Expose deterministic dev keys for the UI switcher only when DEMO_MODE=true."""
    settings = get_settings()
    if not settings.demo_mode:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    return {spec["name"]: spec["dev_api_key"] for spec in DEMO_AGENT_SPECS}
