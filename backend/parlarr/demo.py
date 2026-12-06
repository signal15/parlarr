"""``parlarr demo [--port 0] [--seed-only]`` (02-contracts.md section 16, D-T8).

A demo instance with an invented library, generated artwork and mock Sonarr, Radarr, Bazarr,
whisper, LLM, Jellyfin and notification servers (``04-testing.md`` section 12.1). The seed and
the mocks are test code, so the command works only from a source checkout: it puts the
repository root on ``sys.path`` and runs ``tests.demo``. Elsewhere (wheel, Docker image) it
exits with code 2.
"""

import argparse
import importlib
import sys
from pathlib import Path
from typing import Any

import parlarr

REPO_ROOT = Path(parlarr.__file__).resolve().parents[2]
NO_CHECKOUT = "parlarr demo needs a source checkout"


def _port(value: str) -> int:
    port = int(value) if value.isdigit() else -1
    if not 0 <= port <= 65535:
        raise argparse.ArgumentTypeError(f"invalid port {value!r} (expected 0-65535)")
    return port


def cmd_demo(args: argparse.Namespace) -> int:
    if not (REPO_ROOT / "tests" / "demo" / "__init__.py").is_file():
        print(NO_CHECKOUT, file=sys.stderr)
        return 2
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    app = importlib.import_module("tests.demo.app")
    code: int = app.run(port=args.port, seed_only=args.seed_only)
    return code


def add_parser(commands: Any) -> None:
    demo = commands.add_parser("demo", help="run a demo instance (source checkout only)")
    demo.add_argument(
        "--port", type=_port, default=0, help="app port (default 0: the saved or a free port)"
    )
    demo.add_argument("--seed-only", action="store_true", help="write the seed, then exit")
    demo.set_defaults(handler=cmd_demo)
