import json
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.remediation.graph import build_graph
from app.remediation.sandbox import apply_and_check
from app.remediation.schema import Edit
from tests.test_llm_gateway import Scripted, gateway

SRC = {
    "shop/payments.py": (
        "import asyncio\n\n"
        "pool = DBPool(size=8, acquire_timeout=2.0)\n\n\n"
        "async def charge(c):\n"
        "    await pool.query('INSERT ...')\n"
        "    return c\n"
    )
}


def check(name: str, res: Any) -> dict[str, Any]:
    return next(c for c in res.checks if c.name == name)


def test_sandbox_applies_and_diffs() -> None:
    res = apply_and_check(
        SRC,
        [
            Edit(
                file="shop/payments.py",
                search="pool = DBPool(size=8, acquire_timeout=2.0)",
                replace="pool = DBPool(size=16, acquire_timeout=2.0)",
            )
        ],
    )
    assert res.ok, res.errors()
    assert "-pool = DBPool(size=8" in res.diff and "+pool = DBPool(size=16" in res.diff
    assert res.diff.startswith("--- a/shop/payments.py")


def test_sandbox_tolerates_reindented_search() -> None:
    edit = Edit(
        file="shop/payments.py",
        search="await pool.query('INSERT ...')\nreturn c",  # model dropped the indentation
        replace="async with asyncio.timeout(5):\n    await pool.query('INSERT ...')\nreturn c",
    )
    res = apply_and_check(SRC, [edit])
    assert res.ok, res.errors()
    assert (
        "    async with asyncio.timeout(5):\n        await pool.query"
        in res.files["shop/payments.py"]
    )


def test_sandbox_rejects_bad_patches() -> None:
    res = apply_and_check(SRC, [Edit(file="shop/payments.py", search="pool =", replace="pool = (")])
    assert not res.ok and "would not compile" in check("all proposed edits used", res).detail
    res = apply_and_check(SRC, [Edit(file="shop/common.py", search="x", replace="y")])
    assert not check("only allowed files", res).ok
    res = apply_and_check(SRC, [Edit(file="shop/payments.py", search="nope", replace="y")])
    assert not check("all proposed edits used", res).ok
    assert not res.ok  # nothing usable left: blocking
    res = apply_and_check(
        SRC,
        [
            Edit(
                file="shop/payments.py",
                search="import asyncio",
                replace="import asyncio\nimport subprocess",
            )
        ],
    )
    assert not check("no unsafe calls or imports", res).ok


def proposal(search: str, replace: str) -> str:
    return json.dumps(
        {
            "summary": "bigger pool",
            "explanation": "more headroom",
            "risk": "low",
            "rollback": "revert",
            "tests": [],
            "edits": [{"file": "shop/payments.py", "search": search, "replace": replace}],
        }
    )


async def run_flow(script: list[str], decisions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    updates: list[dict[str, Any]] = []

    async def update(_: str, **fields: Any) -> None:
        updates.append(fields)

    graph = build_graph(gateway(Scripted("m", script)), update, InMemorySaver())
    cfg: Any = {"configurable": {"thread_id": "r1"}}
    state = {"remediation_id": "r1", "diagnosis": "pool exhausted", "sources": SRC}
    await graph.ainvoke(state, cfg)  # stops at the approval interrupt
    for d in decisions:
        await graph.ainvoke(Command(resume=d), cfg)
    return updates


def statuses(updates: list[dict[str, Any]]) -> list[str]:
    return [u["status"] for u in updates if "status" in u]


async def test_fix_waits_for_approval_then_finalizes() -> None:
    good = proposal(
        "pool = DBPool(size=8, acquire_timeout=2.0)", "pool = DBPool(size=16, acquire_timeout=2.0)"
    )
    updates = await run_flow([good], [])
    assert statuses(updates)[-1] == "awaiting_approval"  # paused, nothing approved yet
    assert "+pool = DBPool(size=16" in updates[-1]["diff"]

    updates = await run_flow([good], [{"action": "approve"}])
    assert statuses(updates)[-1] == "approved"


async def test_failed_check_triggers_repair_turn() -> None:
    bad = proposal("no such line", "x")
    good = proposal(
        "pool = DBPool(size=8, acquire_timeout=2.0)", "pool = DBPool(size=16, acquire_timeout=2.0)"
    )
    updates = await run_flow([bad, good], [])
    assert statuses(updates) == [
        "generating",
        "validating",
        "generating",
        "validating",
        "awaiting_approval",
    ]


async def test_revise_feeds_comment_back_then_reject_ends() -> None:
    a = proposal(
        "pool = DBPool(size=8, acquire_timeout=2.0)", "pool = DBPool(size=64, acquire_timeout=2.0)"
    )
    b = proposal(
        "pool = DBPool(size=8, acquire_timeout=2.0)", "pool = DBPool(size=12, acquire_timeout=2.0)"
    )
    updates = await run_flow(
        [a, b], [{"action": "revise", "comment": "64 is too many"}, {"action": "reject"}]
    )
    assert {"revisions": 1} in updates
    assert statuses(updates)[-1] == "rejected"


async def test_gives_up_after_max_attempts() -> None:
    bad = proposal("no such line", "x")
    updates = await run_flow([bad, bad, bad], [])
    assert statuses(updates)[-1] == "failed"
    assert "not found" in updates[-1]["error"]


def test_sandbox_keeps_good_edits_and_warns_about_dropped_ones() -> None:
    res = apply_and_check(
        SRC,
        [
            Edit(
                file="shop/payments.py",
                search="pool = DBPool(size=8, acquire_timeout=2.0)",
                replace="pool = DBPool(size=16, acquire_timeout=2.0)",
            ),
            Edit(
                file="shop/payments.py",
                search="async def charge(c):",
                replace="async def charge(c):\nbroken(",
            ),
            Edit(file="shop/payments.py", search="invented line", replace="x"),
        ],
    )
    assert res.ok  # one good edit survives; the two bad ones are reported, not fatal
    used = check("all proposed edits used", res)
    assert used.warning and "1 of 3 applied" in used.detail and "would not compile" in used.detail
    assert "+pool = DBPool(size=16" in res.diff and "broken(" not in res.diff


async def test_resubmitting_the_sent_back_patch_is_caught() -> None:
    same = proposal(
        "pool = DBPool(size=8, acquire_timeout=2.0)", "pool = DBPool(size=64, acquire_timeout=2.0)"
    )
    other = proposal(
        "pool = DBPool(size=8, acquire_timeout=2.0)", "pool = DBPool(size=12, acquire_timeout=2.0)"
    )
    updates = await run_flow(
        [same, same, other], [{"action": "revise", "comment": "64 is too many"}]
    )
    # after "revise": the copy fails the check, the repair turn produces a different patch
    assert statuses(updates)[-1] == "awaiting_approval"
    assert "+pool = DBPool(size=12" in updates[-1]["diff"]


def test_sandbox_undoes_double_escaping_and_ignores_no_op_edits() -> None:
    escaped = "pool = DBPool(size=8, acquire_timeout=2.0)\napp = 1"  # literal backslash-n
    src = {"shop/payments.py": "pool = DBPool(size=8, acquire_timeout=2.0)\napp = 1\n"}
    res = apply_and_check(
        src, [Edit(file="shop/payments.py", search=escaped, replace=escaped.replace("8", "16"))]
    )
    assert res.ok, res.errors()
    noop = apply_and_check(
        src, [Edit(file="shop/payments.py", search="app = 1", replace="app = 1")]
    )
    assert "identical" in check("all proposed edits used", noop).detail
