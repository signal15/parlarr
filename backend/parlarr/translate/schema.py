"""The JSON schema every translation batch answer must follow (docs/design/02-contracts.md
section 4.3). ``lit`` uses the object form ``{gloss, token}`` because strict structured-output
modes do not support tuples; storage and the API use the array form ``[gloss, token]``."""

from typing import Any

SCHEMA_NAME = "parlarr_translation_batch"

_STRINGS: dict[str, Any] = {"type": "array", "items": {"type": "string"}}

TRANSLATION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["cues"],
    "properties": {
        "cues": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["i", "tokens", "translit", "vocalized", "lit", "natural", "notes"],
                "properties": {
                    "i": {"type": "integer"},
                    "tokens": _STRINGS,
                    "translit": {"anyOf": [_STRINGS, {"type": "null"}]},
                    "vocalized": {"anyOf": [_STRINGS, {"type": "null"}]},
                    "lit": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["gloss", "token"],
                            "properties": {
                                "gloss": {"type": "string"},
                                "token": {"type": "integer"},
                            },
                        },
                    },
                    "natural": {"type": "string"},
                    "notes": _STRINGS,
                },
            },
        }
    },
}
