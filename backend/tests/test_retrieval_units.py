import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest

from app.retrieval.fusion import cap_per_document, reciprocal_rank_fusion
from app.retrieval.query_builder import AlertContext, build_query
from app.retrieval.signatures import mask, mine_signatures
from app.retrieval.sparse import CorpusStats, bm25, or_tsquery, parse_tsvector
from app.retrieval.temporal import decay, score_deploys
from app.retrieval.topology import Topology

TOPO = Topology(
    {
        "gateway": {"calls": ["orders"]},
        "orders": {"calls": ["inventory", "payments"], "uses": ["shop-redis"]},
        "payments": {"calls": ["payment-provider"]},
        "inventory": {"calls": []},
        "payment-provider": {"external": True, "calls": []},
    }
)

# ---------------------------------------------------------------- fusion


def test_rrf_rewards_agreement_between_rankers() -> None:
    fused = reciprocal_rank_fusion([["a", "b", "c"], ["c", "a", "d"]], k=60)
    order = [key for key, _ in fused]
    assert order[0] == "a"  # rank 1 + rank 2 beats rank 3 + rank 1
    assert set(order) == {"a", "b", "c", "d"}
    assert fused[0][1] == pytest.approx(1 / 61 + 1 / 62)


def test_rrf_weights() -> None:
    fused = dict(reciprocal_rank_fusion([["a"], ["b"]], weights=[1.0, 2.0]))
    assert fused["b"] == pytest.approx(2 * fused["a"])


@dataclass
class _Hit:
    document_id: str
    name: str


def test_cap_per_document_preserves_order() -> None:
    hits = [_Hit("d1", "1"), _Hit("d1", "2"), _Hit("d1", "3"), _Hit("d2", "4"), _Hit("d1", "5")]
    assert [h.name for h in cap_per_document(hits, 2)] == ["1", "2", "4"]
    assert len(cap_per_document(hits, 0)) == 5


# ---------------------------------------------------------------- BM25


def test_parse_tsvector() -> None:
    tsv = "'pool':3,7 'queuepool':5 'o''brien':1 'stripped'"
    assert parse_tsvector(tsv) == {"pool": 2, "queuepool": 1, "o'brien": 1, "stripped": 1}


def test_bm25_prefers_rare_terms() -> None:
    stats = CorpusStats(n_docs=100, avg_len=50, df={"payment": 80, "queuepool": 2}, loaded_at=0)
    common = bm25(["payment", "queuepool"], {"payment": 3}, stats)
    rare = bm25(["payment", "queuepool"], {"queuepool": 1}, stats)
    assert rare > common  # one rare match outweighs three common ones


def test_bm25_length_normalisation() -> None:
    stats = CorpusStats(n_docs=100, avg_len=50, df={"leak": 5}, loaded_at=0)
    short = bm25(["leak"], {"leak": 1, "x": 9}, stats)
    long = bm25(["leak"], {"leak": 1, "x": 199}, stats)
    assert short > long


def test_or_tsquery_escapes_quotes() -> None:
    assert or_tsquery(["pool", "o'brien"]) == "'pool' | 'o''brien'"


# ---------------------------------------------------------------- signatures


def test_mask_keeps_diagnostic_detail() -> None:
    m = mask(
        "upstream inventory timed out after 3.0s (GET http://inventory:8080/items) id ord_9f8e7d6c5b4a"
    )
    assert "http://inventory:8080/items" in m  # URL and port preserved
    assert "<NUM>" in m and "<ID>" in m
    assert mask("KeyError: 'EUR'") == "KeyError: 'EUR'"


def test_mine_signatures_groups_and_ranks() -> None:
    pool = "QueuePool limit of size 8 overflow 0 reached, connection timed out, timeout 2.00"
    records = (
        [{"service": "payments", "level": "error", "msg": "request failed"}] * 50
        + [
            {
                "service": "payments",
                "level": "error",
                "msg": pool,
                "error": "sqlalchemy.exc.TimeoutError: " + pool,
            }
        ]
        * 30
        + [
            {"service": "payments", "level": "warning", "msg": f"slow query still running req {i}"}
            for i in range(5)
        ]
    )
    sigs = mine_signatures(records)
    assert sigs[0].error_type == "sqlalchemy.exc.TimeoutError"  # specific before generic
    assert sigs[0].count == 30
    assert "size 8" in sigs[0].sample and "<NUM>" in sigs[0].template
    slow = next(s for s in sigs if s.template.startswith("slow query"))
    assert slow.count == 5  # the varying number was masked into one template
    assert sigs[-1].is_generic


