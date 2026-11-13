"""Turn an alert (+ the log signatures around it) into a retrieval query.

Raw alert text alone ("HighErrorRate payments") retrieves generic runbooks. Adding the top
*specific* log signatures ("QueuePool limit of size 8 overflow 0 reached") is what lets
retrieval find the matching past incident (plan experiment E5 measures this).
"""

from dataclasses import dataclass, field

from app.retrieval.signatures import Signature


@dataclass
class AlertContext:
    alertname: str
    service: str | None = None
    summary: str | None = None
    description: str | None = None
    labels: dict[str, str] = field(default_factory=dict)


def build_query(
    alert: AlertContext, signatures: list[Signature] | None = None, max_signatures: int = 3
) -> str:
    parts = [alert.alertname]
    if alert.service:
        parts.append(alert.service)
    if upstream := alert.labels.get("upstream"):
        parts.append(f"upstream {upstream}")
    for text in (alert.summary, alert.description):
        if text:
            parts.append(text)
    for sig in select_signatures(signatures or [], alert.service, max_signatures):
        text = sig.sample or sig.template
        parts.append(text + (f" {sig.error_type}" if sig.error_type else ""))
    return ". ".join(p.strip().rstrip(".") for p in parts if p.strip())


def select_signatures(sigs: list[Signature], service: str | None, limit: int) -> list[Signature]:
    """Pick the signatures that describe the failure itself:

    1. drop generic ones ("request failed")
    2. drop pass-throughs ("upstream payments returned 500"): the caller is only relaying
       the error, so they add noise like "upstream ... returned" that matches every
       dependency-outage document. Kept only if nothing else exists.
    3. prefer the alerting service's own signatures, then by frequency
    """
    specific = [s for s in sigs if not s.is_generic]
    origin = [s for s in specific if not s.is_passthrough] or specific
    origin.sort(key=lambda s: (s.service != service, -s.count))
    return origin[:limit]
