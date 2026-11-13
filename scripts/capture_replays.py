"""Capture the replay eval set: run fault scenarios live, export each analysis snapshot.

    python scripts/capture_replays.py              # all cases (~2 h)
    python scripts/capture_replays.py S1_leak_02   # selected cases

Each case = (optional decoy deploy) + fault, with a ground-truth root-cause label. The live
pipeline groups alerts and analyses the incident; the stored snapshot (raw inputs: alerts,
log counts, metrics, deploys) is exported to data/golden/replay/<case>.json. Replays then
re-run evidence assembly, retrieval and the LLM offline with whatever config is under test.

These runs are deliberately NEW variants, not the runs used while tuning (S1/S2/S8 in Phase 5).
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "victim"))
import deploy as deployer  # noqa: E402

OUT = ROOT / "data" / "golden" / "replay"
API = os.environ.get("INCIDENTLENS_API", "http://localhost/api")
PORTS = {"gateway": 8101, "orders": 8102, "payments": 8103, "inventory": 8104}
HOLD_S = 150  # keep the fault active at least this long (metrics are read at analysis time)
RECOVERY_S = 150


@dataclass
class Case:
    id: str
    scenario: str
    label: str
    description: str
    fault: tuple[str, str, dict[str, Any]]  # ("chaos"|"deploy", service, params)
    decoys: list[tuple[str, str]] = field(default_factory=list)  # benign deploys first


CASES = [
    Case("S1_leak_02", "S1", "payments.db_pool_exhaustion", "slow connection leak (20%)", ("chaos", "payments", {"db_leak_rate": 0.2})),
    Case("S1_leak_04", "S1", "payments.db_pool_exhaustion", "connection leak (40%)", ("chaos", "payments", {"db_leak_rate": 0.4})),
    Case("S1_leak_06_decoy", "S1", "payments.db_pool_exhaustion", "fast leak + unrelated gateway deploy", ("chaos", "payments", {"db_leak_rate": 0.6}), [("benign", "gateway")]),
    Case("S2_badcfg", "S2", "orders.bad_config_deploy", "orders deploy with wrong inventory port", ("deploy", "orders", {"variant": "bad-config"})),
    Case("S2_badcfg_after_gw", "S2", "orders.bad_config_deploy", "bad orders deploy shortly after a gateway deploy", ("deploy", "orders", {"variant": "bad-config"}), [("benign", "gateway")]),
    Case("S2_badcfg_after_pay", "S2", "orders.bad_config_deploy", "bad orders deploy shortly after a payments deploy", ("deploy", "orders", {"variant": "bad-config"}), [("benign", "payments")]),
    Case("S3_lat_1500", "S3", "inventory.latency_cascade", "inventory +1.5s latency", ("chaos", "inventory", {"latency_ms": 1500})),
    Case("S3_lat_2500", "S3", "inventory.latency_cascade", "inventory +2.5s latency", ("chaos", "inventory", {"latency_ms": 2500})),
    Case("S3_lat_4000_decoy", "S3", "inventory.latency_cascade", "inventory +4s latency + unrelated orders deploy", ("chaos", "inventory", {"latency_ms": 4000}), [("benign", "orders")]),
    Case("S4_leak", "S4", "gateway.memory_leak", "gateway deploy adds unbounded cache", ("deploy", "gateway", {"variant": "leaky"})),
    Case("S4_leak_after_orders", "S4", "gateway.memory_leak", "leaky gateway deploy after an orders deploy", ("deploy", "gateway", {"variant": "leaky"}), [("benign", "orders")]),
    Case("S5_provider", "S5", "payments.upstream_timeout", "payment provider stops responding", ("chaos", "payments", {"dependency_timeout": True})),
    Case("S5_provider_decoy_orders", "S5", "payments.upstream_timeout", "provider outage right after a harmless orders deploy", ("chaos", "payments", {"dependency_timeout": True}), [("benign", "orders")]),
    Case("S5_provider_decoy_payments", "S5", "payments.upstream_timeout", "provider outage right after a harmless PAYMENTS deploy (hard decoy)", ("chaos", "payments", {"dependency_timeout": True}), [("benign", "payments")]),
    Case("S6_buggy", "S6", "payments.buggy_deploy", "payments deploy drops EUR from FX table", ("deploy", "payments", {"variant": "buggy"})),
    Case("S6_buggy_after_gw", "S6", "payments.buggy_deploy", "buggy payments deploy after a gateway deploy", ("deploy", "payments", {"variant": "buggy"}), [("benign", "gateway")]),
    Case("S6_buggy_after_orders", "S6", "payments.buggy_deploy", "buggy payments deploy after an orders deploy", ("deploy", "payments", {"variant": "buggy"}), [("benign", "orders")]),
    Case("S7_stampede", "S7", "orders.cache_stampede", "catalogue cache evicted constantly", ("chaos", "orders", {"cache_stampede": True})),
    Case("S7_stampede_decoy_inv", "S7", "orders.cache_stampede", "cache stampede + harmless inventory deploy", ("chaos", "orders", {"cache_stampede": True}), [("benign", "inventory")]),
    Case("S7_stampede_decoy_orders", "S7", "orders.cache_stampede", "cache stampede right after a harmless orders deploy", ("chaos", "orders", {"cache_stampede": True}), [("benign", "orders")]),
    Case("S3_lat_2500_b", "S3", "inventory.latency_cascade", "inventory +2.5s latency (repeat for variance)", ("chaos", "inventory", {"latency_ms": 2500})),
]


def _env_admin() -> tuple[str, str]:
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith("BOOTSTRAP_USERS="):
            for item in line.split("=", 1)[1].split(","):
                user, pw, role = item.strip().split(":")
                if role == "admin":
                    return user, pw
    sys.exit("no admin in BOOTSTRAP_USERS (.env)")


def _req(method: str, url: str, body: Any = None, token: str | None = None, retry_s: float = 30) -> Any:
    """HTTP with retries on connection errors: a service that was just redeployed (decoy
    deploy right before the fault) needs a few seconds before it accepts requests."""
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    deadline = time.time() + retry_s
    while True:
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data, headers, method=method), timeout=30) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError:
            raise  # a real HTTP answer (4xx/5xx): don't mask it
        except OSError:
            if time.time() > deadline:
                raise
            time.sleep(2)


def login() -> str:
    user, pw = _env_admin()
    return _req("POST", f"{API}/auth/login", {"username": user, "password": pw})["access_token"]


def wait_quiet(token: str, timeout_s: int = 420) -> None:
    """Wait until every incident is resolved, so the next case starts its own incident."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        open_ = [i for i in _req("GET", f"{API}/incidents?limit=20", token=token) if not i["resolved_at"]]
        if not open_:
            return
        time.sleep(10)
    print("  warning: an incident is still open; continuing")


