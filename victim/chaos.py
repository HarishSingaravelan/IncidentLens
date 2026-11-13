"""Run a failure scenario against the demo shop (stdlib only, runs on the host).

    python victim/chaos.py list
    python victim/chaos.py run S1
    python victim/chaos.py status
    python victim/chaos.py reset

Every run is recorded in victim/.runs/ with its ground-truth root-cause label and timestamps.
Those records seed the replay evaluation set (plan.md, Phase 7).
"""

import argparse
import json
import sys
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deploy as deployer  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
RUNS_DIR = ROOT / "victim" / ".runs"
PORTS = {"gateway": 8101, "orders": 8102, "payments": 8103, "inventory": 8104}


@dataclass
class Step:
    kind: str  # "chaos" | "deploy"
    service: str
    params: dict[str, Any] = field(default_factory=dict)


@dataclass
class Scenario:
    id: str
    title: str
    label: str  # ground-truth root cause
    steps: list[Step]
    expected_alerts: list[str]


SCENARIOS = {
    s.id: s
    for s in [
        Scenario(
            "S1",
            "payments leaks DB connections until the pool is exhausted",
            "payments.db_pool_exhaustion",
            [Step("chaos", "payments", {"db_leak_rate": 0.3})],
            ["DBPoolSaturated", "HighErrorRate"],
        ),
        Scenario(
            "S2",
            "orders deployed with a wrong inventory URL",
            "orders.bad_config_deploy",
            [Step("deploy", "orders", {"variant": "bad-config"})],
            ["UpstreamConnectionErrors", "HighErrorRate"],
        ),
        Scenario(
            "S3",
            "inventory becomes slow; latency cascades to orders and gateway",
            "inventory.latency_cascade",
            [Step("chaos", "inventory", {"latency_ms": 2500})],
            ["HighLatencyP95", "UpstreamTimeouts"],
        ),
        Scenario(
            "S4",
            "gateway deploy adds an unbounded in-memory cache -> OOM kill loop",
            "gateway.memory_leak",
            [Step("deploy", "gateway", {"variant": "leaky"})],
            ["MemoryHigh", "ServiceCrashLooping"],
        ),
        Scenario(
            "S5",
            "external payment provider stops responding",
            "payments.upstream_timeout",
            [Step("chaos", "payments", {"dependency_timeout": True})],
            ["UpstreamTimeouts", "HighErrorRate"],
        ),
        Scenario(
            "S6",
            "payments deploy ships a currency table without EUR",
            "payments.buggy_deploy",
            [Step("deploy", "payments", {"variant": "buggy"})],
            ["HighErrorRate"],
        ),
        Scenario(
            "S7",
            "orders catalogue cache is evicted constantly -> inventory overloaded",
            "orders.cache_stampede",
            [Step("chaos", "orders", {"cache_stampede": True})],
            ["CacheHitRateLow", "HighLatencyP95", "DBPoolSaturated"],
        ),
        Scenario(
            "S8",
            "decoy: harmless orders deploy, then the payment provider times out",
            "payments.upstream_timeout",
            [
                Step("deploy", "orders", {"variant": "benign"}),
                Step("chaos", "payments", {"dependency_timeout": True}),
            ],
            ["UpstreamTimeouts", "HighErrorRate"],
        ),
    ]
}


def _http(method: str, url: str, body: dict[str, Any] | None = None) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read() or b"null")


def run(scenario_id: str) -> None:
    s = SCENARIOS.get(scenario_id.upper())
    if s is None:
        sys.exit(f"unknown scenario {scenario_id!r}; try `list`")
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    started = datetime.now(UTC)
    print(f"[{s.id}] {s.title}")
    actions: list[dict[str, Any]] = []
    for step in s.steps:
        if step.kind == "chaos":
            _http("POST", f"http://localhost:{PORTS[step.service]}/chaos", step.params)
            print(f"  fault on {step.service}: {step.params}")
            actions.append({"at": datetime.now(UTC).isoformat(), "kind": "chaos", "service": step.service, "params": step.params})
        else:
            rec = deployer.deploy(step.service, step.params.get("variant", "benign"))
            actions.append({"at": datetime.now(UTC).isoformat(), "kind": "deploy", "service": step.service, "git_sha": rec["git_sha"], "variant": step.params.get("variant")})

    record = {
        "scenario": s.id,
        "title": s.title,
        "label": s.label,
        "expected_alerts": s.expected_alerts,
        "started_at": started.isoformat(),
        "actions": actions,
    }
    path = RUNS_DIR / f"{started:%Y%m%dT%H%M%S}_{s.id}.json"
    path.write_text(json.dumps(record, indent=2))
    print(f"  expected alerts within ~1-3 min: {', '.join(s.expected_alerts)}")
    print(f"  run recorded: {path.relative_to(ROOT)}")
    print("  undo with: python victim/chaos.py reset")


def status() -> None:
    for svc, port in PORTS.items():
        try:
            state = _http("GET", f"http://localhost:{port}/chaos")
            active = {k: v for k, v in state.items() if v}
        except OSError as e:
            active = {"unreachable": str(e)}
        flags = deployer.current_flags(svc)
        print(f"{svc:10} faults={active or '-'} flags={flags or '-'}")


def reset() -> None:
    for svc, port in PORTS.items():
        try:
            _http("DELETE", f"http://localhost:{port}/chaos")
        except OSError as e:
            print(f"  {svc}: could not reset faults ({e})")
        if deployer.current_flags(svc):
            deployer.deploy(svc, "rollback")
    # close the latest open run record
    runs = sorted(RUNS_DIR.glob("*.json")) if RUNS_DIR.exists() else []
    if runs:
        rec = json.loads(runs[-1].read_text())
        rec.setdefault("ended_at", datetime.now(UTC).isoformat())
        runs[-1].write_text(json.dumps(rec, indent=2))
    print("all faults cleared; flagged services rolled back")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    r = sub.add_parser("run")
    r.add_argument("scenario")
    sub.add_parser("status")
    sub.add_parser("reset")
    a = p.parse_args()
    if a.cmd == "list":
        for s in SCENARIOS.values():
            print(f"{s.id}  {s.label:30} {s.title}")
    elif a.cmd == "run":
        run(a.scenario)
    elif a.cmd == "status":
        status()
    else:
        reset()


if __name__ == "__main__":
    main()
