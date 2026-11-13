from pathlib import Path

import pytest

from app.ingest.chunkers import (
    CHUNKERS,
    count_tokens,
    get_chunker,
    split_fixed,
    split_recursive,
)
from app.ingest.parsers import parse_markdown, split_sections

RUNBOOK = """---
title: DBPoolSaturated
type: runbook
services: [payments, orders]
alert: DBPoolSaturated
---

# DBPoolSaturated

Fires when the pool is nearly full.

## Triage

1. Check the pool metric.

```
# not a heading inside a code block
SELECT 1;
```

## Mitigation

Roll back.
"""

POSTMORTEM = """---
id: PM-1
title: Payments outage
date: 2025-06-11
services: [payments]
---

# PM-1: Payments outage

## Summary
Checkout failed because the pool leaked.

## Timeline
- 10:00 deploy
- 10:05 alert

## Root cause
A transaction was never committed.
"""


@pytest.fixture
def kb(tmp_path: Path) -> Path:
    (tmp_path / "runbooks").mkdir()
    (tmp_path / "postmortems" / "internal").mkdir(parents=True)
    (tmp_path / "runbooks" / "db.md").write_text(RUNBOOK)
    (tmp_path / "postmortems" / "internal" / "pm1.md").write_text(POSTMORTEM)
    return tmp_path


def test_parse_frontmatter_and_type(kb: Path) -> None:
    rb = parse_markdown(kb / "runbooks" / "db.md", kb)
    assert rb.title == "DBPoolSaturated"
    assert rb.source_type == "runbook"
    assert rb.services == ["payments", "orders"]
    assert rb.service is None  # multi-service doc has no single owner
    assert rb.uri == "runbooks/db.md"
    assert rb.meta["alert"] == "DBPoolSaturated"

    pm = parse_markdown(kb / "postmortems" / "internal" / "pm1.md", kb)
    assert pm.source_type == "postmortem"  # inferred from folder, not frontmatter
    assert pm.service == "payments"
    assert pm.event_time is not None and pm.event_time.year == 2025


def test_sections_ignore_code_fences_and_h1() -> None:
    body = RUNBOOK.split("---\n", 2)[2]
    sections = split_sections(body, "DBPoolSaturated")
    paths = [s.path for s in sections]
    assert paths == [["DBPoolSaturated"], ["Triage"], ["Mitigation"]]
    assert "# not a heading" in sections[1].text


def test_content_hash_changes_with_content(kb: Path) -> None:
    f = kb / "runbooks" / "db.md"
    h1 = parse_markdown(f, kb).content_hash
    f.write_text(RUNBOOK + "\nextra\n")
    assert parse_markdown(f, kb).content_hash != h1


def test_split_fixed_overlap() -> None:
    text = " ".join(f"w{i}" for i in range(25))
    chunks = split_fixed(text, size=10, overlap=3)
    assert chunks[0].split()[-3:] == chunks[1].split()[:3]
    assert chunks[-1].split()[-1] == "w24"


def test_split_recursive_respects_size_and_paragraphs() -> None:
    paras = [" ".join(["word"] * 40) for _ in range(5)]
    chunks = split_recursive("\n\n".join(paras), size=100, overlap=0)
    assert all(count_tokens(c) <= 100 for c in chunks)
    assert len(chunks) == 3  # 2 + 2 + 1 paragraphs


@pytest.mark.parametrize("name", sorted(CHUNKERS))
def test_every_chunker_covers_the_document(kb: Path, name: str) -> None:
    doc = parse_markdown(kb / "postmortems" / "internal" / "pm1.md", kb)
    chunks = get_chunker(name)(doc, 300, 40)
    joined = " ".join(c.text for c in chunks)
    for phrase in ("pool leaked", "10:05 alert", "never committed"):
        assert phrase in joined


def test_heading_aware_prefixes_context(kb: Path) -> None:
    doc = parse_markdown(kb / "runbooks" / "db.md", kb)
    chunks = get_chunker("heading_aware")(doc, 300, 40)
    assert all(c.text.startswith("DBPoolSaturated [payments, orders]") for c in chunks)


def test_postmortem_sections_carry_summary(kb: Path) -> None:
    doc = parse_markdown(kb / "postmortems" / "internal" / "pm1.md", kb)
    chunks = get_chunker("postmortem_sections")(doc, 300, 40)
    root_cause = next(c for c in chunks if c.meta["section"] == "Root cause")
    assert "Incident summary: Checkout failed because the pool leaked." in root_cause.text


def test_unknown_chunker() -> None:
    with pytest.raises(ValueError, match="unknown chunker"):
        get_chunker("nope")
