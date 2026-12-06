"""``parlarr demo`` (docs/design/04-testing.md section 12.1): seed, start the mocks, run the app.

The app runs in the main thread exactly like ``parlarr serve`` (so ``POST /system/restart``
re-executes ``python -m parlarr demo ...``, which finds ``demo.json`` and binds the same ports);
the mocks run in daemon threads of the same process. The app starts in first-run state: the
only thing written beforehand is what a Docker deployment gets from its environment, the media
root as a library root.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

import uvicorn

from parlarr import cli
from parlarr.core.config import load_bootstrap
from tests.demo import mocks
from tests.demo.seed import demo_dir, seed, write_state

DEFAULT_LATENCY_MS = 300


async def _add_library_root(media_root: str) -> None:
    from parlarr.settings import service
    from parlarr.settings.registry import load_sections

    settings = await service.init(load_sections())
    current = (await settings.get_by_name("media_management")).model_dump(by_alias=True)
    await settings.put("media_management", current | {"libraryRoots": [media_root]})


class DemoServer(cli.Server):
    """``parlarr serve``'s server that announces the URL once the app has started."""

    url = ""

    async def startup(self, sockets: Any = None) -> None:
        await super().startup(sockets)
        if self.started:
            print(f"PARLARR_DEMO_URL={self.url}", flush=True)


def run(*, port: int = 0, seed_only: bool = False) -> int:
    config_dir = os.environ.get("PARLARR_CONFIG_DIR") or tempfile.mkdtemp(prefix="parlarr-demo-")
    config = Path(config_dir).resolve()
    os.environ["PARLARR_CONFIG_DIR"] = str(config)  # inherited by os.execv restarts
    print(f"config dir: {config}", flush=True)
    state, library, fresh = seed(config, port=port)
    if fresh:
        cli._run(lambda: cli._with_db(lambda: _add_library_root(state["mediaRoot"])))
    if seed_only:
        print(f"seeded: {demo_dir(config) / 'demo.json'}", flush=True)
        return 0

    latency_ms = int(os.environ.get("PARLARR_DEMO_LATENCY_MS", DEFAULT_LATENCY_MS))
    ports = {name: int(mock["url"].rsplit(":", 1)[1]) for name, mock in state["mocks"].items()}
    with mocks.start(
        library,
        demo_dir(config) / "artwork",
        ports,
        latency_s=latency_ms / 1000,
        state_dir=demo_dir(config),
    ):
        bootstrap = load_bootstrap()
        state["appUrl"] = f"http://127.0.0.1:{state['port']}{bootstrap.url_base}"
        state["pid"] = os.getpid()
        write_state(config, state)
        os.environ["PARLARR_PORT"] = str(state["port"])
        server = DemoServer(
            uvicorn.Config(
                "parlarr.api.app:create_app",
                factory=True,
                host="127.0.0.1",
                port=state["port"],
                proxy_headers=False,
                access_log=False,
                timeout_graceful_shutdown=cli.GRACEFUL_SHUTDOWN_S,
            )
        )
        server.url = state["appUrl"]
        server.run()
    return 0 if server.started else 1