def run_case(case: Case, token: str) -> dict[str, Any] | None:
    print(f"[{case.id}] {case.description}")
    t0 = datetime.now(UTC)
    for _, svc in case.decoys:
        deployer.deploy(svc, "benign")
    kind, svc, params = case.fault
    if kind == "chaos":
        _req("POST", f"http://localhost:{PORTS[svc]}/chaos", params)
    else:
        deployer.deploy(svc, params["variant"])

    incident = None
    deadline = time.time() + 420
    while time.time() < deadline and incident is None:
        time.sleep(10)
        for inc in _req("GET", f"{API}/incidents?limit=20", token=token):
            if datetime.fromisoformat(inc["started_at"]) >= t0.replace(microsecond=0) - _skew() and inc["status"] != "analyzing":
                incident = inc
                break
    if incident is None:
        print("  no analysed incident appeared; skipping")
        return None
    elapsed = (datetime.now(UTC) - t0).total_seconds()
    if elapsed < HOLD_S:
        time.sleep(HOLD_S - elapsed)

    snapshot = _req("GET", f"{API}/incidents/{incident['id']}/snapshot", token=token)
    live_top = incident["top_hypothesis"]["label"] if incident["top_hypothesis"] else None
    record = {
        "id": case.id,
        "scenario": case.scenario,
        "label": case.label,
        "description": case.description,
        "decoys": [s for _, s in case.decoys],
        "captured_at": t0.isoformat(),
        "incident_id": incident["id"],
        "live_top_label": live_top,  # what production answered at capture time (informational)
        "snapshot": snapshot,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{case.id}.json").write_text(json.dumps(record, indent=1))
    ok = "MATCH" if live_top == case.label else "MISS"
    print(f"  captured {incident['id'][:8]} services={incident['services']} live top={live_top} {ok}")
    return record


def _skew():
    from datetime import timedelta

    return timedelta(seconds=90)  # alert startsAt can precede our fault injection slightly


def reset() -> None:
    for port in PORTS.values():
        try:
            _req("DELETE", f"http://localhost:{port}/chaos")
        except OSError:
            pass
    for svc in PORTS:
        if deployer.current_flags(svc):
            deployer.deploy(svc, "rollback")


def main() -> None:
    wanted = set(sys.argv[1:])
    cases = [c for c in CASES if not wanted or c.id in wanted]
    token = login()
    reset()
    wait_quiet(token)
    done = 0
    for case in cases:
        try:
            if run_case(case, token):
                done += 1
        except Exception as e:  # one broken case must not end a 2-hour run
            print(f"  FAILED {case.id}: {type(e).__name__}: {e}")
        finally:
            reset()
            time.sleep(RECOVERY_S)
            token = login()  # tokens expire; long runs re-authenticate
            wait_quiet(token)
    print(f"captured {done}/{len(cases)} cases into {OUT}")


if __name__ == "__main__":
    main()
