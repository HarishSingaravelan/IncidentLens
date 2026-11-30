"""Remediation API: approve a diagnosis -> get a checked fix -> approve the fix -> download it."""

import re
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import Responder, Viewer
from app.config import get_settings
from app.db import get_session
from app.models import Feedback, Hypothesis, Incident, Remediation
from app.queue import get_queue

router = APIRouter(tags=["remediations"])
Session = Annotated[AsyncSession, Depends(get_session)]

ACTIVE = ("generating", "validating", "awaiting_approval", "processing")


class RemediationIn(BaseModel):
    hypothesis_id: uuid.UUID


class DecisionIn(BaseModel):
    action: Literal["approve", "revise", "reject"]
    comment: str | None = Field(None, max_length=2000)


class RemediationOut(BaseModel):
    id: uuid.UUID
    incident_id: uuid.UUID
    hypothesis_id: uuid.UUID | None
    service: str | None
    status: str
    requested_by: str
    proposal: dict[str, Any] | None
    diff: str | None
    checks: list[dict[str, Any]]
    attempts: int
    revisions: int
    error: str | None
    decisions: list[dict[str, Any]]
    created_at: datetime
    updated_at: datetime | None


def _out(r: Remediation) -> RemediationOut:
    return RemediationOut.model_validate(r, from_attributes=True)


@router.post(
    "/incidents/{incident_id}/remediations",
    response_model=RemediationOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def request_fix(
    incident_id: uuid.UUID, body: RemediationIn, session: Session, user: Responder
) -> RemediationOut:
    """Gate 1: the engineer confirms this hypothesis as the root cause and asks for a fix."""
    inc = await session.get(Incident, incident_id)
    hyp = await session.get(Hypothesis, body.hypothesis_id)
    if inc is None or hyp is None or hyp.incident_id != inc.id:
        raise HTTPException(404, "incident or hypothesis not found")
    busy = await session.scalar(
        select(Remediation.id).where(
            Remediation.incident_id == inc.id, Remediation.status.in_(ACTIVE)
        )
    )
    if busy:
        raise HTTPException(409, "a fix for this incident is already in progress")
    # approving the diagnosis is also feedback: it confirms the root cause label
    session.add(
        Feedback(
            incident_id=inc.id,
            hypothesis_id=hyp.id,
            verdict="correct",
            note="approved for remediation",
            user=user.username,
        )
    )
    if hyp.cause_label:
        inc.root_cause = hyp.cause_label
    rem = Remediation(
        incident_id=inc.id,
        hypothesis_id=hyp.id,
        service=hyp.origin_service or inc.service,
        status="generating",
        requested_by=user.username,
        checks=[],
        decisions=[{"action": "approve_diagnosis", "user": user.username, "at": _now()}],
    )
    session.add(rem)
    await session.commit()
    await session.refresh(rem)
    await (await get_queue()).enqueue_job("remediate", str(rem.id), _job_id=f"remediate:{rem.id}")
    return _out(rem)


@router.get("/incidents/{incident_id}/remediations", response_model=list[RemediationOut])
async def list_fixes(incident_id: uuid.UUID, session: Session, _: Viewer) -> list[RemediationOut]:
    rows = await session.scalars(
        select(Remediation)
        .where(Remediation.incident_id == incident_id)
        .order_by(Remediation.created_at.desc())
    )
    return [_out(r) for r in rows]


@router.post("/remediations/{remediation_id}/decision", response_model=RemediationOut)
async def decide(
    remediation_id: uuid.UUID, body: DecisionIn, session: Session, user: Responder
) -> RemediationOut:
    """Gate 2: approve the checked patch, ask for changes, or reject it."""
    rem = await session.get(Remediation, remediation_id, with_for_update=True)
    if rem is None:
        raise HTTPException(404, "remediation not found")
    if rem.status != "awaiting_approval":
        raise HTTPException(409, f"nothing to decide: status is {rem.status!r}")
    if body.action == "revise" and not (body.comment or "").strip():
        raise HTTPException(422, "say what should change")
    rem.decisions = [
        *rem.decisions,
        {"action": body.action, "comment": body.comment, "user": user.username, "at": _now()},
    ]
    rem.status = "processing"
    n = len(rem.decisions)
    await session.commit()
    await session.refresh(rem)
    await (await get_queue()).enqueue_job(
        "resume_remediation",
        str(rem.id),
        body.action,
        body.comment,
        _job_id=f"resume:{rem.id}:{n}",
    )
    return _out(rem)


@router.get("/remediations/{remediation_id}/patch", response_class=PlainTextResponse)
async def download_patch(
    remediation_id: uuid.UUID, session: Session, _: Viewer
) -> PlainTextResponse:
    rem = await session.get(Remediation, remediation_id)
    if rem is None or rem.status != "approved" or not rem.diff:
        raise HTTPException(404, "no approved patch")
    approver = next((d["user"] for d in reversed(rem.decisions) if d["action"] == "approve"), "?")
    header = (
        f"# IncidentLens fix for incident {rem.incident_id}\n"
        f"# {(rem.proposal or {}).get('summary', '')}\n"
        f"# approved by {approver}; from the repo root: git apply <this file>\n"
    )
    prefix = get_settings().remediation_patch_prefix
    # sandbox paths are relative to the source root; make them relative to the repo root
    body = re.sub(
        r"^(---|\+\+\+) ([ab])/",
        lambda m: f"{m.group(1)} {m.group(2)}/{prefix}",
        rem.diff,
        flags=re.MULTILINE,
    )
    return PlainTextResponse(
        header + body,
        media_type="text/x-diff",
        headers={"Content-Disposition": f'attachment; filename="fix-{str(rem.id)[:8]}.patch"'},
    )


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")
