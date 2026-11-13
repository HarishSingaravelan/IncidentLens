"""Calibrate the LLM judge against human labels.

    python -m app.evaluation.calibrate export <results.json>   # writes the labelling sheet
    (open eval/calibration/to_label.csv, fill human_verdict for every row)
    python -m app.evaluation.calibrate score                     # agreement + Cohen's kappa

The labelling sheet deliberately does NOT show the judge's verdict (that would anchor the
human). Judge verdicts are kept in a separate file and only joined when scoring.
A judge score is only reported together with its agreement with humans.
"""

import asyncio
import csv
import json
import sys
from pathlib import Path
from typing import Any

import httpx

from app.analysis.context import Evidence
from app.analysis.schema import HypothesisOut
from app.evaluation.judge import judge_faithfulness
from app.evaluation.llm import ModelSpec, make_gateway
from app.evaluation.metrics import cohens_kappa
from app.evaluation.run import CACHE, REPO

OUT = REPO / "eval" / "calibration"
VERDICTS = ("supported", "partially_supported", "unsupported")


def _rows(results: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for case in results["results"]["replay"]["cases"]:
        for rank, h in enumerate(case["extra"]["hypotheses"][:3], 1):
            rows.append(
                {
                    "row_id": f"{case['id']}#{rank}",
                    "hypothesis": h["cause"],
                    "reasoning": h["reasoning"],
                    "evidence": h["evidence"],
                }
            )
    return rows


async def export(results_path: Path) -> None:
    results = json.loads(results_path.read_text(encoding="utf-8"))  # noqa: ASYNC240 (CLI, one file)
    spec = ModelSpec(**(results["config"]["judge"] or {"model": "llama3:latest"}))
    rows = _rows(results)
    OUT.mkdir(parents=True, exist_ok=True)
    judged = {}
    async with httpx.AsyncClient() as client:
        judge = make_gateway(spec, CACHE, client)
        for r in rows:
            h = HypothesisOut(
                cause=r["hypothesis"],
                category="other",
                origin_service="unknown",
                confidence=0.5,
                evidence_ids=[e["id"] for e in r["evidence"]],
                reasoning=r["reasoning"] or "",
                next_steps=[],
            )
            by_id = {e["id"]: Evidence(e["id"], e["kind"], e["text"]) for e in r["evidence"]}
            v = await judge_faithfulness(judge, h, by_id)
            judged[r["row_id"]] = v.verdict
    with (OUT / "to_label.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["row_id", "hypothesis", "reasoning", "cited_evidence", "human_verdict"])
        for r in rows:
            ev = "\n".join(f"[{e['id']}] {e['text'][:400]}" for e in r["evidence"]) or "(none)"
            w.writerow([r["row_id"], r["hypothesis"], r["reasoning"], ev, ""])
    (OUT / "judge_verdicts.json").write_text(json.dumps(judged, indent=1), encoding="utf-8")
    print(f"wrote {len(rows)} rows to {OUT / 'to_label.csv'}")
    print(f"fill human_verdict with one of: {', '.join(VERDICTS)}")


def score() -> None:
    judged = json.loads((OUT / "judge_verdicts.json").read_text(encoding="utf-8"))
    with (OUT / "to_label.csv").open(encoding="utf-8") as f:
        human = {r["row_id"]: r["human_verdict"].strip() for r in csv.DictReader(f)}
    pairs = [(human[k], judged[k]) for k in judged if human.get(k) in VERDICTS]
    if not pairs:
        sys.exit("no labelled rows yet: fill human_verdict in eval/calibration/to_label.csv")
    h, j = [p[0] for p in pairs], [p[1] for p in pairs]
    agree = sum(a == b for a, b in pairs) / len(pairs)
    kappa = cohens_kappa(h, j)
    print(f"labelled rows: {len(pairs)}  raw agreement: {agree:.1%}  Cohen's kappa: {kappa:.3f}")
    print("confusion (human -> judge):")
    for hv in VERDICTS:
        print(
            f"  {hv:20} "
            + "  ".join(
                f"{jv[:4]}={sum(1 for a, b in pairs if a == hv and b == jv)}" for jv in VERDICTS
            )
        )
    (OUT / "agreement.json").write_text(
        json.dumps({"n": len(pairs), "agreement": agree, "kappa": kappa}, indent=1),
        encoding="utf-8",
    )


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "export":
        asyncio.run(export(Path(sys.argv[2])))
    elif len(sys.argv) == 2 and sys.argv[1] == "score":
        score()
    else:
        sys.exit(__doc__)
