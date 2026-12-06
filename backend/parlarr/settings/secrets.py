"""Write-only secret fields (brief D9, 01-architecture.md section 7).

A secret is any field typed ``SecretStr`` or ``SecretStr | None``, at any nesting level.
"""

import re
from collections.abc import Mapping
from typing import Annotated, Any, TypeAliasType, get_args, get_origin
from urllib.parse import urlsplit

from pydantic import BaseModel, SecretStr
from pydantic.fields import FieldInfo
from pydantic_core import to_jsonable_python

from parlarr.core.errors import ValidationFailed

_MISSING = object()
_DESTINATION = re.compile(r"(?:^|_)(?:url|host|port|security)$")
_PORTS = {"http": 80, "https": 443}


def _is_secret(field: FieldInfo) -> bool:
    annotation = field.annotation
    # Pydantic keeps a ``type X = Annotated[SecretStr | None, ...]`` alias as the annotation.
    while isinstance(annotation, TypeAliasType):
        annotation = annotation.__value__
    if get_origin(annotation) is Annotated:
        annotation = get_args(annotation)[0]
    return annotation is SecretStr or SecretStr in get_args(annotation)


def _key(name: str, field: FieldInfo) -> str:
    return field.serialization_alias or field.alias or name


def mask(model: BaseModel) -> dict[str, Any]:
    """By-alias JSON dump; every secret becomes ``None`` plus a sibling ``<field>Set`` bool."""
    out: dict[str, Any] = model.model_dump(mode="json", by_alias=True)
    _mask_into(model, out)
    return out


def _mask_into(model: BaseModel, out: dict[str, Any]) -> None:
    for name, field in type(model).model_fields.items():
        key, value = _key(name, field), getattr(model, name)
        if _is_secret(field):
            out[key] = None
            out[f"{key}Set"] = bool(value is not None and value.get_secret_value())
        elif isinstance(value, BaseModel):
            _mask_into(value, out[key])
        elif isinstance(value, list | tuple):
            for item, item_out in zip(value, out[key], strict=True):
                if isinstance(item, BaseModel):
                    _mask_into(item, item_out)


def unknown_keys(incoming: Mapping[str, Any], model: type[BaseModel]) -> list[str]:
    """Top-level keys of a PUT body that are no field of the section: not a camelCase key, a
    snake_case name or the ``<secret>Set`` flag that ``mask`` adds (so a GET body round-trips)."""
    known: set[str] = set()
    for name, field in model.model_fields.items():
        key = _key(name, field)
        known |= {name, key, f"{key}Set"} if _is_secret(field) else {name, key}
    return [key for key in incoming if key not in known]


def merge[M: BaseModel](incoming: Mapping[str, Any], stored: M) -> M:
    """Turn a PUT or Test body into a validated section (01-architecture.md section 7).

    Non-secret fields come from the body; an omitted one takes its default (PUT replaces the
    whole section). Secrets: omitted or ``None`` keeps the stored value, ``""`` clears it, any
    other string replaces it. A kept secret is bound to its destination, the sibling fields
    named ``url``, ``host``, ``port`` or ``security`` (or ending in ``_url``, ``_host``,
    ``_port``, ``_security``): when the body changes the URL's scheme, host or port, or the
    host, port or transport security (e-mail's ``starttls``/``ssl``/``none``), the secret must
    be entered again (``ValidationFailed``), so a key holder cannot send the stored key to
    their own server, or as plain text, by pressing Test.
    """
    kept: list[tuple[tuple[str | int, ...], tuple[str | int, ...]]] = []
    new = type(stored).model_validate(_merge(incoming, stored, (), (), kept))
    moved = [
        loc for path, loc in kept if _destination(_at(new, path)) != _destination(_at(stored, path))
    ]
    if moved:
        details = [
            {
                "loc": ["body", *loc],
                "msg": "Re-enter the secret for the new address",
                "type": "secret_required",
            }
            for loc in moved
        ]
        raise ValidationFailed("Re-enter the secret for the new address", details=details)
    return new


def _merge(
    incoming: Mapping[str, Any],
    stored: BaseModel,
    path: tuple[str | int, ...],
    loc: tuple[str | int, ...],
    kept: list[tuple[tuple[str | int, ...], tuple[str | int, ...]]],
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, field in type(stored).model_fields.items():
        key, current = _key(name, field), getattr(stored, name)
        new = incoming.get(key, incoming.get(name, _MISSING))
        if _is_secret(field):
            if new is _MISSING or new is None:
                out[key] = current
                if current is not None and current.get_secret_value():
                    kept.append((path, (*loc, key)))
            else:
                out[key] = new or None
        elif isinstance(current, BaseModel) and (new is _MISSING or isinstance(new, Mapping)):
            # Recurse even when omitted, so nested secrets are kept.
            body = new if isinstance(new, Mapping) else {}
            out[key] = _merge(body, current, (*path, name), (*loc, key), kept)
        elif isinstance(current, list | tuple) and isinstance(new, list):
            out[key] = [
                _merge(item, current[i], (*path, name, i), (*loc, key, i), kept)
                if i < len(current)
                and isinstance(current[i], BaseModel)
                and isinstance(item, Mapping)
                else item
                for i, item in enumerate(new)
            ]
        elif new is not _MISSING:
            out[key] = new
    return out


def _at(model: Any, path: tuple[str | int, ...]) -> Any:
    for step in path:
        model = model[step] if isinstance(step, int) else getattr(model, step)
    return model


def _destination(model: BaseModel) -> list[Any]:
    found: list[Any] = []
    for name, field in type(model).model_fields.items():
        if _is_secret(field) or not _DESTINATION.search(name):
            continue
        value = getattr(model, name)
        if name.endswith("url") and value is not None:
            try:
                parts = urlsplit(str(value))
                value = (
                    parts.scheme.lower(),
                    parts.hostname,
                    parts.port or _PORTS.get(parts.scheme.lower()),
                )
            except ValueError:  # malformed port: compare the text
                value = str(value)
        elif isinstance(value, str):
            value = value.lower()
        found.append(value)
    return found


def _convert(value: Any, on_secret: Any) -> Any:
    if isinstance(value, SecretStr):
        return on_secret(value)
    if isinstance(value, dict):
        return {k: _convert(v, on_secret) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_convert(v, on_secret) for v in value]
    return value


def secret_values(model: BaseModel) -> list[str]:
    """Every non-empty secret value in the model (for ``core.redact.register_secret``)."""
    found: list[str] = []
    _convert(model.model_dump(by_alias=False), lambda s: found.append(s.get_secret_value()))
    return [value for value in found if value]


def dump_with_secrets(model: BaseModel) -> dict[str, Any]:
    """snake_case JSON dump that keeps secret values (database storage only)."""
    data: dict[str, Any] = to_jsonable_python(
        _convert(model.model_dump(by_alias=False), lambda s: s.get_secret_value())
    )
    return data


def strip_secrets(model: BaseModel) -> dict[str, Any]:
    """snake_case JSON dump with every secret set to ``None`` (job snapshots)."""
    data: dict[str, Any] = to_jsonable_python(
        _convert(model.model_dump(by_alias=False), lambda s: None)
    )
    return data
