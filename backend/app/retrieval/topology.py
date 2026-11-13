"""Service dependency graph (data/topology.yaml)."""

from functools import lru_cache
from pathlib import Path

import yaml

from app.config import get_settings


class Topology:
    def __init__(self, graph: dict[str, dict[str, object]]) -> None:
        self._calls: dict[str, set[str]] = {}
        for svc, spec in graph.items():
            deps = set(spec.get("calls") or []) | set(spec.get("uses") or [])  # type: ignore[call-overload]
            self._calls[svc] = deps
        self.external = {s for s, spec in graph.items() if spec.get("external")}

    @property
    def services(self) -> set[str]:
        return set(self._calls)

    def upstreams(self, service: str) -> set[str]:
        """Direct dependencies of `service` (what it calls)."""
        return set(self._calls.get(service, set()))

    def callers(self, service: str) -> set[str]:
        """Services that call `service` directly."""
        return {s for s, deps in self._calls.items() if service in deps}

    def relation(self, alert_service: str, other: str) -> str:
        if other == alert_service:
            return "same"
        if other in self.upstreams(alert_service):
            return "upstream"  # a dependency of the alerting service: a plausible cause
        if other in self.callers(alert_service):
            return "caller"  # calls the alerting service: can change its load
        return "unrelated"


@lru_cache
def get_topology() -> Topology:
    path = Path(get_settings().data_dir) / "topology.yaml"
    graph = yaml.safe_load(path.read_text())["services"] if path.exists() else {}
    return Topology(graph)
