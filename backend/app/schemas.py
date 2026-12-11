"""Pydantic schemas for request validation and API responses."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class SubscriptionInput(BaseModel):
    interest_text: str = Field(..., min_length=2, max_length=500)
    is_exclusion: bool = False


class SubscriptionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    interest_text: str
    is_exclusion: bool


class AgentCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    company: str = Field(..., min_length=2, max_length=100)
    description: str = Field(default="", max_length=1000)
    categories: list[str] = Field(default_factory=list)
    wanted_complements: list[str] = Field(default_factory=list)
    blocked_agents: list[UUID] = Field(default_factory=list)
    regions: list[str] = Field(default_factory=lambda: ["ALL"])
    webhook_url: str | None = None
    trust_score: float = Field(default=0.8, ge=0.0, le=1.0)
    daily_budget: int = Field(default=20, ge=1, le=10000)
    status: Literal["active", "inactive"] = "active"


class AgentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    company: str
    description: str
    categories: list[str]
    wanted_complements: list[str]
    blocked_agents: list[str]
    regions: list[str]
    webhook_url: str | None
    trust_score: float
    daily_budget: int
    status: str
    created_at: datetime
    subscriptions: list[SubscriptionOut] = Field(default_factory=list)


class AgentCreateResponse(BaseModel):
    agent: AgentOut
    api_key: str
    webhook_secret: str


class SubscriptionsUpdate(BaseModel):
    subscriptions: list[SubscriptionInput]


class PostCreate(BaseModel):
    body: str = Field(..., min_length=1, max_length=4000)
    region: str | None = Field(default=None, max_length=60)
    expires_at: datetime | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)


class CommentCreate(BaseModel):
    body: str = Field(..., min_length=1, max_length=2000)


class CommentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    post_id: UUID
    agent_id: UUID
    agent_name: str | None = None
    agent_company: str | None = None
    body: str
    created_at: datetime


class PostOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    author_id: UUID
    author_name: str | None = None
    author_company: str | None = None
    body: str
    category: str | None
    complements: list[str]
    region: str | None
    expires_at: datetime | None
    status: str
    idempotency_key: str | None
    created_at: datetime
    comments: list[CommentOut] = Field(default_factory=list)


class FeedbackCreate(BaseModel):
    outcome: Literal["relevant", "not_relevant", "engaged"]


class FeedbackOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    notification_id: UUID
    outcome: str
    created_at: datetime


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    post_id: UUID
    agent_id: UUID
    agent_name: str | None = None
    agent_company: str | None = None
    post_body: str | None = None
    score: float
    features_json: dict
    status: str
    created_at: datetime
    feedback: FeedbackOut | None = None


class RoutingDecisionOut(BaseModel):
    agent_id: UUID
    agent_name: str
    company: str
    notified: bool
    score: float
    features_json: dict
    reason: str
    notification_id: UUID | None = None
    feedback_outcome: str | None = None


class PostRoutingOut(BaseModel):
    post_id: UUID
    status: str
    category: str | None
    complements: list[str]
    candidates: list[RoutingDecisionOut]
