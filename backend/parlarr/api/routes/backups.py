"""System → Backup: list, create, download, delete and restore backups of ``/config``
(01-architecture.md section 11, SEC-60, SEC-61). Backups contain every secret."""

import asyncio
import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Response, UploadFile
from fastapi.responses import FileResponse

from parlarr import APP_NAME
from parlarr.api.models import ERROR_RESPONSES
from parlarr.core.config import load_bootstrap
from parlarr.core.models import CamelModel
from parlarr.jobs.maintenance import backup

router = APIRouter(prefix="/system/backups", tags=["system"], responses=ERROR_RESPONSES)

RESTORE_STAGED = f"The backup is staged; restart {APP_NAME} to apply it."


class BackupResource(CamelModel):
    name: str
    size: int
    created_at: datetime
    kind: Literal["scheduled", "manual"]


class RestoreResponse(CamelModel):
    restart_required: bool
    message: str


def _resource(path: Path) -> BackupResource:
    return BackupResource(
        name=path.name,
        size=path.stat().st_size,
        created_at=backup.created_at(path.name),
        kind="manual" if backup.is_manual(path.name) else "scheduled",
    )


@router.get("", response_model=list[BackupResource])
async def get_backups() -> list[BackupResource]:
    paths = await asyncio.to_thread(backup.list_backups, load_bootstrap())
    return [_resource(path) for path in paths]


@router.post("", response_model=BackupResource)
async def create_backup() -> BackupResource:
    """A manual backup, written before the response is sent."""
    return _resource(await backup.create_backup(manual=True))


@router.get(
    "/{name}",
    response_class=FileResponse,
    responses={200: {"content": {"application/zip": {}}, "description": "The backup archive"}},
)
async def download_backup(name: str) -> FileResponse:
    path = backup.backup_path(load_bootstrap(), name)
    return FileResponse(path, media_type="application/zip", filename=name)


@router.delete("/{name}", status_code=204, response_class=Response)
async def delete_backup(name: str) -> Response:
    backup.backup_path(load_bootstrap(), name).unlink(missing_ok=True)
    return Response(status_code=204)


@router.post("/{name}/restore", response_model=RestoreResponse)
async def restore_backup(name: str) -> RestoreResponse:
    """Validate a stored backup and stage it; it is applied at the next start."""
    path = backup.backup_path(load_bootstrap(), name)
    await asyncio.to_thread(backup.stage_restore, path)
    return RestoreResponse(restart_required=True, message=RESTORE_STAGED)


def _save_upload(upload: UploadFile, restore_dir: Path) -> Path:
    restore_dir.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=restore_dir, prefix=".upload-", suffix=".zip")
    with os.fdopen(fd, "wb") as out:
        shutil.copyfileobj(upload.file, out)
    return Path(name)


@router.post("/upload", response_model=RestoreResponse)
async def upload_backup(file: UploadFile) -> RestoreResponse:
    """Restore from an uploaded backup zip (at most 2 GB, enforced while it streams in)."""
    saved = await asyncio.to_thread(_save_upload, file, load_bootstrap().restore_dir)
    try:
        await asyncio.to_thread(backup.stage_restore, saved, move=True)
    finally:
        saved.unlink(missing_ok=True)
    return RestoreResponse(restart_required=True, message=RESTORE_STAGED)
