"""Turn source files into a normalised ParsedDoc: metadata + body + heading-structured sections."""

import hashlib
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import yaml

FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)
HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


@dataclass
class Section:
    path: list[str]  # heading breadcrumb, e.g. ["HighErrorRate", "Triage"]
    text: str


@dataclass
class ParsedDoc:
    uri: str
    title: str
    source_type: str  # runbook | postmortem | ...
    services: list[str]
    body: str
    sections: list[Section]
    content_hash: str
    event_time: datetime | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def service(self) -> str | None:
        """Single owning service, if there is exactly one."""
        return self.services[0] if len(self.services) == 1 else None


def _as_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)
    return None


def split_sections(body: str, title: str) -> list[Section]:
    """Split markdown into sections at headings, tracking the heading breadcrumb.

    Fenced code blocks are respected: a '#' inside ``` is not a heading.
    """
    sections: list[Section] = []
    stack: list[tuple[int, str]] = []
    buf: list[str] = []
    in_code = False

    def flush() -> None:
        text = "\n".join(buf).strip()
        if text:
            sections.append(Section(path=[h for _, h in stack] or [title], text=text))
        buf.clear()

    for line in body.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
        m = None if in_code else HEADING.match(line)
        if m:
            flush()
            level = len(m.group(1))
            if level == 1:  # the H1 is the document title, not a section
                stack.clear()
                continue
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, m.group(2)))
        else:
            buf.append(line)
    flush()
    return sections


_FOLDER_TYPES = {"runbooks": "runbook", "postmortems": "postmortem"}


def _type_from_path(path: Path) -> str:
    for part in reversed(path.parts):
        if part in _FOLDER_TYPES:
            return _FOLDER_TYPES[part]
    return "document"


def parse_markdown(path: Path, root: Path) -> ParsedDoc:
    raw = path.read_text(encoding="utf-8")
    meta: dict[str, Any] = {}
    body = raw
    if m := FRONTMATTER.match(raw):
        meta = yaml.safe_load(m.group(1)) or {}
        body = raw[m.end() :]

    first_h1 = next((h.group(2) for h in map(HEADING.match, body.splitlines()) if h), None)
    title = str(meta.get("title") or first_h1 or path.stem)
    services = meta.get("services") or ([meta["service"]] if meta.get("service") else [])
    source_type = str(meta.get("type") or _type_from_path(path))

    return ParsedDoc(
        uri=path.relative_to(root).as_posix(),
        title=title,
        source_type=source_type,
        services=[str(s) for s in services],
        body=body.strip(),
        sections=split_sections(body, title),
        content_hash=hashlib.sha256(raw.encode()).hexdigest(),
        event_time=_as_datetime(meta.get("date")),
        meta={k: v for k, v in meta.items() if k not in {"title", "type", "services", "date"}},
    )
