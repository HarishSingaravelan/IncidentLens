"""Chunking strategies. Selected by name in config so experiments can swap them (plan E1).

Token counts are approximate (words + punctuation). Exact tokenizer counts are not needed
to size chunks, and this keeps chunking independent of the embedding model.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.ingest.parsers import ParsedDoc

_TOKEN = re.compile(r"\w+|[^\w\s]")


def count_tokens(text: str) -> int:
    return len(_TOKEN.findall(text))


@dataclass
class ChunkDraft:
    text: str
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def tokens(self) -> int:
        return count_tokens(self.text)


# ---------------------------------------------------------------- primitives


def split_fixed(text: str, size: int, overlap: int) -> list[str]:
    """Sliding window over whitespace-separated words."""
    words = text.split()
    if not words:
        return []
    step = max(1, size - overlap)
    out = []
    for start in range(0, len(words), step):
        out.append(" ".join(words[start : start + size]))
        if start + size >= len(words):
            break
    return out


_SEPARATORS = ["\n\n", "\n", ". ", " "]


def split_recursive(text: str, size: int, overlap: int, seps: list[str] | None = None) -> list[str]:
    """Split on the coarsest separator that yields pieces under `size`, then pack pieces
    greedily into chunks, carrying `overlap` tokens of context into the next chunk."""
    seps = _SEPARATORS if seps is None else seps
    if count_tokens(text) <= size:
        return [text.strip()] if text.strip() else []
    if not seps:
        return split_fixed(text, size, overlap)

    sep, rest = seps[0], seps[1:]
    pieces: list[str] = []
    for part in text.split(sep):
        if count_tokens(part) > size:
            pieces.extend(split_recursive(part, size, overlap, rest))
        elif part.strip():
            pieces.append(part.strip())

    chunks: list[str] = []
    current: list[str] = []
    current_tokens = 0
    for piece in pieces:
        t = count_tokens(piece)
        if current and current_tokens + t > size:
            chunks.append(sep.join(current))
            # keep trailing pieces as overlap
            carry: list[str] = []
            carry_tokens = 0
            for prev in reversed(current):
                pt = count_tokens(prev)
                if carry_tokens + pt > overlap:
                    break
                carry.insert(0, prev)
                carry_tokens += pt
            current, current_tokens = carry, carry_tokens
        current.append(piece)
        current_tokens += t
    if current:
        chunks.append(sep.join(current))
    return chunks


def _header(doc: ParsedDoc, path: list[str] | None = None) -> str:
    """Contextual prefix so each chunk is self-describing when retrieved in isolation."""
    crumbs = " > ".join(p for p in (path or []) if p != doc.title)
    svc = f" [{', '.join(doc.services)}]" if doc.services else ""
    return f"{doc.title}{svc}" + (f" > {crumbs}" if crumbs else "") + "\n"


# ---------------------------------------------------------------- strategies


def fixed_token(doc: ParsedDoc, size: int, overlap: int) -> list[ChunkDraft]:
    """Baseline: blind sliding window over the whole body. No structure, no context prefix."""
    return [ChunkDraft(t) for t in split_fixed(doc.body, size, overlap)]


def recursive(doc: ParsedDoc, size: int, overlap: int) -> list[ChunkDraft]:
    """Respects paragraph/line/sentence boundaries; still unaware of headings."""
    return [ChunkDraft(t) for t in split_recursive(doc.body, size, overlap)]


def heading_aware(doc: ParsedDoc, size: int, overlap: int) -> list[ChunkDraft]:
    """One chunk per markdown section (split further if too long), each prefixed with
    title, services and heading breadcrumb. Small adjacent sections under the same parent
    are merged so we don't index 10-token fragments."""
    drafts: list[ChunkDraft] = []
    pending: list[tuple[list[str], str]] = []

    def emit() -> None:
        if not pending:
            return
        path = pending[0][0]
        text = "\n\n".join(
            (f"{p[-1]}\n{t}" if i > 0 and p != path else t) for i, (p, t) in enumerate(pending)
        )
        header = _header(doc, path)
        for part in split_recursive(text, size - count_tokens(header), overlap):
            drafts.append(ChunkDraft(header + part, {"section": " > ".join(path)}))
        pending.clear()

    for sec in doc.sections:
        sec_tokens = count_tokens(sec.text)
        pending_tokens = sum(count_tokens(t) for _, t in pending)
        same_parent = bool(pending) and pending[0][0][:-1] == sec.path[:-1]
        if pending and (not same_parent or pending_tokens + sec_tokens > size // 2):
            emit()
        pending.append((sec.path, sec.text))
    emit()
    return drafts


def postmortem_sections(doc: ParsedDoc, size: int, overlap: int) -> list[ChunkDraft]:
    """For postmortems: one chunk per top-level section, each carrying the summary so a
    'Timeline' or 'Lessons' chunk still says what the incident was about."""
    if doc.source_type != "postmortem":
        return heading_aware(doc, size, overlap)
    summary = next((s.text for s in doc.sections if s.path[-1].lower() == "summary"), "")
    summary_line = summary.split("\n")[0][:300]
    drafts = []
    for sec in doc.sections:
        name = sec.path[-1]
        prefix = _header(doc, sec.path)
        if name.lower() != "summary" and summary_line:
            prefix += f"Incident summary: {summary_line}\n"
        for part in split_recursive(sec.text, size - count_tokens(prefix), overlap):
            drafts.append(ChunkDraft(prefix + part, {"section": " > ".join(sec.path)}))
    return drafts


Chunker = Callable[[ParsedDoc, int, int], list[ChunkDraft]]

CHUNKERS: dict[str, Chunker] = {
    "fixed_token": fixed_token,
    "recursive": recursive,
    "heading_aware": heading_aware,
    "postmortem_sections": postmortem_sections,
}


def get_chunker(name: str) -> Chunker:
    try:
        return CHUNKERS[name]
    except KeyError:
        raise ValueError(f"unknown chunker {name!r}; choose from {sorted(CHUNKERS)}") from None
