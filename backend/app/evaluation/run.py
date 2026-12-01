"""Run an experiment and record the results.

    python -m app.evaluation.run --config ../eval/experiments/baseline.yaml
    python -m app.evaluation.run --config ../eval/experiments/baseline.yaml --suite retrieval

Writes eval/results/<timestamp>_<name>.{md,json} and an eval_runs row (shown on the Evals
page). LLM responses are cached under eval/.cache, so re-runs cost nothing.
"""

import argparse
import asyncio
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import httpx
import yaml
from pydantic import BaseModel, Field

from app.analysis.prompt import PROMPT_VERSION
from app.db import SessionLocal
from app.evaluation.judge import JUDGE_VERSION
from app.evaluation.llm import ModelSpec, make_gateway
from app.evaluation.suites import document_titles, load_cases, run_replay, run_retrieval
from app.llm.types import AllProvidersFailed, LLMRequest
from app.models import EvalRun
from app.retrieval.types import RetrievalConfig

REPO = Path(__file__).resolve().parents[3]
GOLDEN = REPO / "data" / "golden"
RESULTS = REPO / "eval" / "results"
CACHE = REPO / "eval" / ".cache"


class ExperimentConfig(BaseModel):
    name: str
    description: str = ""
    suites: list[Literal["retrieval", "replay"]] = ["retrieval", "replay"]
    retrieval: RetrievalConfig = Field(default_factory=RetrievalConfig)
    analysis_retrieval: RetrievalConfig = Field(
        default_factory=lambda: RetrievalConfig(k=6, rerank=True)
    )
    llm: ModelSpec = Field(default_factory=ModelSpec)
    judge: ModelSpec | None = Field(default_factory=lambda: ModelSpec(model="llama3:latest"))
    replay_cases: str = "*"
    analyzer: Literal["pipeline", "agent"] = "pipeline"


def git_sha() -> str | None:
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain"], cwd=REPO, capture_output=True, text=True
        ).stdout
        return sha + ("-dirty" if dirty.strip() else "")
    except (OSError, subprocess.CalledProcessError):
        return None


def headline(results: dict[str, Any]) -> dict[str, Any]:
    """Flat metrics for the eval_runs table / Evals page."""
    out: dict[str, Any] = {}
    if r := results.get("retrieval"):
        o = r["overall"]
        out |= {
            "recall_at_5": o["recall_at_5"],
            "recall_at_10": o["recall_at_10"],
            "mrr": o["mrr"],
            "ndcg_at_10": o["ndcg_at_10"],
            "retrieval_latency_p95_ms": o["latency_p95_ms"],
        }
    if r := results.get("replay"):
        o = r["overall"]
        out |= {
            "top1_accuracy": o["top1_accuracy"],
            "top3_accuracy": o["top3_accuracy"],
            "decoy_top1_accuracy": o["decoy_top1_accuracy"],
            "context_recall": o["context_recall"],
            "citation_validity": o["citation_validity"],
            "faithfulness": o["faithfulness"],
            "latency_p95_ms": o["llm_latency_p95_ms"],
            "replay_cases": o["n"],
        }
    return out


def pct(v: float | None) -> str:
    return "–" if v is None else f"{v * 100:.1f}%"


