"""System → Logs: the JSON log files of ``/config/logs`` (01-architecture.md section 9, SEC-62).

Only ``parlarr.log`` and its rotations ``parlarr.log.1`` … ``.5`` are served. Lines are redacted
when they are written; the viewer and downloads run ``redact`` again, so a secret registered
after a line was logged is hidden as well.
"""

import asyncio
import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import PlainTextResponse

from parlarr.api.models import ERROR_RESPONSES, Page
from parlarr.core.errors import NotFound
from parlarr.core.logging import BACKUP_COUNT, LOG_FILE
from parlarr.core.models import CamelModel
from parlarr.core.redact import redact

router = APIRouter(prefix="/system/logs", tags=["system"], responses=ERROR_RESPONSES)

FILE_RE = re.compile(rf"{re.escape(LOG_FILE)}(\.[1-{BACKUP_COUNT}])?")
LEVELS = {"debug": 10, "info": 20, "warning": 30, "error": 40, "critical": 50}

type Level = Literal["debug", "info", "warning", "error", "critical"]


class LogEntry(CamelModel):
    ts: datetime
    level: str
    logger: str
    message: str
    request_id: str | None
    job_id: int | None
    stage: str | None
    exception: str | None


class LogFile(CamelModel):
    name: str
    size: int
    modified_at: datetime


def _log_files(logs_dir: Path) -> list[Path]:
    """parlarr.log, parlarr.log.1, … (newest first) that exist."""
    names = [LOG_FILE, *(f"{LOG_FILE}.{n}" for n in range(1, BACKUP_COUNT + 1))]
    return [logs_dir / name for name in names if (logs_dir / name).is_file()]


def _lines_newest_first(path: Path) -> Iterator[str]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:  # rotated away while reading
        return
    yield from reversed(lines)


def _parse(line: str) -> dict[str, Any] | None:
    try:
        raw = json.loads(line)
    except ValueError:
        return None  # not one of our JSON lines
    return raw if isinstance(raw, dict) else None


def _entry(raw: dict[str, Any]) -> LogEntry | None:
    """The API form of a parsed line. ``redact`` runs again, so a secret registered after the
    line was written is hidden here as it is in downloads."""
    try:
        exception = raw.get("exc")
        return LogEntry(
            ts=raw["ts"],
            level=raw["level"],
            logger=redact(raw["logger"]),
            message=redact(raw["msg"]),
            request_id=raw.get("requestId"),
            job_id=raw.get("jobId"),
            stage=raw.get("stage"),
            exception=redact(exception) if exception else None,
        )
    except ValueError, KeyError, TypeError:
        return None


def _matches(raw: dict[str, Any], minimum: int, job_id: int | None, needle: str | None) -> bool:
    if LEVELS.get(str(raw.get("level")), 0) < minimum:
        return False
    if job_id is not None and raw.get("jobId") != job_id:
        return False
    return needle is None or any(
        needle in str(raw.get(key) or "").casefold() for key in ("msg", "logger", "exc")
    )


def read_entries(
    logs_dir: Path,
    *,
    level: str | None,
    search: str | None,
    job_id: int | None,
    page: int,
    page_size: int,
) -> Page[LogEntry]:
    """Matching entries, newest first, with the total count.

    Substring pre-filters skip the JSON parse of lines that cannot match, only the lines on the
    page become ``LogEntry`` objects, and without filters lines are counted without parsing.
    ponytail: still scans every file per request (at most 6 x 10 MB); add an index if the viewer
    gets slow.
    """
    minimum = LEVELS[level] if level else 0
    needle = search.casefold() if search else None
    # Raw lines escape quotes and backslashes, so such a needle skips the pre-filter.
    raw_needle = needle if needle and not ('"' in needle or "\\" in needle) else None
    job_marker = f'"jobId": {job_id}' if job_id is not None else None
    level_markers = [f'"level": "{name}"' for name, value in LEVELS.items() if value >= minimum]
    filtered = minimum > 0 or job_id is not None or needle is not None
    start, end = (page - 1) * page_size, page * page_size
    total, records = 0, []
    for path in _log_files(logs_dir):
        for line in _lines_newest_first(path):
            if not filtered:
                if not line.startswith("{"):
                    continue
                raw = _parse(line) if start <= total < end else None
            else:
                if job_marker is not None and job_marker not in line:
                    continue
                if minimum and not any(marker in line for marker in level_markers):
                    continue
                if raw_needle is not None and raw_needle not in line.casefold():
                    continue
                raw = _parse(line)
                if raw is None or not _matches(raw, minimum, job_id, needle):
                    continue
            if start <= total < end and raw is not None and (entry := _entry(raw)) is not None:
                records.append(entry)
            total += 1
    return Page(page=page, page_size=page_size, total_records=total, records=records)


def _logs_dir(request: Request) -> Path:
    logs_dir: Path = request.app.state.config.logs_dir
    return logs_dir


@router.get("", response_model=Page[LogEntry])
async def get_logs(
    request: Request,
    level: Level | None = None,
    search: Annotated[str | None, Query(max_length=200)] = None,
    job_id: Annotated[int | None, Query(alias="jobId")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=500)] = 50,
) -> Page[LogEntry]:
    """Log entries, newest first; ``level`` is the minimum level."""
    return await asyncio.to_thread(
        read_entries,
        _logs_dir(request),
        level=level,
        search=search or None,
        job_id=job_id,
        page=page,
        page_size=page_size,
    )


@router.get("/files", response_model=list[LogFile])
async def get_log_files(request: Request) -> list[LogFile]:
    files = []
    for path in await asyncio.to_thread(_log_files, _logs_dir(request)):
        info = path.stat()
        modified = datetime.fromtimestamp(info.st_mtime, UTC)
        files.append(LogFile(name=path.name, size=info.st_size, modified_at=modified))
    return files


def _redacted_file(path: Path) -> str:
    return redact(path.read_text(encoding="utf-8", errors="replace"))


@router.get(
    "/files/{name}",
    response_class=PlainTextResponse,
    responses={200: {"content": {"text/plain": {}}, "description": "The log file"}},
)
async def download_log_file(request: Request, name: str) -> PlainTextResponse:
    """One log file as a ``text/plain`` attachment, secrets redacted."""
    path = _logs_dir(request) / name
    if not FILE_RE.fullmatch(name) or not path.is_file():
        raise NotFound(f"log file {name!r} does not exist")
    text = await asyncio.to_thread(_redacted_file, path)
    disposition = f'attachment; filename="{name}"'
    return PlainTextResponse(text, headers={"Content-Disposition": disposition})
