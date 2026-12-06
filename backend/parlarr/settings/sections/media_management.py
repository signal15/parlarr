"""Settings section ``media_management``: library roots, path mappings, output names, the
overwrite policy and work-directory clean-up (docs/design/01-architecture.md sections 5, 6.2
and 8)."""

import os
import string
from typing import Literal

from pydantic import Field, field_validator

from parlarr.core.models import CamelModel
from parlarr.core.paths import PathMapping

PATTERN_FIELDS = frozenset({"base", "lang", "lang3", "layout", "native"})


def check_pattern(pattern: str) -> str:
    """A file name pattern: starts with ``{base}``, ends with ``.ass``, has no path separator
    and uses only the known placeholders (no attribute access or format specs)."""
    if not pattern.startswith("{base}") or not pattern.endswith(".ass"):
        raise ValueError("the pattern must start with {base} and end with .ass")
    if "/" in pattern or "\\" in pattern or "\x00" in pattern:
        raise ValueError("the pattern must not contain a path separator")
    try:
        parts = list(string.Formatter().parse(pattern))
    except ValueError as exc:
        raise ValueError(f"invalid pattern: {exc}") from None
    for _, field, spec, conversion in parts:
        if field is not None and (field not in PATTERN_FIELDS or spec or conversion):
            raise ValueError(
                f"unknown placeholder {{{field}}}; use {', '.join(sorted(PATTERN_FIELDS))}"
            )
    return pattern


class MediaManagementSettings(CamelModel):
    library_roots: list[str] = Field(
        default_factory=list,
        description="Folders that hold your media. Paths from the API, webhooks and the "
        "library must lie inside one of them; with none, every such path is rejected.",
        json_schema_extra={"x-widget": "path-list"},
    )
    path_mappings: list[PathMapping] = Field(
        default_factory=list,
        description="Translate paths as Sonarr, Radarr or Bazarr see them into paths as "
        "Parlarr sees them (longest prefix wins).",
        json_schema_extra={"x-widget": "path-mappings"},
    )
    file_pattern: str = Field(
        "{base}.{lang}.learn.ass",
        description="Output file name. Placeholders: {base}, {lang}, {lang3}, {layout}, {native}.",
    )
    both_layouts_pattern: str = Field(
        "{base}.{lang}.learn.{layout}.ass",
        description="Output file names when both layouts are written; must contain {layout}.",
    )
    srt_fallback: bool = Field(
        False, description="Also write a plain three-line .srt for players that ignore styling."
    )
    overwrite: Literal["never", "own_files"] = Field(
        "never",
        description=(
            "Replace earlier outputs Parlarr wrote. Regenerate, re-render and Bazarr "
            "post-processing replace Parlarr's own unchanged files even with Never. Files "
            "Parlarr did not create, or that someone changed, are never replaced."
        ),
    )
    delete_outputs_with_media: bool = Field(
        True, description="Delete Parlarr's outputs when Sonarr or Radarr deletes the video."
    )
    work_dir_max_gb: float = Field(
        5.0,
        ge=0.5,
        le=500,
        description="Total size of kept work folders of failed jobs.",
        json_schema_extra={"x-unit": "GB", "x-advanced": True},
    )
    keep_failed_work_days: int = Field(
        7,
        ge=0,
        le=90,
        description="Days to keep the work folder of a failed or cancelled job.",
        json_schema_extra={"x-advanced": True},
    )

    @field_validator("library_roots")
    @classmethod
    def _absolute(cls, roots: list[str]) -> list[str]:
        cleaned = [root.strip() for root in roots if root.strip()]
        for root in cleaned:
            if "\x00" in root or not os.path.isabs(root):
                raise ValueError(f"library root {root!r} must be an absolute path")
        return cleaned

    @field_validator("file_pattern")
    @classmethod
    def _file_pattern(cls, pattern: str) -> str:
        return check_pattern(pattern)

    @field_validator("both_layouts_pattern")
    @classmethod
    def _both_pattern(cls, pattern: str) -> str:
        if "{layout}" not in pattern:
            raise ValueError("the pattern for both layouts must contain {layout}")
        return check_pattern(pattern)


NAME = "media_management"
TITLE = "Media management"
TAB = "media_management"
ORDER = 10
MODEL = MediaManagementSettings
