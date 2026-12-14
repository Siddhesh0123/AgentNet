"""FastAPI application entrypoint for AgentNet."""

from contextlib import asynccontextmanager
import threading

from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware

from app.api.agents import router as agents_router
from app.api.notifications import router as notifications_router
from app.api.posts import router as posts_router
from app.config import get_settings
from app.db import SessionLocal, init_db
from app.seed import DEMO_AGENT_SPECS, seed_demo_agents
from app.worker import worker_loop


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    settings = get_settings()
    if settings.auto_seed:
        with SessionLocal() as db:
            seed_demo_agents(db, webhook_base_url=settings.webhook_base_url)

    stop_event: threading.Event | None = None
    worker_thread: threading.Thread | None = None
    if settings.embedded_worker:
        stop_event = threading.Event()
        worker_thread = threading.Thread(
            target=worker_loop,
            args=(stop_event, settings.worker_poll_interval, settings),
            daemon=True,
            name="agentnet-embedded-worker",
        )
        worker_thread.start()

    try:
        yield
    finally:
        if stop_event is not None and worker_thread is not None:
            stop_event.set()
            worker_thread.join(timeout=5.0)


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
