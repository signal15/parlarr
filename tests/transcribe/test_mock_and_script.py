"""The whisper mock's strict request validation, and scripts/verify_whisper_server.py driven
against the mock the way a user runs it against a real whisper-server (and, in local mode,
against a fake faster-whisper; docker.yml runs both modes for real)."""

import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx2
import pytest

from parlarr.transcribe import remote
from tests.helpers import TESTS_DIR
from tests.mocks.whisper import WhisperMock, create_app
from tests.transcribe.test_local import fake_whisper  # noqa: F401 (shared fixture)

SCRIPT = TESTS_DIR.parent / "scripts" / "verify_whisper_server.py"


async def post(
    mock: WhisperMock, path: str = "/v1/audio/transcriptions", **form: Any
) -> httpx2.Response:
    files = [(k, (None, v)) for k, v in form.items() if k != "file"]
    if "file" in form:
        files.append(("file", ("a.wav", form["file"], "audio/wav")))
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=mock), base_url="http://mock"
    ) as client:
        return await client.post(path, files=files, headers={"authorization": "Bearer k"})


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("form", "status"),
    [
        ({"response_format": "verbose_json", "file": b"x"}, 400),  # no model
        ({"model": "m", "response_format": "json", "file": b"x"}, 400),
        ({"model": "m", "response_format": "verbose_json"}, 400),  # neither file nor file_path
        ({"model": "m", "response_format": "verbose_json", "file": b"x", "file_path": "/a"}, 400),
        ({"model": "m", "response_format": "verbose_json", "file": b"x"}, 200),
    ],
)
async def test_mock_validates_requests(form: dict[str, Any], status: int) -> None:
    response = await post(create_app(), **form)
    assert response.status_code == status


def test_whispercpp_flavor_sends_sub_word_tokens() -> None:
    tokens = [w["word"] for s in create_app().verbose_json(60_000)["segments"] for w in s["words"]]
    assert any(t[0].isalnum() for t in tokens)  # continuation tokens, no leading space
    assert any(t in {",", ".", "!"} for t in tokens)  # punctuation tokens of their own


@pytest.mark.anyio
async def test_mock_auth_native_path_and_models() -> None:
    mock = create_app(api_key="secret-key", flavor="speaches", language="es")
    denied = await post(mock, model="m", response_format="verbose_json", file=b"x")
    assert denied.status_code == 401
    assert denied.json()["error"]["code"] == "invalid_api_key"
    mock.api_key = "k"
    answer = await post(
        mock, "/inference", model="m", response_format="verbose_json", file_path="/x.mkv"
    )
    assert answer.json()["language"] == "es"
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=mock), base_url="http://mock"
    ) as client:
        assert (await client.get("/health")).json() == {"status": "ok"}
        models = await client.get("/v1/models", headers={"authorization": "Bearer k"})
        assert models.json()["data"][0]["id"] == "whisper-1"
    with pytest.raises(ValueError, match="flavor"):
        create_app(flavor="nope")


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("verify_whisper_server", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def tone(tmp_path: Path, ffmpeg: None) -> Path:
    path = tmp_path / "tone.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=duration=6",
            str(path),
        ],
        check=True,
    )
    return path


@pytest.mark.integration
def test_verify_script_succeeds_against_a_whisper_server(
    whisper_url: str, tone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    parse = remote.parse_verbose_json
    status = load_script().main(["--url", whisper_url, "--file", str(tone), "--timeout", "60"])
    out = capsys.readouterr().out
    assert status == 0, out
    assert "check: ok=True" in out
    assert "word keys: ['end', 'probability', 'start', 't_dtw', 'word']" in out
    assert "language: fr" in out and "OK: timed segments with word timestamps" in out
    assert remote.parse_verbose_json is parse


@pytest.mark.integration
def test_verify_script_reports_missing_word_timestamps(
    whisper_mock: WhisperMock, whisper_url: str, tone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    whisper_mock.flavor = "openai"
    whisper_mock.responder = lambda call: {**whisper_mock.verbose_json(6000), "words": []}
    assert load_script().main(["--url", whisper_url, "--file", str(tone)]) == 1
    assert "FAILED: no segments, no word timestamps" in capsys.readouterr().err


@pytest.mark.integration
def test_verify_script_reports_request_failures(
    whisper_mock: WhisperMock, whisper_url: str, tone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    whisper_mock.api_key = "right-key"
    assert (
        load_script().main(["--url", whisper_url, "--file", str(tone), "--api-key", "wrong-key"])
        == 2
    )
    err = capsys.readouterr().err
    assert "FAILED (transcription_failed, retryable=False)" in err and "HTTP 401" in err
    assert "wrong-key" not in err


@pytest.mark.integration
def test_verify_script_fails_without_the_expected_word(
    whisper_url: str, tone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert load_script().main(["--url", whisper_url, "--file", str(tone), "--expect", "zzz"]) == 1
    assert "FAILED: the transcript does not contain 'zzz'" in capsys.readouterr().err


@pytest.mark.usefixtures("fake_whisper")
def test_verify_script_checks_the_local_backend(
    tmp_path: Path, tone: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    script = load_script()
    args = ["--local-model", str(tmp_path / "model"), "--file", str(tone)]
    # The fake model says "Bonjour Inès.": case and accents are folded, punctuation ignored.
    assert script.main([*args, "--expect", "INES"]) == 0
    out = capsys.readouterr().out
    assert "check: ok=True faster-whisper 9.9.9 is installed" in out
    assert "language: fr" in out and "OK: timed segments with word timestamps" in out
    assert "response keys" not in out
    assert script.main([*args, "--expect", "Margaux"]) == 1
    assert "does not contain 'Margaux'" in capsys.readouterr().err


def test_verify_script_needs_exactly_one_target(tmp_path: Path) -> None:
    for argv in ([], ["--url", "http://127.0.0.1:1", "--local-model", str(tmp_path)]):
        with pytest.raises(SystemExit) as exc:
            load_script().main(argv)
        assert exc.value.code == 2
