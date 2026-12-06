"""Start mock servers for manual use (docs/design/04-testing.md section 8.1).

    uv run python -m tests.mocks --all --state-file /tmp/x/mocks.json
    uv run python -m tests.mocks sonarr radarr whisper

Prints ``{"<name>": {"url": ..., "apiKey": ...}}`` (and writes it to ``--state-file``), then
serves until interrupted. These are the demo's mocks (``tests/demo/mocks.py``); the *arr mocks
serve the invented library with small placeholder files in a new temp dir.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
import tempfile
import threading
from pathlib import Path

from tests.demo import mocks, seed
from tests.mocks.arr_library import ArrLibrary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tests.mocks", description=__doc__.split("\n")[0]
    )
    parser.add_argument(
        "names", nargs="*", choices=seed.MOCKS, metavar="NAME", help="mocks to start"
    )
    parser.add_argument(
        "--all", action="store_true", help=f"start every mock ({', '.join(seed.MOCKS)})"
    )
    parser.add_argument("--state-file", type=Path, help="also write the URLs and keys here")
    args = parser.parse_args(argv)
    names = list(seed.MOCKS) if args.all else args.names
    if not names:
        parser.error("name at least one mock or pass --all")

    root = Path(tempfile.mkdtemp(prefix="parlarr-mocks-"))
    library = ArrLibrary.build(seed.demo_dir(root) / "media")
    seed.write_artwork(root, library)
    with mocks.start(library, seed.demo_dir(root) / "artwork", {}, names=names) as urls:
        text = json.dumps(
            {name: seed.mock_entry(name, url) for name, url in urls.items()}, indent=2
        )
        if args.state_file:
            args.state_file.parent.mkdir(parents=True, exist_ok=True)
            args.state_file.write_text(text + "\n", encoding="utf-8")
        print(text, flush=True)
        with contextlib.suppress(KeyboardInterrupt):
            threading.Event().wait()
    return 0


if __name__ == "__main__":
    sys.exit(main())
