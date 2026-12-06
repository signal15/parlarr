"""Settings persistence and cache: one JSON row per section in the ``settings`` table."""

import copy
import json
import logging
from collections.abc import Mapping
from typing import Any, cast

from pydantic import ValidationError

from parlarr.core import events, redact
from parlarr.core.errors import NotFound
from parlarr.core.models import CamelModel
from parlarr.db.models.core import SettingsRow
from parlarr.db.session import session_scope
from parlarr.settings import secrets
from parlarr.settings.registry import TABS, SectionInfo

log = logging.getLogger(__name__)
_service: SettingsService | None = None


def _add_secret_hints(node: Any) -> None:
    """Mark write-only (SecretStr) properties with ``"x-secret": true``."""
    if isinstance(node, dict):
        for prop in (node.get("properties") or {}).values():
            variants = [prop, *prop.get("anyOf", [])]
            if any(v.get("writeOnly") and v.get("format") == "password" for v in variants):
                prop["x-secret"] = True
        for value in node.values():
            _add_secret_hints(value)
    elif isinstance(node, list):
        for value in node:
            _add_secret_hints(value)


def section_schema(info: SectionInfo) -> dict[str, Any]:
    """JSON Schema of one section with the ``x-section``/``x-tab``/``x-order``/``x-title``
    UI hints."""
    schema = info.model.model_json_schema(by_alias=True)
    _add_secret_hints(schema)
    schema.update(
        {"x-section": info.name, "x-tab": info.tab, "x-order": info.order, "x-title": info.title}
    )
    return schema


def settings_schema(sections: Mapping[str, SectionInfo]) -> dict[str, Any]:
    return {
        "tabs": list(TABS),
        "sections": [
            {
                "name": s.name,
                "title": s.title,
                "tab": s.tab,
                "order": s.order,
                "schema": section_schema(s),
            }
            for s in sections.values()
        ],
    }


def _deref(prop: dict[str, Any], defs: dict[str, Any]) -> dict[str, Any]:
    """The definition a ``$ref`` points to (Pydantic writes ``#/$defs/<name>``), else ``prop``."""
    ref = prop.get("$ref")
    return cast(dict[str, Any], defs.get(ref.rsplit("/", 1)[-1], {})) if ref else prop


def _type_name(prop: dict[str, Any], defs: dict[str, Any]) -> str:
    prop = _deref(prop, defs)
    if "enum" in prop:
        return ", ".join(json.dumps(v) for v in prop["enum"])
    if "const" in prop:
        return json.dumps(prop["const"])
    if "anyOf" in prop:
        return " or ".join(_type_name(p, defs) for p in prop["anyOf"])
    if prop.get("type") == "array":
        return f"list of {_type_name(prop.get('items', {}), defs)}"
    return str(prop.get("type", "any"))


