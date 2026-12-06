"""Bootstrap configuration from ``PARLARR_*`` environment variables (brief D9).

Everything else is a setting stored in the database; these five values are needed before the
database can be opened, so they come from the environment only. The anonymous usage ping (brief
D22) adds three more variables, read by the functions at the end of this module.
"""

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PORT = 9797
USAGE_URL = "https://usage.parlarr.app/v1/ping"
LOG_LEVELS = ("debug", "info", "warning", "error")
_URL_BASE = re.compile(r"(/[A-Za-z0-9._~-]+)*")
_DB_SCHEMES = {
    "sqlite+aiosqlite": "sqlite+aiosqlite",
    "postgresql+asyncpg": "postgresql+asyncpg",
    "postgresql": "postgresql+asyncpg",
    "postgres": "postgresql+asyncpg",
}


@dataclass(frozen=True)
class BootstrapConfig:
    port: int
    url_base: str  # "" or "/name": leading slash, no trailing slash
    database_url: str
    log_level: str
    config_dir: Path

    @property
    def logs_dir(self) -> Path:
        return self.config_dir / "logs"

    @property
    def work_dir(self) -> Path:
        return self.config_dir / "work"

    @property
    def backups_dir(self) -> Path:
        return self.config_dir / "backups"

    @property
    def models_dir(self) -> Path:
        return self.config_dir / "models"

    @property
    def cache_dir(self) -> Path:
        return self.config_dir / "cache"

    @property
    def restore_dir(self) -> Path:
        return self.config_dir / "restore"

    def create_dirs(self) -> None:
        """Create the ``/config`` subdirectories of 01-architecture.md section 11."""
        for path in (
            self.logs_dir,
            self.work_dir,
            self.backups_dir,
            self.models_dir,
            self.cache_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


def load_bootstrap(env: Mapping[str, str] = os.environ) -> BootstrapConfig:
    """Read and validate PARLARR_* variables; raise ValueError with the variable name on bad
    input."""
    config_dir = Path(env.get("PARLARR_CONFIG_DIR") or "/config").expanduser().absolute()

    raw_port = env.get("PARLARR_PORT") or str(DEFAULT_PORT)
    port = int(raw_port) if raw_port.isdigit() else 0
    if not 1 <= port <= 65535:
        raise ValueError(f"PARLARR_PORT: invalid port {raw_port!r} (expected 1-65535)")

    url_base = "/" + (env.get("PARLARR_URL_BASE") or "").strip().strip("/")
    url_base = url_base.rstrip("/")
    if not _URL_BASE.fullmatch(url_base):
        raise ValueError(
            "PARLARR_URL_BASE: use path segments of letters, digits and . _ ~ - (e.g. /parlarr)"
        )

    database_url = env.get("PARLARR_DATABASE_URL") or f"sqlite+aiosqlite:///{config_dir}/parlarr.db"
    scheme, sep, rest = database_url.partition("://")
    if not sep or scheme not in _DB_SCHEMES:
        raise ValueError(
            "PARLARR_DATABASE_URL: expected sqlite+aiosqlite:///path or postgresql://... "
            f"(got scheme {scheme!r})"
        )
    database_url = f"{_DB_SCHEMES[scheme]}://{rest}"

    log_level = (env.get("PARLARR_LOG_LEVEL") or "info").lower()
    if log_level not in LOG_LEVELS:
        raise ValueError(f"PARLARR_LOG_LEVEL: expected one of {', '.join(LOG_LEVELS)}")

    return BootstrapConfig(port, url_base, database_url, log_level, config_dir)


def anonymous_usage_forced_off(env: Mapping[str, str] = os.environ) -> bool:
    """``PARLARR_ANONYMOUS_USAGE=false`` (or 0, no, off) turns the usage ping off whatever the
    ``general.anonymous_usage`` setting says; the UI then shows that setting off and read-only."""
    return (env.get("PARLARR_ANONYMOUS_USAGE") or "").strip().lower() in ("false", "0", "no", "off")


def usage_url(env: Mapping[str, str] = os.environ) -> str:
    """Where the usage ping goes: ``PARLARR_USAGE_URL`` (tests and e2e runs point it at a local
    address), else the collector."""
    return env.get("PARLARR_USAGE_URL") or USAGE_URL


def in_official_image(env: Mapping[str, str] = os.environ) -> bool:
    """True in the official container image, whose Dockerfile sets ``PARLARR_CONTAINER=1``."""
    return env.get("PARLARR_CONTAINER") == "1"
