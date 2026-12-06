"""Every settings and connection field has its English catalogue keys (03-ui.md section 10, #134).

The forms fall back to the schema's English ``title``/``description`` when a key is missing, so
a missing key only shows up in another locale. This test walks the schemas the API serves the
way ``frontend/src/features/settings/schema.ts`` and ``SchemaForm.tsx`` do and lists every key
the forms would look up but ``frontend/src/i18n/en`` lacks, with the English text to add.
"""

import json
import re
from pathlib import Path
from typing import Any

import httpx2
import pytest

pytestmark = pytest.mark.anyio

CATALOGUES = Path(__file__).resolve().parents[2] / "frontend" / "src" / "i18n" / "en"

type Schema = dict[str, Any]


def _deref(schema: Schema, root: Schema) -> Schema:
    for _ in range(16):
        if "$ref" not in schema:
            break
        rest = {k: v for k, v in schema.items() if k != "$ref"}
        schema = {**root.get("$defs", {}).get(schema["$ref"].rsplit("/", 1)[-1], {}), **rest}
    return schema


def _resolve(schema: Schema, root: Schema) -> Schema:
    """As ``resolve()`` in schema.ts: ``$ref``, ``anyOf: [X, null]`` and ``anyOf`` of consts."""
    outer = _deref(schema, root)
    if "anyOf" not in outer:
        return outer
    keys = {k: v for k, v in outer.items() if k != "anyOf"}
    options = [o for o in (_deref(x, root) for x in outer["anyOf"]) if o.get("type") != "null"]
    if len(options) == 1:
        return {**options[0], **keys}
    if options and all("const" in o for o in options):
        return {**keys, "enum": [o["const"] for o in options]}
    return outer


def _slug(text: str) -> str:
    """As ``slug()`` in schema.ts: "Track-quality gate" -> "trackQualityGate"."""
    first, *rest = [w for w in re.split(r"[\W_]+", text) if w] or [""]
    return first.lower() + "".join(w[:1].upper() + w[1:].lower() for w in rest)


def _humanize(key: str) -> str:
    words = re.sub(r"[_-]+", " ", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", key)).lower()
    return words[:1].upper() + words[1:]


def form_keys(prefix: str, root: Schema) -> dict[str, str]:
    """i18n key -> English fallback for every label, help, option and group of a form."""
    keys: dict[str, str] = {}

    def walk(node: Schema, base: str) -> None:
        for name, raw in (node.get("properties") or {}).items():
            schema = _resolve(raw, root)
            path = f"{base}.{name}" if base else name
            title = schema.get("title") or ""
            keys[f"{prefix}.{path}.label"] = title if " " in title else _humanize(name)
            if schema.get("description"):
                keys[f"{prefix}.{path}.help"] = schema["description"]
            if group := schema.get("x-group"):
                keys[f"{prefix}.groups.{_slug(group)}"] = group
            for value in schema.get("enum") or []:
                keys[f"{prefix}.{path}.options.{value}"] = str(value)
            if schema.get("x-widget"):  # widgets render their own parts
                continue
            if schema.get("type") == "object" and schema.get("properties"):
                walk(schema, path)
            items = _resolve(schema["items"], root) if schema.get("items") else {}
            if schema.get("type") == "array" and items.get("properties"):
                walk(items, path)

    walk(root, "")
    return keys


def _missing(catalogue: str, wanted: dict[str, str]) -> dict[str, str]:
    """Keys the catalogue lacks, and help texts that no longer match the schema: the English
    help is the field's ``description``, so editing one without the other fails here."""
    data = json.loads((CATALOGUES / f"{catalogue}.json").read_text("utf-8"))

    def ok(key: str, text: str) -> bool:
        node: Any = data
        for part in key.split("."):
            if not isinstance(node, dict) or part not in node:
                return False
            node = node[part]
        if not isinstance(node, str) or node == "":
            return False
        return node == text if key.endswith(".help") else True

    return {key: text for key, text in wanted.items() if not ok(key, text)}


@pytest.mark.usefixtures("setup_done")
async def test_every_settings_field_has_catalogue_keys(api_client: httpx2.AsyncClient) -> None:
    response = await api_client.get("/api/v1/settings/schema")
    assert response.status_code == 200
    wanted: dict[str, str] = {}
    for section in response.json()["sections"]:
        wanted[f"{section['name']}.title"] = section["title"]
        wanted |= form_keys(section["name"], section["schema"])
    for tab in response.json()["tabs"]:
        wanted[f"tabs.{tab}"] = _humanize(tab)
    missing = _missing("settings", wanted)
    assert not missing, (
        f"add or update in frontend/src/i18n/en/settings.json:\n{json.dumps(missing, indent=1)}"
    )


@pytest.mark.usefixtures("setup_done")
async def test_every_connection_field_has_catalogue_keys(api_client: httpx2.AsyncClient) -> None:
    response = await api_client.get("/api/v1/connections/schema")
    assert response.status_code == 200
    wanted: dict[str, str] = {}
    for kind in response.json():
        wanted[f"kinds.{kind['kind']}.title"] = kind["title"]
        wanted |= form_keys(kind["kind"], kind["schema"])
    missing = _missing("connections", wanted)
    assert not missing, (
        f"add or update in frontend/src/i18n/en/connections.json:\n{json.dumps(missing, indent=1)}"
    )


@pytest.mark.usefixtures("setup_done")
async def test_every_scheduled_task_has_a_catalogue_name(api_client: httpx2.AsyncClient) -> None:
    """System → Tasks shows ``system:tasks.names.<name>``; the API's title is the English."""
    response = await api_client.get("/api/v1/system/tasks")
    assert response.status_code == 200
    wanted = {f"tasks.names.{task['name']}": task["title"] for task in response.json()}
    assert response.json() and not _missing("system", wanted), _missing("system", wanted)


def test_walk_follows_the_form_rules() -> None:
    """Nested objects, arrays of objects, nullable enums and groups; widgets are not entered."""
    root: Schema = {
        "$defs": {"Mode": {"enum": ["a", "b"], "type": "string"}},
        "properties": {
            "remote": {
                "type": "object",
                "properties": {"baseUrl": {"type": "string", "description": "Where."}},
                "x-group": "Remote server",
            },
            "mode": {"anyOf": [{"$ref": "#/$defs/Mode"}, {"type": "null"}], "title": "Mode"},
            "rows": {
                "type": "array",
                "items": {"type": "object", "properties": {"model": {"type": "string"}}},
            },
            "palette": {"type": "array", "x-widget": "palette", "items": {"type": "object"}},
        },
    }
    assert form_keys("s", root) == {
        "s.remote.label": "Remote",
        "s.groups.remoteServer": "Remote server",
        "s.remote.baseUrl.label": "Base url",
        "s.remote.baseUrl.help": "Where.",
        "s.mode.label": "Mode",
        "s.mode.options.a": "a",
        "s.mode.options.b": "b",
        "s.rows.label": "Rows",
        "s.rows.model.label": "Model",
        "s.palette.label": "Palette",
    }
