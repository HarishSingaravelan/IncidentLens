"""Score a finished replay run with DeepEval, side by side with the custom judge.

    python -m app.evaluation.deepeval_suite eval/results/<run>.json [--judge llama3:latest]

Reads the replay cases of an existing results file (each case keeps its ranked hypotheses
and the full text of the evidence they cite), so nothing is regenerated. For the top-1
hypothesis of every case it runs two standard DeepEval RAG metrics with a local Ollama judge:

- FaithfulnessMetric: are the hypothesis's claims backed by the evidence it cites?
- ContextualRelevancyMetric: is that cited evidence relevant to the incident (the alert query)?

Then it compares DeepEval faithfulness with the custom faithfulness judge (judge.py) on the
same hypotheses (agreement + Cohen's kappa), and both against ground truth (was top-1 right?).

Optional dependency: pip install -e ".[eval]". Telemetry to Confident AI is switched off.
"""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "1")  # before deepeval is imported

from app.evaluation import metrics as M
from app.evaluation.judge import SCORE

REPO = Path(__file__).resolve().parents[3]
PASS = 0.5  # a hypothesis "passes" faithfulness at >= 0.5 (custom: supported / partially)


def build_cases(results: dict[str, Any]) -> list[dict[str, Any]]:
    """Top-1 hypothesis of every replay case, with its cited evidence and the custom verdict."""
    out = []
    for c in results["results"]["replay"]["cases"]:
        hyps = c["extra"].get("hypotheses") or []
        if not hyps:
            continue
        h = hyps[0]
        verdict = (c.get("judge_note") or "").split(":")[0].strip() or None
        out.append(
            {
                "id": c["id"],
                "label": c["label"],
                "top1": c["top1"],
                "input": c["extra"].get("retrieval_query") or c["label"],
                "output": f"{h['cause']}\n{h['reasoning']}",
                "context": [
                    f"[{e['id']}] {' '.join(e['text'].split())[:1500]}" for e in h["evidence"]
                ],
                "custom_verdict": verdict,
                "custom_score": SCORE.get(verdict) if verdict else None,
            }
        )
    return out


async def score(cases: list[dict[str, Any]], judge_model: str, base_url: str) -> None:
    from deepeval.metrics import ContextualRelevancyMetric, FaithfulnessMetric
    from deepeval.models import OllamaModel
    from deepeval.test_case import LLMTestCase

    model = OllamaModel(model=judge_model, base_url=base_url, temperature=0)
    for i, c in enumerate(cases, 1):
        if not c["context"]:
            c |= {"de_faithfulness": 0.0, "de_faithfulness_reason": "no evidence cited"}
            continue
        tc = LLMTestCase(
            input=c["input"], actual_output=c["output"], retrieval_context=c["context"]
        )
        for key, metric in (
            ("de_faithfulness", FaithfulnessMetric(model=model, threshold=PASS)),
            ("de_context_relevancy", ContextualRelevancyMetric(model=model, threshold=PASS)),
        ):
            try:
                await metric.a_measure(tc, _show_indicator=False)
                c[key], c[f"{key}_reason"] = metric.score, metric.reason
            except Exception as e:  # a malformed judge response fails one case, not the run
                c[key], c[f"{key}_reason"] = None, f"error: {type(e).__name__}: {e}"[:300]
        print(
            f"[{i}/{len(cases)}] {c['id']}: faithfulness={c.get('de_faithfulness')} "
            f"relevancy={c.get('de_context_relevancy')} custom={c['custom_verdict']}",
            flush=True,
        )


