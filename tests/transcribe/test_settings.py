from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from parlarr.core.paths import PathMapping
from parlarr.settings.sections import transcription as section
from parlarr.settings.sections.transcription import TranscriptionSettings
from parlarr.transcribe import LocalTranscriber, RemoteTranscriber, build_transcriber

pytestmark = pytest.mark.anyio


def test_section_constants() -> None:
    assert (section.NAME, section.TITLE, section.TAB, section.ORDER) == (
        "transcription",
        "Transcription",
        "transcription",
        10,
    )
    assert section.MODEL is TranscriptionSettings


async def test_lesson9_remote_backend_is_default(tmp_path: Path) -> None:
    settings = TranscriptionSettings()
    assert settings.backend == "remote"
    # Remote without a base URL counts as not configured.
    assert build_transcriber(settings, models_dir=tmp_path) is None
    settings.remote.base_url = "http://mac.lan:8080"
    transcriber = build_transcriber(settings, models_dir=tmp_path)
    assert isinstance(transcriber, RemoteTranscriber)
    assert transcriber.name == "remote_whisper"
    await transcriber.aclose()


def test_defaults_match_the_architecture() -> None:
    s = TranscriptionSettings()
    r, loc = s.remote, s.local
    assert (r.base_url, r.endpoint_path, r.api_key, r.model) == (
        "",
        "/v1/audio/transcriptions",
        None,
        "whisper-1",
    )
    assert (r.language_hint, r.prompt, r.temperature, r.timeout_s) == (True, "", 0.0, 3600)
    assert (r.upload_format, r.max_upload_mb, r.chunk_overlap_s, r.extra_fields) == (
        "flac",
        25,
        5,
        {},
    )
    assert (r.shared_path, r.shared_path_field, r.shared_path_mappings) == (False, "file_path", [])
    assert r.allow_link_local is False
    assert (loc.model, loc.device, loc.compute_type, loc.cpu_threads, loc.beam_size) == (
        "small",
        "cpu",
        "int8",
        0,
        5,
    )
    assert s.vad is True


def test_loads_camel_case_and_ignores_unknown_fields() -> None:
    data: dict[str, Any] = {
        "backend": "remote",
        "removedField": 1,
        "remote": {
            "baseUrl": "http://mac.lan:8080",
            "apiKey": "sk-abcd",
            "sharedPath": True,
            "sharedPathMappings": [{"remote": "/data", "local": "/media"}],
            "extraFields": {"vad": "true"},
        },
    }
    s = TranscriptionSettings.model_validate(data)
    assert s.remote.shared_path_mappings == [PathMapping(remote="/data", local="/media")]
    assert s.remote.api_key is not None and s.remote.api_key.get_secret_value() == "sk-abcd"
    dumped = s.model_dump(mode="json")
    assert dumped["remote"]["sharedPathMappings"] == [{"remote": "/data", "local": "/media"}]
    assert "sk-abcd" not in repr(s)


@pytest.mark.parametrize(
    "remote",
    [
        {"timeoutS": 29},
        {"timeoutS": 14401},
        {"maxUploadMb": 0},
        {"chunkOverlapS": 31},
        {"uploadFormat": "mp3"},
    ],
)
def test_ranges_are_validated(remote: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TranscriptionSettings.model_validate({"remote": remote})


@pytest.mark.parametrize(
    "local", [{"beamSize": 0}, {"beamSize": 11}, {"cpuThreads": -1}, {"device": "tpu"}]
)
def test_local_ranges_are_validated(local: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TranscriptionSettings.model_validate({"local": local})


def test_schema_carries_ui_metadata() -> None:
    schema = TranscriptionSettings.model_json_schema(by_alias=True)
    remote = schema["$defs"]["RemoteTranscriptionConfig"]["properties"]
    api_key = remote["apiKey"]
    assert api_key["x-secret"] is True
    assert any(option.get("writeOnly") for option in api_key["anyOf"])
    assert remote["sharedPathMappings"]["x-widget"] == "path-mappings"
    assert remote["sharedPathMappings"]["x-show-if"] == {
        "field": "remote.sharedPath",
        "equals": True,
    }
    assert remote["extraFields"]["x-widget"] == "key-value"
    assert remote["timeoutS"]["x-unit"] == "s"
    assert remote["maxUploadMb"]["x-unit"] == "MB"
    assert remote["prompt"]["x-advanced"] is True
    top = schema["properties"]
    assert top["remote"]["x-show-if"] == {"field": "backend", "equals": "remote"}
    assert top["local"]["x-show-if"] == {"field": "backend", "equals": "local"}
    assert all("description" in field for field in remote.values())


async def test_build_transcriber_for_each_backend(tmp_path: Path) -> None:
    assert build_transcriber(TranscriptionSettings(backend="none"), models_dir=tmp_path) is None
    blank = TranscriptionSettings.model_validate({"remote": {"baseUrl": "   "}})
    assert build_transcriber(blank, models_dir=tmp_path) is None
    local = TranscriptionSettings(backend="local", vad=False)
    transcriber = build_transcriber(local, models_dir=tmp_path / "models")
    assert isinstance(transcriber, LocalTranscriber)
    assert (transcriber.name, transcriber.max_chunk_bytes, transcriber.vad) == (
        "local_whisper",
        None,
        False,
    )
    assert transcriber.models_dir == tmp_path / "models"
    assert await transcriber.leaves_local_network() is False
