"""CI quality gate: fail if the newest eval result is below the thresholds.

    python scripts/eval_gate.py --min-recall-at-5 0.88 [--min-top3 0.7]
"""

import argparse
import json
import sys
from pathlib import Path

RESULTS = Path(__file__).resolve().parent.parent / "eval" / "results"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-recall-at-5", type=float)
    ap.add_argument("--min-top3", type=float)
    a = ap.parse_args()
    latest = max(RESULTS.glob("*.json"), key=lambda p: p.stat().st_mtime)
    h = json.loads(latest.read_text(encoding="utf-8"))["headline"]
    failures = []
    if a.min_recall_at_5 is not None and h.get("recall_at_5", 0) < a.min_recall_at_5:
        failures.append(f"Recall@5 {h.get('recall_at_5'):.3f} < {a.min_recall_at_5}")
    if a.min_top3 is not None and h.get("top3_accuracy", 0) < a.min_top3:
        failures.append(f"top-3 accuracy {h.get('top3_accuracy'):.3f} < {a.min_top3}")
    print(f"{latest.name}: " + ", ".join(f"{k}={v:.3f}" for k, v in h.items() if isinstance(v, float)))
    if failures:
        sys.exit("QUALITY GATE FAILED: " + "; ".join(failures))
    print("quality gate passed")


if __name__ == "__main__":
    main()
