import io
import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
from uvicorn.protocols.utils import get_path_with_query_string

from parlarr.core import logging as plog
from parlarr.core.config import load_bootstrap
from parlarr.core.redact import register_secret

if TYPE_CHECKING:
    from uvicorn._types import HTTPScope


@pytest.fixture
def logs(tmp_path: Path) -> Iterator[Path]:
    level = logging.getLogger().level
    plog.setup_logging(load_bootstrap({"PARLARR_CONFIG_DIR": str(tmp_path)}), "info")
    yield tmp_path / "logs" / "parlarr.log"
    for handler in plog._handlers:
        logging.getLogger().removeHandler(handler)
        handler.close()
    plog._handlers.clear()
    logging.getLogger().setLevel(level)


def lines(path: Path) -> list[dict[str, object]]:
    for handler in plog._handlers:
        handler.flush()
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_json_lines_carry_context(logs: Path) -> None:
    log = logging.getLogger("parlarr.test")
    with plog.log_context(request_id="abc123def456"):
        log.info("hello %s", "world")
        with plog.log_context(job_id=7, stage="translate"):
            log.warning("inner")
    log.info("outside")
    first, inner, outside = lines(logs)[-3:]
    assert first["msg"] == "hello world"
    assert first["requestId"] == "abc123def456"
    assert first["level"] == "info"
    assert first["logger"] == "parlarr.test"
    assert str(first["ts"]).endswith("+00:00")
    assert (inner["requestId"], inner["jobId"], inner["stage"]) == ("abc123def456", 7, "translate")
    assert (outside["requestId"], outside["jobId"]) == (None, None)


def test_registered_secret_is_redacted_in_file_and_console(logs: Path) -> None:
    console = io.StringIO()
    for handler in plog._handlers:
        if type(handler) is logging.StreamHandler:
            handler.setStream(console)
    register_secret("s3cr3t-token-value")
    try:
        raise RuntimeError("failed with s3cr3t-token-value")
    except RuntimeError:
        logging.getLogger("parlarr.test").exception("call used s3cr3t-token-value")
    entry = lines(logs)[-1]
    assert "s3cr3t-token-value" not in logs.read_text()
    assert "***" in str(entry["msg"])
    assert "RuntimeError" in str(entry["exc"])
    assert "call used ***" in console.getvalue()
    assert "s3cr3t-token-value" not in console.getvalue()


def test_uvicorn_access_log_goes_through_redaction(logs: Path) -> None:
    plog.set_level("debug")  # access lines are debug records
    logging.getLogger("uvicorn.access").info('"GET /api/v1/ws?apikey=0123456789abcdef HTTP/1.1"')
    assert "0123456789abcdef" not in logs.read_text()
    assert lines(logs)[-1]["logger"] == "server.access"


def test_server_lines_are_the_server_component_and_access_lines_debug(logs: Path) -> None:
    """Issue #133: uvicorn's lines show as the ``server`` component; HTTP access lines and the
    WebSocket handshake, open and close lines are debug records, dropped at info level."""
    console = io.StringIO()
    for handler in plog._handlers:
        if type(handler) is logging.StreamHandler:
            handler.setStream(console)
    error, access = logging.getLogger("uvicorn.error"), logging.getLogger("uvicorn.access")

    def noise() -> None:
        access.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:5000", "GET", "/ping", "1.1", 200)
        error.info('%s - "WebSocket %s" [accepted]', "127.0.0.1:5001", "/api/v1/ws")
        logging.LoggerAdapter(error).info("connection open")  # how the websockets library logs
        error.info("connection closed")

    error.info("Started server process [%d]", 42)
    noise()
    error.warning("Invalid HTTP request received.")
    entries = [(e["logger"], e["level"], e["msg"]) for e in lines(logs)]
    assert entries[-2:] == [
        ("server", "info", "Started server process [42]"),
        ("server", "warning", "Invalid HTTP request received."),
    ]
    assert "server: Started server process [42]" in console.getvalue()
    assert "WebSocket" not in console.getvalue() + logs.read_text()
    plog.set_level("debug")
    noise()
    assert [(e["logger"], e["level"]) for e in lines(logs)[-4:]] == [
        ("server.access", "debug"),
        ("server", "debug"),
        ("server", "debug"),
        ("server", "debug"),
    ]


def test_access_log_lines_mask_quoted_secrets_and_log_searches(logs: Path) -> None:
    """Issue #96: uvicorn quotes the path (``:`` -> ``%3A``), so a registered ``id:token``
    is masked in its quoted form; the log search is masked whether it is registered or not."""
    console = io.StringIO()
    for handler in plog._handlers:
        if type(handler) is logging.StreamHandler:
            handler.setStream(console)
    register_secret("7310:QzInvented")
    plog.set_level("debug")  # access lines are debug records
    access = logging.getLogger("uvicorn.access")
    for path, query in (
        ("/api/v1/connections/7310:QzInvented", b""),
        ("/api/v1/system/logs", b"search=hunter2-unregistered&page=1"),
    ):
        # A partial scope: get_path_with_query_string reads only these two keys.
        scope = cast("HTTPScope", {"path": path, "query_string": query})
        full_path = get_path_with_query_string(scope)
        access.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:5000", "GET", full_path, "1.1", 404)
    text = logs.read_text() + console.getvalue()
    for secret in ("7310:QzInvented", "7310%3AQzInvented", "QzInvented", "hunter2-unregistered"):
        assert secret not in text
    assert [entry["msg"] for entry in lines(logs)[-2:]] == [
        '127.0.0.1:5000 - "GET /api/v1/connections/*** HTTP/1.1" 404',
        '127.0.0.1:5000 - "GET /api/v1/system/logs?search=***&page=1 HTTP/1.1" 404',
    ]


def test_set_level_and_rotation_settings(logs: Path) -> None:
    plog.set_level("debug")
    assert logging.getLogger().level == logging.DEBUG
    plog.set_level("error")
    logging.getLogger("parlarr.test").warning("dropped")
    assert all(entry["msg"] != "dropped" for entry in lines(logs))
    rotating = [h for h in plog._handlers if isinstance(h, logging.handlers.RotatingFileHandler)]
    assert (rotating[0].maxBytes, rotating[0].backupCount) == (10 * 1024 * 1024, 5)


def test_setup_twice_does_not_duplicate_handlers(logs: Path, tmp_path: Path) -> None:
    before = len(logging.getLogger().handlers)
    plog.setup_logging(load_bootstrap({"PARLARR_CONFIG_DIR": str(tmp_path)}), "info")
    assert len(logging.getLogger().handlers) == before
