"""Time-aware scoring of change events (deploys) relative to an alert.

The question an on-call engineer asks first: what changed, and where, right before this
started? Score = recency (exponential decay before the alert) x relation (same service >
its dependency > its caller > unrelated). Times are always relative to the ALERT time,
never "now", so replaying an old incident gives the same answer it gave live.
"""

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from app.retrieval.topology import Topology

RELATION_WEIGHT = {"same": 1.0, "upstream": 0.7, "caller": 0.4, "unrelated": 0.1}
CLOCK_SKEW_GRACE = timedelta(seconds=60)


class DeployLike(Protocol):
    service: str
    deployed_at: datetime


def decay(age: timedelta, tau: timedelta) -> float:
    """exp(-age/tau): 1.0 at the alert, 0.37 one tau earlier."""
    return math.exp(-max(age.total_seconds(), 0.0) / tau.total_seconds())


@dataclass
class ScoredDeploy[D: DeployLike]:
    deploy: D
    score: float
    minutes_before_alert: float
    relation: str


def score_deploys[D: DeployLike](
    deploys: list[D],
    alert_time: datetime,
    alert_service: str,
    topology: Topology,
    tau: timedelta = timedelta(hours=1),
    lookback: timedelta = timedelta(hours=24),
) -> list[ScoredDeploy[D]]:
    """Rank deploys as suspects for an alert. Deploys after the alert (beyond a small clock-skew
    grace) cannot be the cause and are dropped; so are deploys older than `lookback`."""
    scored: list[ScoredDeploy[D]] = []
    for d in deploys:
        age = alert_time - d.deployed_at
        if age < -CLOCK_SKEW_GRACE or age > lookback:
            continue
        rel = topology.relation(alert_service, d.service)
        scored.append(
            ScoredDeploy(
                deploy=d,
                score=round(decay(age, tau) * RELATION_WEIGHT[rel], 4),
                minutes_before_alert=round(age.total_seconds() / 60, 1),
                relation=rel,
            )
        )
    return sorted(scored, key=lambda s: s.score, reverse=True)
