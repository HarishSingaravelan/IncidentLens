"""Request/response DTOs. Kept separate from ORM models so the API contract is explicit."""

import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field

# ---------- Alertmanager webhook (payload version 4) ----------
# https://prometheus.io/docs/alerting/latest/configuration/#webhook_config


class AlertmanagerAlert(BaseModel):
    status: str  # firing | resolved
    labels: dict[str, str]
    annotations: dict[str, str] = Field(default_factory=dict)
    startsAt: datetime
    endsAt: datetime | None = None
    fingerprint: str
    generatorURL: str | None = None


class AlertmanagerWebhook(BaseModel):
    version: str = "4"
    status: str
    receiver: str
    groupKey: str | None = None
    groupLabels: dict[str, str] = Field(default_factory=dict)
    commonLabels: dict[str, str] = Field(default_factory=dict)
    alerts: list[AlertmanagerAlert]


class WebhookAccepted(BaseModel):
    received: int


class AlertOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    fingerprint: str
    alertname: str
    service: str | None
    severity: str | None
    status: str
    labels: dict[str, str]
    annotations: dict[str, str]
    starts_at: datetime
    created_at: datetime


# ---------- deploys ----------


class DeployIn(BaseModel):
    service: str = Field(min_length=1, max_length=64)
    git_sha: str = Field(min_length=4, max_length=64)
    author: str = Field(min_length=1, max_length=128)
    message: str
    diff_summary: str | None = None
    deployed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class DeployOut(DeployIn):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
