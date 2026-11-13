"""Ingest the knowledge base from the command line.

python -m app.ingest.cli                 # everything under DATA_DIR (runbooks + postmortems)
python -m app.ingest.cli runbooks        # a subfolder
"""

import asyncio
import json
import sys
from pathlib import Path

from app.config import get_settings
from app.ingest.pipeline import ingest_paths
from app.logging import configure_logging

DEFAULT_SOURCES = ["runbooks", "postmortems"]


async def main(args: list[str]) -> int:
    s = get_settings()
    configure_logging(s.log_level)
    root = Path(s.data_dir)
    paths = [root / a for a in (args or DEFAULT_SOURCES)]
    report = await ingest_paths(paths, root)
    print(json.dumps({k: v for k, v in report.__dict__.items() if k != "errors"}, indent=2))
    for e in report.errors:
        print("ERROR", e, file=sys.stderr)
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
