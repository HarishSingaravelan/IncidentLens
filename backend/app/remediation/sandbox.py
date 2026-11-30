"""Apply a proposed fix to an in-memory copy of the source and check it ("compile" step).

Nothing here touches the real files or runs the code: edits are applied to strings, the result
is compiled with Python's own compiler, screened for dangerous constructs, and turned into a
unified diff the human reviews. Every check is reported, pass or fail, so the reviewer sees
exactly what was verified.
"""

import ast
import difflib
from dataclasses import dataclass, field

from app.remediation.schema import Edit

# calls a fix for a web service should never need; their presence fails review outright
FORBIDDEN_CALLS = {"eval", "exec", "compile", "__import__", "system", "popen", "rmtree"}
FORBIDDEN_IMPORTS = {"subprocess", "ctypes", "pickle", "marshal"}


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""
    warning: bool = False  # shown to the reviewer, but doesn't block the patch

    def as_dict(self) -> dict[str, object]:
        return {"name": self.name, "ok": self.ok, "detail": self.detail, "warning": self.warning}


@dataclass
class SandboxResult:
    files: dict[str, str]  # path -> new content (only files that changed)
    diff: str
    checks: list[Check] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(c.ok or c.warning for c in self.checks)

    def errors(self) -> list[str]:
        return [f"{c.name}: {c.detail}" for c in self.checks if not (c.ok or c.warning)]


def _unescape(text: str) -> str:
    """Small models sometimes double-escape the code they quote (a literal backslash-n instead
    of a line break). Undo that only when the text has no real line breaks at all."""
    if "\n" not in text and "\\n" in text:
        return text.replace("\\n", "\n").replace("\\t", "    ")
    return text


def _locate(src: str, search: str) -> tuple[int, int] | None:
    """Exact match first; then a match that ignores trailing whitespace and indentation
    differences per line (small models often re-indent the snippet they quote)."""
    if not search.strip():
        return None
    if src.count(search) == 1:
        i = src.index(search)
        return i, i + len(search)
    want = [ln.strip() for ln in search.strip("\n").splitlines()]
    lines = src.splitlines(keepends=True)
    hits = []
    for start in range(len(lines) - len(want) + 1):
        if all(lines[start + k].strip() == want[k] for k in range(len(want))):
            hits.append(start)
    if len(hits) != 1:
        return None
    a = sum(len(ln) for ln in lines[: hits[0]])
    b = a + sum(len(ln) for ln in lines[hits[0] : hits[0] + len(want)])
    return a, b


def _reindent(original_block: str, replace: str) -> str:
    """Give the replacement the indentation of the block it replaces."""
    first = next((ln for ln in original_block.splitlines() if ln.strip()), "")
    base = first[: len(first) - len(first.lstrip())]
    rep_lines = replace.strip("\n").splitlines()
    rep_first = next((ln for ln in rep_lines if ln.strip()), "")
    rep_base = rep_first[: len(rep_first) - len(rep_first.lstrip())]
    out = []
    for ln in rep_lines:
        body = ln[len(rep_base) :] if ln.startswith(rep_base) else ln.lstrip()
        out.append(base + body if ln.strip() else "")
    tail = "\n" if original_block.endswith("\n") else ""
    return "\n".join(out) + tail


def _safety(path: str, tree: ast.AST) -> list[str]:
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            name = (
                fn.id
                if isinstance(fn, ast.Name)
                else fn.attr
                if isinstance(fn, ast.Attribute)
                else ""
            )
            if name in FORBIDDEN_CALLS:
                problems.append(f"{path}:{node.lineno} calls {name}()")
        elif isinstance(node, ast.Import | ast.ImportFrom):
            mods = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
            )
            for m in mods:
                if m.split(".")[0] in FORBIDDEN_IMPORTS:
                    problems.append(f"{path}:{node.lineno} imports {m}")
    return problems


