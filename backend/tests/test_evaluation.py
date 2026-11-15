from pathlib import Path
from typing import Any

import pytest

from app.config import get_settings
from app.evaluation import metrics as M
from app.evaluation.llm import CachedGateway
from app.evaluation.suites import resolve
from app.llm.types import LLMRequest
from tests.test_llm_gateway import Scripted


def test_recall_mrr_ndcg() -> None:
    ranked = ["a", "x", "b", "y", "c"]
    rel = {"a", "b", "z"}
    assert M.recall_at_k(ranked, rel, 1) == pytest.approx(1 / 3)
    assert M.recall_at_k(ranked, rel, 5) == pytest.approx(2 / 3)
    assert M.reciprocal_rank(["x", "y", "a"], rel) == pytest.approx(1 / 3)
    assert M.reciprocal_rank(["x"], rel) == 0.0
    assert M.ndcg_at_k(["a", "b", "z"], rel, 3) == pytest.approx(1.0)  # perfect order
    assert 0 < M.ndcg_at_k(ranked, rel, 5) < 1
    assert M.ndcg_at_k(["x", "a"], rel, 2) < M.ndcg_at_k(["a", "x"], rel, 2)  # rank matters


def test_percentile_and_kappa() -> None:
    assert M.percentile([5, 1, 3, 2, 4], 50) == 3
    assert M.percentile(list(range(1, 101)), 95) == 95
    assert M.cohens_kappa(["y", "n", "y", "n"], ["y", "n", "y", "n"]) == 1.0
    assert M.cohens_kappa(["y", "y", "n", "n"], ["y", "n", "y", "n"]) == pytest.approx(0.0)
    with pytest.raises(ValueError):
        M.cohens_kappa(["y"], [])


def test_resolve_matches_path_or_title() -> None:
    docs = {
        "runbooks/db.md": "DBPoolSaturated",
        "postmortems/public/PUB-002-amazon.md": "Amazon: Seoul region DNS",
    }
    assert resolve(["runbooks/db.md", "Seoul region"], docs) == set(docs)
    assert resolve(["nope"], docs) == set()


async def test_cached_gateway_hits_disk_and_skips_llm_calls_table(tmp_path: Path) -> None:
    p = Scripted("ollama", ["first answer"])
    gw = CachedGateway(p, tmp_path)
    gw.max_retries = 0
    req = LLMRequest(system="s", prompt="same prompt", purpose="analysis")
    a = await gw.complete(req)
    b = await gw.complete(LLMRequest(system="s", prompt="same prompt", purpose="analysis"))
    assert a.text == b.text == "first answer"
    assert p.calls == 1 and (gw.hits, gw.misses) == (1, 1)  # second call came from disk
    with pytest.raises(
        IndexError
    ):  # a different prompt is a cache miss -> real call (script empty)
        await gw.complete(LLMRequest(system="s", prompt="other prompt", purpose="analysis"))
    assert get_settings() is not None


def _replay_case(cid: str, top1: bool, verdict: str, evidence: bool = True) -> dict[str, Any]:
    ev = [{"id": "L1", "kind": "log", "text": "QueuePool  limit\nreached"}] if evidence else []
    return {
        "id": cid,
        "label": "payments.db_pool_exhaustion",
        "top1": top1,
        "judge_note": f"{verdict}: because",
        "extra": {
            "retrieval_query": "DBPoolSaturated payments",
            "hypotheses": [{"cause": "pool leak", "reasoning": "L1 shows it", "evidence": ev}],
        },
    }


def test_deepeval_cases_and_summary() -> None:
    from app.evaluation.deepeval_suite import build_cases, summarize

    results = {
        "results": {
            "replay": {
                "cases": [
                    _replay_case("a", True, "supported"),
                    _replay_case("b", False, "supported"),
                    {"id": "c", "label": "x", "top1": False, "judge_note": None, "extra": {}},
                ]
            }
        }
    }
    cases = build_cases(results)
    assert [c["id"] for c in cases] == ["a", "b"]  # no hypotheses -> skipped
    assert cases[0]["context"] == ["[L1] QueuePool limit reached"]  # whitespace collapsed
    assert cases[0]["custom_score"] == 1.0
    cases[0] |= {"de_faithfulness": 0.9, "de_context_relevancy": 0.8}
    cases[1] |= {"de_faithfulness": 0.2, "de_context_relevancy": 0.6}
    s = summarize(cases)
    assert s["judge_agreement"] == 0.5  # DeepEval fails b, the custom judge passes it
    assert s["deepeval_faithfulness_top1_right"] == 0.9
    assert s["deepeval_faithfulness_top1_wrong"] == 0.2
