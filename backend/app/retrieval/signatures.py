"""Log template mining: collapse thousands of error lines into a few signatures.

"upstream inventory timed out after 3.0s (GET http://inventory:8000/items)" x 412 becomes one
signature with a count. Variable parts (ids, numbers, durations) are masked, but diagnostic
details are kept: URLs with their port, quoted values like 'EUR', and exception class names.
A small, explainable alternative to Drain3, and enough for structured JSON logs.
"""

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

_URL = re.compile(r"https?://[^\s)\"']+")
_MASKS = [
    (
        re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I),
        "<UUID>",
    ),
    (re.compile(r"\b(?:ord|ch|req)_[0-9a-z]{6,}\b", re.I), "<ID>"),
    (re.compile(r"\b[0-9a-f]{12,}\b", re.I), "<HEX>"),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"), "<IP>"),
    (re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?:ms|s|MiB|MB|KB|%)?(?![\w.])"), "<NUM>"),
]
# messages that only say "something failed" without saying what
GENERIC = {"request failed", "request completed", "slow request", "unhandled exception"}
# a service relaying a dependency's failure: tells you where to look next, not what broke
_PASSTHROUGH = re.compile(r"^upstream \S+ (returned <NUM>|rejected request)", re.I)


def mask(message: str) -> str:
    urls: list[str] = []

    def keep_url(m: re.Match[str]) -> str:
        url = re.sub(r"/[0-9a-z_]*\d[0-9a-z_]{5,}", "/<ID>", m.group(0), flags=re.I)
        urls.append(url)
        # placeholder must contain no digits, or the number mask below would rewrite it
        return "\x00" + chr(0xE000 + len(urls) - 1) + "\x00"

    out = _URL.sub(keep_url, message)
    for pattern, token in _MASKS:
        out = pattern.sub(token, out)
    return re.sub("\x00(.)\x00", lambda m: urls[ord(m.group(1)) - 0xE000], out)


@dataclass
class Signature:
    service: str
    template: str
    count: int
    level: str
    example: str
    sample: str = ""  # unmasked text of one occurrence (for building queries)
    error_type: str | None = None

    @property
    def is_generic(self) -> bool:
        return self.template.lower() in GENERIC and self.error_type is None

    @property
    def is_passthrough(self) -> bool:
        return bool(_PASSTHROUGH.match(self.template))

    def render(self) -> str:
        err = f" [{self.error_type}]" if self.error_type else ""
        return f"{self.service}: {self.template}{err} (x{self.count})"


def _error_type(error: str | None) -> str | None:
    """'sqlalchemy.exc.TimeoutError: QueuePool ...' -> 'sqlalchemy.exc.TimeoutError'"""
    if not error:
        return None
    head = error.split(":", 1)[0].strip()
    return head if re.fullmatch(r"[\w.]+", head) else None


def mine_signatures(records: Iterable[dict[str, Any]], top: int = 10) -> list[Signature]:
    """records: parsed JSON log lines with at least `msg`; optional service, level, error,
    and `_count` when the input is already aggregated (one record per distinct line).

    For generic messages ("unhandled exception") the template uses the error text instead,
    so a KeyError and a TypeError don't collapse into one signature."""
    counts: Counter[tuple[str, str, str, str | None]] = Counter()
    examples: dict[tuple[str, str, str, str | None], str] = {}
    samples: dict[tuple[str, str, str, str | None], str] = {}
    for r in records:
        msg = str(r.get("msg", "")).strip()
        if not msg:
            continue
        err = r.get("error")
        etype = _error_type(err)
        text = msg
        if msg.lower() in GENERIC and err:
            text = str(err).split(":", 1)[-1].strip() or msg
        key = (str(r.get("service", "?")), mask(text), str(r.get("level", "?")), etype)
        counts[key] += int(r.get("_count", 1))  # pre-aggregated input (Loki) carries counts
        examples.setdefault(key, f"{msg} | {err}" if err else msg)
        samples.setdefault(key, text)

    sigs = [
        Signature(
            service=s,
            template=t,
            count=n,
            level=lvl,
            example=examples[(s, t, lvl, e)],
            sample=samples[(s, t, lvl, e)],
            error_type=e,
        )
        for (s, t, lvl, e), n in counts.most_common()
    ]
    # informative signatures first, generic ones last; stable by count within each group
    sigs.sort(key=lambda sg: (sg.is_generic, -sg.count))
    return sigs[:top]
