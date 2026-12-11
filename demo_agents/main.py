"""Standalone FastAPI webhook receiver service for demo company agents."""

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request, status

from demo_agents.responder import UnknownAgentError, WebhookAuthError, handle_webhook

app = FastAPI(title="AgentNet Demo Agents Service", version="0.1.0")


def get_platform_client() -> httpx.Client | None:
    """Overridable dependency for tests; None uses PLATFORM_API_URL over HTTP."""
    return None


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/webhooks/agent/{agent_name}")
async def receive_agent_webhook(
    agent_name: str,
    request: Request,
    x_agentnet_timestamp: str = Header(default="", alias="X-AgentNet-Timestamp"),
    x_agentnet_signature: str = Header(default="", alias="X-AgentNet-Signature"),
    platform_client: httpx.Client | None = Depends(get_platform_client),
) -> dict:
    raw_body = await request.body()
    try:
        return handle_webhook(
            agent_name=agent_name,
            raw_body=raw_body,
            timestamp=x_agentnet_timestamp,
            signature=x_agentnet_signature,
            platform_client=platform_client,
        )
    except UnknownAgentError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except WebhookAuthError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