def to_markdown(cfg: ExperimentConfig, results: dict[str, Any], meta: dict[str, Any]) -> str:
    lines = [
        f"# Eval: {cfg.name}",
        "",
        f"{cfg.description}".strip(),
        "",
        f"- commit: `{meta['git_sha']}` · prompt `{PROMPT_VERSION}` · judge `{JUDGE_VERSION}` · {meta['started_at']}",
        f"- generator: `{cfg.llm.provider}/{cfg.llm.model}` · judge: "
        + (f"`{cfg.judge.provider}/{cfg.judge.model}`" if cfg.judge else "none"),
        f"- LLM cache: {meta.get('cache', {})}",
        "",
    ]
    if r := results.get("retrieval"):
        lines += [
            f"## Retrieval ({r['overall']['n']} queries) · mode `{cfg.retrieval.mode}`, rerank {cfg.retrieval.rerank}, max_per_doc {cfg.retrieval.max_per_doc}",
            "",
            "| query type | n | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | p95 ms |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for name, o in [("**all**", r["overall"]), *r["by_type"].items()]:
            lines.append(
                f"| {name} | {o['n']} | {pct(o['recall_at_3'])} | {pct(o['recall_at_5'])} | "
                f"{pct(o['recall_at_10'])} | {o['mrr']:.3f} | {o['ndcg_at_10']:.3f} | {o['latency_p95_ms']:.0f} |"
            )
        if r["misses"]:
            lines += [
                "",
                f"Queries with no relevant document in the top {10}: "
                + ", ".join(m["id"] for m in r["misses"]),
            ]
        lines.append("")
    if r := results.get("replay"):
        o = r["overall"]
        lines += [
            f"## Replay ({o['n']} incidents)",
            "",
            "| metric | value |",
            "|---|---|",
            f"| root cause top-1 | {pct(o['top1_accuracy'])} |",
            f"| root cause top-3 | {pct(o['top3_accuracy'])} |",
            f"| top-1 on decoy-deploy cases | {pct(o['decoy_top1_accuracy'])} |",
            f"| context recall (key docs retrieved) | {pct(o['context_recall'])} |",
            f"| citation validity | {pct(o['citation_validity'])} |",
            f"| faithfulness (LLM judge) | {pct(o['faithfulness'])} |",
            f"| degraded analyses | {o['degraded']} |",
            f"| LLM latency p50 / p95 | {o['llm_latency_p50_ms']:.0f} / {o['llm_latency_p95_ms']:.0f} ms |",
            f"| prompt tokens (mean) | {o['prompt_tokens_mean']:.0f} |",
            "",
            "| scenario | n | top-1 | top-3 |",
            "|---|---|---|---|",
        ]
        for s, v in r["by_scenario"].items():
            lines.append(f"| {s} | {v['n']} | {pct(v['top1'])} | {pct(v['top3'])} |")
        lines += [
            "",
            "| case | truth | predicted (ranked) | ok | context recall | judge |",
            "|---|---|---|---|---|---|",
        ]
        for c in r["cases"]:
            judge = (c["judge_note"] or "–").split(":")[0]
            lines.append(
                f"| {c['id']} | `{c['label']}` | {', '.join(f'`{p}`' for p in c['predicted']) or '–'} | "
                f"{'✓' if c['top1'] else ('top-3' if c['top3'] else '✗')} | {pct(c['context_recall'])} | {judge} |"
            )
    return "\n".join(lines) + "\n"


async def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True, type=Path)
    ap.add_argument("--suite", choices=["retrieval", "replay"], action="append")
    ap.add_argument("--no-db", action="store_true", help="don't record an eval_runs row")
    args = ap.parse_args(argv)

    cfg = ExperimentConfig(**yaml.safe_load(args.config.read_text(encoding="utf-8")))
    suites = args.suite or cfg.suites
    started = datetime.now(UTC)
    docs = await document_titles()
    if not docs:
        print("knowledge base is empty: run `make seed` first", file=sys.stderr)
        return 1

    results: dict[str, Any] = {}
    meta: dict[str, Any] = {
        "git_sha": git_sha(),
        "started_at": started.isoformat(timespec="seconds"),
    }
    if "retrieval" in suites:
        golden = [
            json.loads(x)
            for x in (GOLDEN / "retrieval.jsonl").read_text(encoding="utf-8").splitlines()
            if x.strip()
        ]
        results["retrieval"] = await run_retrieval(cfg.retrieval, golden, docs)
        print(
            f"retrieval: {json.dumps({k: round(v, 3) for k, v in results['retrieval']['overall'].items()})}"
        )
    if "replay" in suites:
        cases = load_cases(GOLDEN / "replay", cfg.replay_cases)
        relevance = json.loads((GOLDEN / "replay_relevance.json").read_text(encoding="utf-8"))
        async with httpx.AsyncClient(limits=httpx.Limits(max_connections=10)) as client:
            gen = make_gateway(cfg.llm, CACHE, client)
            judge = make_gateway(cfg.judge, CACHE, client) if cfg.judge else None
            # fail fast: an unreachable model (no credentials, wrong id) would otherwise
            # score every case as wrong and write a plausible-looking 0% result
            for name, gw in (("llm", gen), ("judge", judge)):
                if gw is None:
                    continue
                try:
                    await gw.complete(
                        LLMRequest(
                            system="", prompt="Reply with: ok", purpose="preflight", max_tokens=5
                        )
                    )
                except AllProvidersFailed as e:
                    print(f"{name} model unreachable, aborting: {e.attempts}", file=sys.stderr)
                    return 2
            results["replay"] = await run_replay(
                cfg.analysis_retrieval,
                cases,
                gen,
                judge,
                relevance,
                docs,
                cfg.analyzer,
                cfg.llm.model,
            )
            meta["cache"] = {
                "generator": f"{gen.hits} hit / {gen.misses} miss",
                "judge": f"{judge.hits} hit / {judge.misses} miss" if judge else None,
            }
        o = results["replay"]["overall"]
        print(f"replay: top1={o['top1_accuracy']:.3f} top3={o['top3_accuracy']:.3f} n={o['n']}")

    flat = headline(results)
    RESULTS.mkdir(parents=True, exist_ok=True)
    stem = f"{started:%Y%m%d-%H%M}_{cfg.name}"
    (RESULTS / f"{stem}.json").write_text(
        json.dumps(
            {"config": cfg.model_dump(), "meta": meta, "headline": flat, "results": results},
            indent=1,
            default=str,
        ),
        encoding="utf-8",
    )
    (RESULTS / f"{stem}.md").write_text(to_markdown(cfg, results, meta), encoding="utf-8")
    if not args.no_db:
        async with SessionLocal() as s, s.begin():
            s.add(
                EvalRun(
                    name=cfg.name, git_sha=meta["git_sha"], config=cfg.model_dump(), metrics=flat
                )
            )
    print(f"wrote eval/results/{stem}.md")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