def _children(prop: dict[str, Any], defs: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Name separator and properties of the model a field holds: directly, optionally
    (``anyOf`` with null) or as list items (``[].``)."""
    prop = _deref(prop, defs)
    variants = [_deref(v, defs) for v in prop.get("anyOf", []) if v.get("type") != "null"]
    prop = variants[0] if variants else prop
    if prop.get("type") == "array":
        return "[].", _deref(prop.get("items", {}), defs).get("properties", {})
    return ".", prop.get("properties", {})


def _default_text(value: Any, limit: int = 80) -> str:
    """A default as compact JSON, cut to ``limit`` characters, pipes escaped for the table."""
    text = json.dumps(value, ensure_ascii=False)
    if len(text) > limit:
        text = text[: limit - 1] + "\u2026"
    return text.replace("|", "\\|")


def _rows(
    properties: dict[str, Any],
    defs: dict[str, Any],
    prefix: str = "",
    values: dict[str, Any] | None = None,
) -> list[str]:
    """Table rows for ``properties``. ``values`` is the matching part of a default instance, so
    ``default_factory`` defaults (absent from the JSON schema) are shown too."""
    rows = []
    for key, prop in properties.items():
        separator, children = _children(prop, defs)
        value = (values or {}).get(key)
        if prop.get("x-secret"):
            default = "(secret)"
        elif separator == "." and children and isinstance(value, dict):
            default = "fields below"  # a nested model: its fields carry the defaults
        elif values is not None and key in values:
            default = _default_text(value)
        elif "default" in prop:
            default = _default_text(prop["default"])
        else:
            default = "-"
        description = str(prop.get("description", "")).replace("|", "\\|")
        name = prefix + key
        cell = default if default == "fields below" else f"`{default}`"
        rows.append(f"| `{name}` | {_type_name(prop, defs)} | {cell} | {description} |")
        child_values = value if separator == "." and isinstance(value, dict) else None
        rows += _rows(children, defs, name + separator, child_values)
    return rows


def render_markdown(sections: Mapping[str, SectionInfo]) -> str:
    """The settings reference for the docs (``parlarr settings schema --format markdown``).

    Fields of nested models are listed under dotted names (``remote.baseUrl``); fields of list
    items under ``[].`` (``pathMappings[].remote``).
    """
    lines = ["# Settings reference", ""]
    for info in sections.values():
        schema = section_schema(info)
        lines += [f"## {info.title} (`{info.name}`, tab `{info.tab}`)", ""]
        lines += ["| Setting | Type | Default | Description |", "|---|---|---|---|"]
        values = info.model().model_dump(mode="json", by_alias=True)
        lines += _rows(schema.get("properties", {}), schema.get("$defs", {}), values=values)
        lines.append("")
    return "\n".join(lines)


class SettingsService:
    def __init__(self, sections: Mapping[str, SectionInfo], values: dict[str, CamelModel]) -> None:
        self.sections = dict(sections)
        self._values = values
        self._names = {info.model: name for name, info in self.sections.items()}
        self._schema = settings_schema(self.sections)

    def get_cached[T: CamelModel](self, model: type[T]) -> T:
        """Synchronous ``get`` for hot paths (auth checks, middleware)."""
        return cast(T, self._values[self._names[model]])

    async def get[T: CamelModel](self, model: type[T]) -> T:
        return self.get_cached(model)

    async def get_by_name(self, name: str) -> CamelModel:
        if name not in self._values:
            raise NotFound(f"unknown settings section {name!r}")
        return self._values[name]

    async def put(self, name: str, data: Mapping[str, Any]) -> CamelModel:
        """Merge secrets, validate, store, register secrets for redaction and publish
        ``settings.updated``."""
        new = secrets.merge(data, await self.get_by_name(name))
        for value in secrets.secret_values(new):  # before the write: SQL debug logs show values
            redact.register_secret(value)
        async with session_scope() as session:
            row = await session.get(SettingsRow, name)
            if row is None:
                session.add(SettingsRow(section=name, data=secrets.dump_with_secrets(new)))
            else:
                row.data = secrets.dump_with_secrets(new)
        self._values[name] = new
        events.bus.publish(events.EventType.SETTINGS_UPDATED, events.SettingsUpdated(section=name))
        return new

    def schema(self) -> dict[str, Any]:
        return copy.deepcopy(self._schema)


async def init(sections: Mapping[str, SectionInfo]) -> SettingsService:
    """Load every section (defaults where no row exists) and register stored secrets."""
    global _service
    values: dict[str, CamelModel] = {}
    async with session_scope() as session:
        for name, info in sections.items():
            row = await session.get(SettingsRow, name)
            try:
                values[name] = info.model.model_validate(row.data if row else {})
            except ValidationError as exc:
                # Keep the app usable; the stored row stays untouched until the next save.
                # Log field locations only: input values may contain secrets.
                bad = [".".join(map(str, e["loc"])) for e in exc.errors()]
                log.error("stored settings section %r is invalid (%s); using defaults", name, bad)
                values[name] = info.model()
    for value in values.values():
        for secret in secrets.secret_values(value):
            redact.register_secret(secret)
    _service = SettingsService(sections, values)
    return _service


def get_service() -> SettingsService:
    """The process-wide service (also a FastAPI dependency)."""
    if _service is None:
        raise RuntimeError("settings service not initialised")
    return _service