def apply_and_check(
    sources: dict[str, str], edits: list[Edit], max_changed_lines: int = 80
) -> SandboxResult:
    current = dict(sources)
    checks: list[Check] = []

    # 1. every edit targets an allowed file and matches exactly one place
    unknown = sorted({e.file for e in edits if e.file not in sources})
    checks.append(
        Check(
            "only allowed files",
            not unknown,
            f"not editable: {', '.join(unknown)}; allowed: {', '.join(sources)}" if unknown else "",
        )
    )
    # Edits are applied one at a time. One that doesn't match, or that breaks compilation, is
    # dropped and reported instead of sinking the whole patch: small models often get one edit
    # right and another wrong. The reviewer sees exactly what was dropped and why.
    applied, skipped = 0, []
    for i, e in enumerate(edits, 1):
        if e.file not in current:
            continue
        src = current[e.file]
        e = Edit(file=e.file, search=_unescape(e.search), replace=_unescape(e.replace))
        if e.search.strip() == e.replace.strip():
            skipped.append(f"edit {i} ({e.file}): `replace` is identical to `search` (no change)")
            continue
        loc = _locate(src, e.search)
        if loc is None:
            skipped.append(f"edit {i} ({e.file}): `search` text not found exactly once")
            continue
        a, b = loc
        block = src[a:b]
        replacement = e.replace if src.count(e.search) == 1 else _reindent(block, e.replace)
        candidate = src[:a] + replacement + src[b:]
        try:
            compile(candidate, e.file, "exec")
        except SyntaxError as err:
            skipped.append(f"edit {i} ({e.file}): would not compile (line {err.lineno}: {err.msg})")
            continue
        current[e.file] = candidate
        applied += 1
    if skipped:
        checks.append(
            Check(
                "all proposed edits used",
                False,
                f"{applied} of {len(edits)} applied; dropped: " + "; ".join(skipped),
                warning=applied > 0,  # blocking only if nothing usable is left
            )
        )
    else:
        checks.append(Check("all proposed edits used", True, f"{applied} of {len(edits)} applied"))

    changed = {p: s for p, s in current.items() if s != sources[p]}
    diff = "".join(
        line
        for p, s in changed.items()
        for line in difflib.unified_diff(
            sources[p].splitlines(keepends=True),
            s.splitlines(keepends=True),
            fromfile=f"a/{p}",
            tofile=f"b/{p}",
        )
    )
    n_changed = sum(
        1 for ln in diff.splitlines() if ln[:1] in "+-" and not ln.startswith(("+++", "---"))
    )
    checks.append(
        Check("makes a change", bool(changed), "" if changed else "the patch changes nothing")
    )
    checks.append(
        Check(
            "small, reviewable patch",
            n_changed <= max_changed_lines,
            f"{n_changed} changed lines (limit {max_changed_lines})",
        )
    )

    # 2. compile every changed file with Python's compiler (syntax + indentation errors)
    trees: dict[str, ast.AST] = {}
    compile_errors = []
    for p, s in changed.items():
        try:
            trees[p] = ast.parse(s, filename=p)
            compile(s, p, "exec")  # also catches errors ast.parse lets through
        except SyntaxError as e:
            compile_errors.append(f"{p}:{e.lineno}: {e.msg}")
    checks.append(
        Check("compiles", not compile_errors, "; ".join(compile_errors) or "python compile() ok")
    )

    # 3. no dangerous calls or imports introduced
    def what(msg: str) -> str:  # "path:12 calls eval()" -> "path calls eval()" (lines shift)
        path, _, rest = msg.partition(" ")
        return path.rsplit(":", 1)[0] + " " + rest

    unsafe = []
    for p, t in trees.items():
        before = {what(m) for m in _safety(p, ast.parse(sources[p]))}
        unsafe += [m for m in _safety(p, t) if what(m) not in before]  # only newly introduced
    checks.append(Check("no unsafe calls or imports", not unsafe, "; ".join(unsafe)))

    return SandboxResult(files=changed, diff=diff, checks=checks)