def test_generic_message_uses_error_text() -> None:
    records = [
        {"service": "payments", "msg": "unhandled exception", "error": "builtins.KeyError: 'EUR'"},
        {"service": "payments", "msg": "unhandled exception", "error": "builtins.TypeError: bad"},
    ]
    sigs = mine_signatures(records)
    assert {s.template for s in sigs} == {"'EUR'", "bad"}
    assert all(not s.is_generic for s in sigs)


# ---------------------------------------------------------------- query builder


def test_build_query_uses_specific_signatures_only() -> None:
    sigs = mine_signatures(
        [{"service": "orders", "msg": "request failed"}] * 10
        + [
            {
                "service": "orders",
                "msg": "cannot connect to upstream inventory at http://inventory:8080/items",
            }
        ]
    )
    q = build_query(
        AlertContext(
            "UpstreamConnectionErrors",
            "orders",
            summary="orders: cannot connect to inventory",
            labels={"upstream": "inventory"},
        ),
        sigs,
    )
    assert q.startswith("UpstreamConnectionErrors. orders. upstream inventory")
    assert "http://inventory:8080/items" in q
    assert "request failed" not in q


# ---------------------------------------------------------------- topology & time


def test_topology_relations() -> None:
    assert TOPO.upstreams("orders") == {"inventory", "payments", "shop-redis"}
    assert TOPO.callers("orders") == {"gateway"}
    assert TOPO.relation("orders", "inventory") == "upstream"
    assert TOPO.relation("orders", "gateway") == "caller"
    assert TOPO.relation("payments", "inventory") == "unrelated"
    assert "payment-provider" in TOPO.external


@dataclass
class _Deploy:
    service: str
    deployed_at: datetime
    sha: str = ""


def test_decay() -> None:
    tau = timedelta(hours=1)
    assert decay(timedelta(0), tau) == 1.0
    assert decay(tau, tau) == pytest.approx(0.3679, abs=1e-4)


def test_score_deploys_relative_to_alert_time() -> None:
    alert = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)
    deploys = [
        _Deploy("orders", alert - timedelta(minutes=3), "recent-same"),
        _Deploy("inventory", alert - timedelta(minutes=3), "recent-upstream"),
        _Deploy("orders", alert - timedelta(hours=5), "old-same"),
        _Deploy("payments", alert - timedelta(minutes=1), "recent-unrelated-ish"),
        _Deploy("orders", alert + timedelta(minutes=10), "after-alert"),
        _Deploy("orders", alert - timedelta(days=3), "too-old"),
    ]
    ranked = score_deploys(deploys, alert, "orders", TOPO)
    shas = [r.deploy.sha for r in ranked]
    assert shas[0] == "recent-same"
    assert shas.index("recent-upstream") < shas.index("old-same")
    assert "after-alert" not in shas and "too-old" not in shas
    assert ranked[0].minutes_before_alert == 3.0 and ranked[0].relation == "same"


def test_score_deploys_is_replay_stable() -> None:
    """Same inputs -> same scores, no matter when we run (no datetime.now())."""
    alert = datetime(2024, 1, 1, tzinfo=UTC)
    d = [_Deploy("orders", alert - timedelta(minutes=30), str(uuid.uuid4()))]
    assert score_deploys(d, alert, "orders", TOPO)[0].score == pytest.approx(
        decay(timedelta(minutes=30), timedelta(hours=1)), abs=1e-4
    )


def test_query_prefers_origin_signatures_over_passthrough() -> None:
    records = (
        [
            {
                "service": "gateway",
                "level": "error",
                "msg": "upstream orders returned 502 for POST http://orders:8000/orders",
            }
        ]
        * 200
        + [
            {
                "service": "orders",
                "level": "error",
                "msg": "upstream payments returned 500 for POST http://payments:8000/charge",
            }
        ]
        * 200
        + [
            {
                "service": "payments",
                "level": "error",
                "msg": "QueuePool limit of size 8 overflow 0 reached",
                "error": "sqlalchemy.exc.TimeoutError: x",
            }
        ]
        * 50
        + [{"service": "payments", "level": "warning", "msg": "slow query still running"}] * 5
        + [{"service": "inventory", "level": "warning", "msg": "insufficient stock, replenishing"}]
        * 80
    )
    q = build_query(
        AlertContext("DBPoolSaturated", "payments"), mine_signatures(records), max_signatures=3
    )
    assert "returned" not in q  # pass-throughs dropped
    assert q.index("QueuePool") < q.index("slow query")  # alert's own service first
    assert "QueuePool" in q and "slow query" in q and "replenishing" in q


def test_passthrough_kept_when_nothing_else() -> None:
    records = [
        {
            "service": "orders",
            "msg": "upstream payments returned 504 for POST http://payments:8000/charge",
        }
    ]
    q = build_query(AlertContext("HighErrorRate", "orders"), mine_signatures(records))
    assert "upstream payments returned 504" in q
