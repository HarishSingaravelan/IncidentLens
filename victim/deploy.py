"""Fake deploy pipeline for the demo shop (stdlib only, runs on the host).

    python victim/deploy.py orders                    # benign deploy
    python victim/deploy.py orders --variant bad-config
    python victim/deploy.py payments --variant buggy
    python victim/deploy.py gateway --variant leaky
    python victim/deploy.py orders --variant rollback

A deploy = write the service's env file (feature flags / config), recreate its container,
and register the deploy (sha, author, message, diff summary) with IncidentLens.
"""

import argparse
import json
import os
import random
import secrets
import subprocess
import sys
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEPLOY_DIR = ROOT / "victim" / ".deploy"
COMPOSE = ["docker", "compose", "-f", "docker-compose.yml", "-f", "docker-compose.victim.yml"]
API = os.environ.get("INCIDENTLENS_API", "http://localhost/api")
SERVICES = ("gateway", "orders", "payments", "inventory")
AUTHORS = ["priya.n", "marcus.w", "lena.k", "tom.b", "aisha.r", "diego.m"]

BENIGN = [
    ("Add request_id to error response bodies", "common/errors.py: include request_id in JSON error payload (+6 -1)"),
    ("Bump httpx to 0.28.1", "requirements.txt: httpx 0.27.2 -> 0.28.1"),
    ("Tidy health check handler", "app.py: healthz returns version (+3 -2)"),
    ("Increase log sampling for checkout path", "config: SUCCESS_LOG_SAMPLE 0.05 -> 0.1"),
    ("Refactor metrics middleware labels", "middleware.py: use route template instead of raw path (+12 -9)"),
    ("Add type hints to handlers", "handlers/*.py: typing only, no behaviour change (+40 -38)"),
]

# variant -> service -> (env overrides, commit message, diff summary)
VARIANTS: dict[str, dict[str, tuple[dict[str, str], str, str]]] = {
    "bad-config": {
        "orders": (
            {"INVENTORY_URL": "http://inventory-svc:8000"},
            "Migrate service discovery to new naming scheme",
            "config/orders.env: INVENTORY_URL http://inventory:8000 -> http://inventory-svc:8000; "
            "PAYMENTS_URL unchanged",
        ),
    },
    "buggy": {
        "payments": (
            {"FEATURE_FAST_CURRENCY_CONVERSION": "true"},
            "Enable fast currency conversion from provider rate snapshot",
            "payments/fx.py: load FAST_FX_TO_USD from provider snapshot fx_rates_2026_11.json; "
            "flag FEATURE_FAST_CURRENCY_CONVERSION=true (+48 -3)",
        ),
    },
    "leaky": {
        "gateway": (
            {"FEATURE_RESPONSE_CACHE": "true"},
            "Memoise rendered product catalogue per session",
            "gateway/products.py: add in-process _response_cache dict keyed by session; "
            "flag FEATURE_RESPONSE_CACHE=true (+22 -1)",
        ),
    },
}


def _versions() -> dict[str, int]:
    f = DEPLOY_DIR / "versions.json"
    return json.loads(f.read_text()) if f.exists() else {}


def _save_versions(v: dict[str, int]) -> None:
    (DEPLOY_DIR / "versions.json").write_text(json.dumps(v, indent=2))


def current_flags(service: str) -> dict[str, str]:
    f = DEPLOY_DIR / f"{service}.env"
    if not f.exists():
        return {}
    pairs = (line.split("=", 1) for line in f.read_text().splitlines() if "=" in line)
    return {k: v for k, v in pairs if k != "APP_VERSION"}


def deploy(service: str, variant: str = "benign", author: str | None = None) -> dict[str, str]:
    if service not in SERVICES:
        sys.exit(f"unknown service {service!r}; choose from {SERVICES}")
    DEPLOY_DIR.mkdir(parents=True, exist_ok=True)

    if variant == "benign":
        env, (message, diff) = current_flags(service), random.choice(BENIGN)
    elif variant == "rollback":
        env, message, diff = {}, "Revert previous deploy", "revert: restore previous config and flags"
    else:
        if service not in VARIANTS.get(variant, {}):
            sys.exit(f"variant {variant!r} is not defined for {service!r}")
        env, message, diff = VARIANTS[variant][service]

    versions = _versions()
    versions[service] = versions.get(service, 0) + 1
    sha = secrets.token_hex(20)
    app_version = f"v1.{versions[service]}.0-{sha[:7]}"

    lines = [f"APP_VERSION={app_version}"] + [f"{k}={v}" for k, v in env.items()]
    (DEPLOY_DIR / f"{service}.env").write_text("\n".join(lines) + "\n")
    _save_versions(versions)

    print(f"deploying {service} {app_version}: {message}")
    subprocess.run(
        [*COMPOSE, "up", "-d", "--no-deps", "--force-recreate", service],
        cwd=ROOT,
        check=True,
        capture_output=True,
    )

    record = {
        "service": service,
        "git_sha": sha,
        "author": author or random.choice(AUTHORS),
        "message": message,
        "diff_summary": diff,
        "deployed_at": datetime.now(UTC).isoformat(),
    }
    req = urllib.request.Request(
        f"{API}/deploys",
        data=json.dumps(record).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            print(f"registered deploy with IncidentLens ({r.status})")
    except OSError as e:
        print(f"WARNING: could not register deploy with IncidentLens: {e}", file=sys.stderr)
    return record


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("service", choices=SERVICES)
    p.add_argument("--variant", default="benign", help="benign | rollback | bad-config | buggy | leaky")
    p.add_argument("--author")
    a = p.parse_args()
    deploy(a.service, a.variant, a.author)


if __name__ == "__main__":
    main()
