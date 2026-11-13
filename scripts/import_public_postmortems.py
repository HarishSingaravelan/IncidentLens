"""Download and normalise public postmortem summaries into the knowledge base.

Source: https://github.com/danluu/post-mortems (a curated list of one-paragraph summaries).
The source repository has no license, so its content is NOT committed here: this script
fetches it at setup time into data/postmortems/public/ (gitignored).

    python scripts/import_public_postmortems.py [--limit N]

These documents add volume and realistic distractors: real outages at other companies that
share vocabulary (config errors, DNS, databases) with our own incidents.
"""

import argparse
import re
import sys
import urllib.request
from pathlib import Path

SOURCE = "https://raw.githubusercontent.com/danluu/post-mortems/master/README.md"
OUT = Path(__file__).resolve().parent.parent / "data" / "postmortems" / "public"
SKIP_SECTIONS = {"table of contents", "other lists of postmortems", "analysis", "contributors"}
ENTRY = re.compile(r"^\[(?P<org>[^\]]+)\]\((?P<url>[^)]+)\)\.?\s*(?P<body>.+)$")


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:50]


def strip_links(text: str) -> str:
    """[label](url) -> label"""
    return re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)


def first_sentence(text: str, max_len: int = 110) -> str:
    sentence = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    return sentence if len(sentence) <= max_len else sentence[: max_len - 1].rstrip() + "…"


def parse(readme: str) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    section = ""
    for line in readme.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
            continue
        if section.lower() in SKIP_SECTIONS or not section:
            continue
        m = ENTRY.match(line.strip())
        if m:
            body = strip_links(m["body"]).strip()
            if len(body) > 40:
                entries.append({"org": m["org"].strip(), "url": m["url"], "body": body, "category": section})
    return entries


def write(entries: list[dict[str, str]]) -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("PUB-*.md"):
        old.unlink()
    for i, e in enumerate(entries, start=1):
        doc_id = f"PUB-{i:03d}"
        title = f"{e['org']}: {first_sentence(e['body'])}".replace('"', "'")
        text = (
            "---\n"
            f"id: {doc_id}\n"
            f'title: "{title}"\n'
            "type: postmortem\n"
            "origin: public\n"
            f'organisation: "{e["org"]}"\n'
            f'category: "{e["category"]}"\n'
            f"source: {e['url']}\n"
            "---\n\n"
            f"# {doc_id}: {e['org']}\n\n"
            f"## Summary\n{e['body']}\n"
        )
        (OUT / f"{doc_id}-{slugify(e['org'])}.md").write_text(text, encoding="utf-8")
    return len(entries)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--limit", type=int, default=0, help="keep only the first N entries (0 = all)")
    a = p.parse_args()
    try:
        with urllib.request.urlopen(SOURCE, timeout=30) as r:
            readme = r.read().decode("utf-8")
    except OSError as e:
        sys.exit(f"could not download {SOURCE}: {e}")
    entries = parse(readme)
    if a.limit:
        entries = entries[: a.limit]
    n = write(entries)
    cats: dict[str, int] = {}
    for e in entries:
        cats[e["category"]] = cats.get(e["category"], 0) + 1
    print(f"wrote {n} public postmortems to {OUT}")
    for c, k in sorted(cats.items(), key=lambda kv: -kv[1]):
        print(f"  {k:4} {c}")


if __name__ == "__main__":
    main()