def summarize(cases: list[dict[str, Any]]) -> dict[str, Any]:
    def vals(key: str, rows: list[dict[str, Any]] | None = None) -> list[float]:
        return [float(c[key]) for c in (rows or cases) if c.get(key) is not None]

    both = [
        c for c in cases if c.get("de_faithfulness") is not None and c["custom_score"] is not None
    ]
    de_pass = ["pass" if c["de_faithfulness"] >= PASS else "fail" for c in both]
    cu_pass = ["pass" if c["custom_score"] >= PASS else "fail" for c in both]
    right = [c for c in cases if c["top1"]]
    wrong = [c for c in cases if not c["top1"]]
    return {
        "n": len(cases),
        "deepeval_faithfulness": M.mean(vals("de_faithfulness")),
        "deepeval_context_relevancy": M.mean(vals("de_context_relevancy")),
        "custom_faithfulness": M.mean(vals("custom_score")),
        "judge_agreement": M.mean(
            [1.0 if a == b else 0.0 for a, b in zip(de_pass, cu_pass, strict=True)]
        )
        if both
        else None,
        "judge_kappa": M.cohens_kappa(de_pass, cu_pass) if both else None,
        "compared": len(both),
        "deepeval_faithfulness_top1_right": M.mean(vals("de_faithfulness", right))
        if right
        else None,
        "deepeval_faithfulness_top1_wrong": M.mean(vals("de_faithfulness", wrong))
        if wrong
        else None,
        "n_right": len(right),
        "n_wrong": len(wrong),
    }


def fmt(v: float | None, pct: bool = True) -> str:
    if v is None:
        return "–"
    return f"{v * 100:.1f}%" if pct else f"{v:.2f}"


def to_markdown(src: str, judge_model: str, s: dict[str, Any], cases: list[dict[str, Any]]) -> str:
    lines = [
        f"# DeepEval: {Path(src).stem}",
        "",
        f"Top-1 hypothesis of each replay case, judged by `ollama/{judge_model}` through DeepEval.",
        "",
        "| metric | value |",
        "|---|---|",
        f"| DeepEval Faithfulness (mean) | {fmt(s['deepeval_faithfulness'])} |",
        f"| DeepEval Contextual Relevancy (mean) | {fmt(s['deepeval_context_relevancy'])} |",
        f"| custom judge faithfulness (mean) | {fmt(s['custom_faithfulness'])} |",
        f"| DeepEval vs custom judge, pass/fail agreement | {fmt(s['judge_agreement'])} (n={s['compared']}) |",
        f"| Cohen's kappa (DeepEval vs custom) | {fmt(s['judge_kappa'], pct=False)} |",
        f"| DeepEval faithfulness when top-1 was right / wrong | "
        f"{fmt(s['deepeval_faithfulness_top1_right'])} (n={s['n_right']}) / "
        f"{fmt(s['deepeval_faithfulness_top1_wrong'])} (n={s['n_wrong']}) |",
        "",
        "| case | truth | top-1 right | DeepEval faithfulness | DeepEval relevancy | custom judge |",
        "|---|---|---|---|---|---|",
    ]
    for c in cases:
        lines.append(
            f"| {c['id']} | `{c['label']}` | {'✓' if c['top1'] else '✗'} | "
            f"{fmt(c.get('de_faithfulness'), pct=False)} | {fmt(c.get('de_context_relevancy'), pct=False)} | "
            f"{c['custom_verdict'] or '–'} |"
        )
    return "\n".join(lines) + "\n"


async def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("results", type=Path, help="eval/results/<run>.json with a replay suite")
    ap.add_argument("--judge", default="llama3:latest", help="Ollama model used as the judge")
    ap.add_argument("--limit", type=int, default=0, help="only the first N cases (smoke test)")
    args = ap.parse_args(argv)

    results = json.loads(args.results.read_text(encoding="utf-8"))
    if "replay" not in results.get("results", {}):
        print("results file has no replay suite", file=sys.stderr)
        return 1
    cases = build_cases(results)
    if args.limit:
        cases = cases[: args.limit]
    base_url = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
    await score(cases, args.judge, base_url)
    s = summarize(cases)

    stem = args.results.stem + "_deepeval"
    out_dir = REPO / "eval" / "results"
    (out_dir / f"{stem}.json").write_text(
        json.dumps(
            {"source": args.results.name, "judge": args.judge, "summary": s, "cases": cases},
            indent=1,
        ),
        encoding="utf-8",
    )
    (out_dir / f"{stem}.md").write_text(
        to_markdown(args.results.name, args.judge, s, cases), encoding="utf-8"
    )
    print(
        json.dumps({k: round(v, 3) if isinstance(v, float) else v for k, v in s.items()}, indent=1)
    )
    print(f"wrote eval/results/{stem}.md")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
