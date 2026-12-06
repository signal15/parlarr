"""The ``parlarr`` command line (02-contracts.md section 16).

Add-only file: each later subcommand adds two lines (an import of its ``add_parser`` and the
call in ``build_parser``).
"""

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

import uvicorn

from parlarr import APP_NAME, __version__
from parlarr.core.config import load_bootstrap

GRACEFUL_SHUTDOWN_S = 1  # uvicorn connection wait; the lifespan has the rest of the 8 s budget


class Server(uvicorn.Server):
    """Uvicorn server that tells WebSocket clients about the shutdown before uvicorn closes
    their connections (01-architecture.md section 2.2, step 1)."""

    async def shutdown(self, sockets: Any = None) -> None:
        from parlarr.api import ws

        await ws.hub.shutdown()
        await super().shutdown(sockets)


def _port(value: str) -> int:
    port = int(value) if value.isdigit() else 0
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError(f"invalid port {value!r} (expected 1-65535)")
    return port


def _run[T](coroutine_fn: Callable[[], Coroutine[Any, Any, T]]) -> T:
    return asyncio.run(coroutine_fn())


async def _with_db[T](action: Callable[[], Coroutine[Any, Any, T]], *, migrate: bool = True) -> T:
    """Open the database of ``PARLARR_DATABASE_URL`` (upgraded to head unless told otherwise)."""
    from parlarr.db import migrate as migrations
    from parlarr.db.session import dispose_engine, init_engine

    config = load_bootstrap()
    engine = init_engine(config.database_url)
    try:
        if migrate:
            await migrations.upgrade_to_head(engine)
        return await action()
    finally:
        await dispose_engine()


def cmd_serve(args: argparse.Namespace) -> int:
    config = load_bootstrap()
    port = args.port or config.port
    os.environ["PARLARR_PORT"] = str(port)  # so create_app and System → Status see the flag
    # proxy_headers=False: the client address must be the real peer; trusted reverse proxies are
    # handled by the application's own X-Forwarded-For logic (brief D10).
    server_config = uvicorn.Config(
        "parlarr.api.app:create_app",
        factory=True,
        host=args.host,
        port=port,
        proxy_headers=False,
        timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_S,
    )
    Server(server_config).run()
    return 0


def cmd_db(args: argparse.Namespace) -> int:
    from parlarr.db import migrate
    from parlarr.db.session import get_engine

    async def action() -> str | None:
        engine = get_engine()
        if args.db_command == "upgrade":
            await migrate.upgrade(engine, args.revision)
        elif args.db_command == "downgrade":
            await migrate.downgrade(engine, args.revision)
        return await migrate.current(engine)

    current = _run(lambda: _with_db(action, migrate=False))
    print(f"current revision: {current or 'none'} (head: {migrate.head()})")
    return 0


def cmd_apikey(args: argparse.Namespace) -> int:
    from parlarr.api import auth

    async def action() -> str:
        if args.regenerate:
            return await auth.regenerate_api_key()
        return (await auth.load_state()).api_key

    print(_run(lambda: _with_db(action)))
    if args.regenerate:
        print("A running server keeps the old key until it restarts.", file=sys.stderr)
    return 0


def cmd_auth(args: argparse.Namespace) -> int:
    from parlarr.api import auth

    removed = _run(lambda: _with_db(auth.delete_users))
    print(
        f"Removed {removed} user(s). Restart {APP_NAME}; the setup wizard then asks for new "
        "credentials."
    )
    return 0


def cmd_settings(args: argparse.Namespace) -> int:
    from parlarr.settings.registry import load_sections
    from parlarr.settings.service import render_markdown, settings_schema

    sections = load_sections()
    if args.format == "markdown":
        sys.stdout.write(render_markdown(sections))
    else:
        print(json.dumps(settings_schema(sections), indent=2))
    return 0


def cmd_openapi(args: argparse.Namespace) -> int:
    from parlarr.api.app import openapi_document

    text = json.dumps(openapi_document(), indent=2) + "\n"
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="parlarr", description=f"{APP_NAME}: colour-coded language-learning subtitles."
    )
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    serve = commands.add_parser("serve", help="run the web server")
    serve.add_argument("--host", default="0.0.0.0", help="address to listen on (default: all)")  # noqa: S104
    serve.add_argument("--port", type=_port, help="port (default: $PARLARR_PORT or 9797)")
    serve.set_defaults(handler=cmd_serve)

    db = commands.add_parser("db", help="database migrations")
    db_commands = db.add_subparsers(dest="db_command", required=True, metavar="ACTION")
    upgrade = db_commands.add_parser("upgrade", help="upgrade to a revision (default: head)")
    upgrade.add_argument("revision", nargs="?", default="head")
    downgrade = db_commands.add_parser("downgrade", help="downgrade to a revision ('base' = empty)")
    downgrade.add_argument("revision")
    db_commands.add_parser("current", help="show the current revision")
    db.set_defaults(handler=cmd_db)

    apikey = commands.add_parser("apikey", help="print the API key")
    apikey.add_argument("--regenerate", action="store_true", help="replace the key first")
    apikey.set_defaults(handler=cmd_apikey)

    auth = commands.add_parser("auth", help="UI credentials")
    auth_commands = auth.add_subparsers(dest="auth_command", required=True, metavar="ACTION")
    auth_commands.add_parser("reset", help="delete the UI user (lock-out recovery)")
    auth.set_defaults(handler=cmd_auth)

    settings = commands.add_parser("settings", help="settings reference")
    settings_commands = settings.add_subparsers(
        dest="settings_command", required=True, metavar="ACTION"
    )
    schema = settings_commands.add_parser("schema", help="print the settings JSON Schema")
    schema.add_argument("--format", choices=["json", "markdown"], default="json")
    settings.set_defaults(handler=cmd_settings)

    openapi = commands.add_parser("openapi", help="print the OpenAPI document")
    openapi.add_argument("--output", help="write to this file instead of stdout")
    openapi.set_defaults(handler=cmd_openapi)

    # Later subcommands: one import + one add_parser(commands) call each, below this line.
    from parlarr.pipeline import cli as pipeline_cli

    pipeline_cli.add_parser(commands)  # probe, generate (PR-10)
    from parlarr import demo

    demo.add_parser(commands)  # demo (PR-26)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        handler: Callable[[argparse.Namespace], int] = args.handler
        return handler(args)
    except ValueError as exc:  # bad PARLARR_* variable or argument
        parser.error(str(exc))
