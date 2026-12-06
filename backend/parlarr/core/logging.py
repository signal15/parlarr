"""Logging setup: JSON lines in ``/config/logs/parlarr.log`` and one-line console output.

Both handlers carry ``RedactingFilter`` (01-architecture.md sections 7 and 9). ``requestId``,
``jobId`` and ``stage`` come from context variables bound with ``log_context``.
"""

import json
import logging
import logging.handlers
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from parlarr.core.config import BootstrapConfig
from parlarr.core.redact import RedactingFilter

LOG_FILE = "parlarr.log"
MAX_BYTES = 10 * 1024 * 1024
BACKUP_COUNT = 5
_UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")
# The component the log viewer shows for uvicorn's loggers: uvicorn.error carries start-up,
# shutdown and WebSocket lines, not only errors.
_COMPONENTS = {"uvicorn": "server", "uvicorn.error": "server", "uvicorn.access": "server.access"}
# WebSocket lines on uvicorn.error: uvicorn's handshake ('%s - "WebSocket %s" ...') and the
# websockets library's open and close.
_WEBSOCKET_LINES = ("connection open", "connection closed")

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
job_id_var: ContextVar[int | None] = ContextVar("job_id", default=None)
stage_var: ContextVar[str | None] = ContextVar("stage", default=None)

_handlers: list[logging.Handler] = []


class _ContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        record.job_id = job_id_var.get()
        record.stage = stage_var.get()
        record.name = _COMPONENTS.get(record.name, record.name)
        return True


class _AccessToDebug(logging.Filter):
    """Uvicorn's access and WebSocket lines are debug records (otherwise about nine log lines in
    ten); dropped below debug level. On uvicorn's loggers, so it runs once per record."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.msg if isinstance(record.msg, str) else ""
        websocket = message in _WEBSOCKET_LINES or message.startswith('%s - "WebSocket ')
        if record.levelno != logging.INFO or not (record.name == "uvicorn.access" or websocket):
            return True
        record.levelno, record.levelname = logging.DEBUG, "DEBUG"
        return logging.getLogger().isEnabledFor(logging.DEBUG)


_ACCESS_TO_DEBUG = _AccessToDebug()


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
            "requestId": getattr(record, "request_id", None),
            "jobId": getattr(record, "job_id", None),
            "stage": getattr(record, "stage", None),
        }
        if record.exc_text:  # RedactingFilter formats and redacts the traceback
            entry["exc"] = record.exc_text
        return json.dumps(entry, ensure_ascii=False)


def setup_logging(config: BootstrapConfig, level: str) -> None:
    """Install the JSON file handler and the console handler, both with RedactingFilter."""
    root = logging.getLogger()
    for handler in _handlers:
        root.removeHandler(handler)
        handler.close()
    _handlers.clear()

    config.logs_dir.mkdir(parents=True, exist_ok=True)
    file_handler = logging.handlers.RotatingFileHandler(
        config.logs_dir / LOG_FILE, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8"
    )
    file_handler.setFormatter(JsonFormatter())
    console = logging.StreamHandler(sys.stdout)  # `docker logs`
    console.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    for handler in (file_handler, console):
        handler.addFilter(_ContextFilter())
        handler.addFilter(RedactingFilter())
        root.addHandler(handler)
        _handlers.append(handler)

    # Uvicorn installs its own unfiltered handlers; route its records (access lines may carry
    # ?apikey=) through ours instead.
    for name in _UVICORN_LOGGERS:
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
        logger.setLevel(logging.NOTSET)
        logger.addFilter(_ACCESS_TO_DEBUG)  # once: addFilter skips a filter already there
    # aiosqlite logs every statement with its parameters at debug level; too noisy to keep.
    logging.getLogger("aiosqlite").setLevel(logging.INFO)
    set_level(level)


def set_level(level: str) -> None:
    """Change the root level at run time (general.log_level)."""
    logging.getLogger().setLevel(level.upper())


@contextmanager
def log_context(
    *, request_id: str | None = None, job_id: int | None = None, stage: str | None = None
) -> Iterator[None]:
    """Bind contextvars that the JSON formatter adds to every record."""
    request_token = request_id_var.set(request_id) if request_id is not None else None
    job_token = job_id_var.set(job_id) if job_id is not None else None
    stage_token = stage_var.set(stage) if stage is not None else None
    try:
        yield
    finally:
        if stage_token is not None:
            stage_var.reset(stage_token)
        if job_token is not None:
            job_id_var.reset(job_token)
        if request_token is not None:
            request_id_var.reset(request_token)
