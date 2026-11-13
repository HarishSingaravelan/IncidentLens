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
    specific = [s for s in (signatures or []) if not s.is_generic][:max_signatures]
    for sig in specific:
        text = sig.sample or sig.template
        parts.append(text + (f" {sig.error_type}" if sig.error_type else ""))
    return ". ".join(p.strip().rstrip(".") for p in parts if p.strip())
