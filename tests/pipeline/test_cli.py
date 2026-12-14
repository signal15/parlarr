"""``parlarr generate`` and ``parlarr probe`` through ``parlarr.cli.main`` (02-contracts.md
section 16, UX-50 to UX-52, PR-10 acceptance 1 and 7, lesson 10)."""

import asyncio
import io
import json
import re
from pathlib import Path
from typing import Any

import pytest

from parlarr import cli
from parlarr.core.config import load_bootstrap
from parlarr.db import migrate
from parlarr.db.session import dispose_engine, init_engine
from parlarr.jobs import context, queue
from parlarr.settings import service as settings_service
from parlarr.settings.registry import load_sections
from parlarr.settings.sections.translation import TranslationSettings
from tests.mocks.llm_responder import LlmMockServer
from tests.mocks.whisper import WhisperMock
from tests.plugins.pipeline import configure
from tests.plugins.synth import SynthFactory

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("ffmpeg")]


@pytest.fixture
def settings(
    config_dir: Path,
    tmp_path: Path,
    translation_settings: TranslationSettings,
    anthropic_mock: LlmMockServer,
) -> Any:
    """``settings(**sections)`` stores generation settings in the CLI's database."""

    def put(**sections: dict[str, Any]) -> None:
        async def run() -> None:
            engine = init_engine(load_bootstrap().database_url)
            try:
                await migrate.upgrade_to_head(engine)
                await settings_service.init(load_sections())
                await configure([str(tmp_path)], translation_settings, None, **sections)
            finally:
                await dispose_engine(engine)

        asyncio.run(run())

    put()
    return put


def dialogues(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8-sig")
    return [line.split(",", 9)[9] for line in text.splitlines() if line.startswith("Dialogue:")]


def test_cli_generate_writes_learning_file(
    settings: Any,
    synth_media_factory: SynthFactory,
    anthropic_mock: LlmMockServer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Acceptance 1: lines A (coloured words), C (gloss, same colours) and D per cue."""
    monkeypatch.setattr(context, "EVENT_INTERVAL_S", 0.0)  # every progress line
    media = synth_media_factory()
    assert cli.main(["generate", str(media.video), "--language", "fr"]) == 0
    output = media.video.with_name(f"{media.video.stem}.fr.learn.ass")
    out, err = capsys.readouterr()
    assert out.strip() == f"wrote {output}"
    assert "[translate]" in err
    lines = dialogues(output)
    assert len(lines) == 28
    first = lines[0].split("\\N")
    assert len(first) == 3  # A, C, D: French needs no transliteration line
    colours_a = re.findall(r"\\c&H([0-9A-F]{6})&", first[0])
    colours_c = re.findall(r"\\c&H([0-9A-F]{6})&", first[1])
    assert len(set(colours_a)) > 1  # per-word colours
    assert set(colours_c) <= set(colours_a)  # each gloss shares its word's colour
    assert first[2].endswith("Hi Margaux, have you seen my bike?")
    assert anthropic_mock.calls_to("POST", "/v1/messages")


def test_cli_generate_removes_sound_tags_from_top_level_words(
    settings: Any,
    synth_media_factory: SynthFactory,
    whisper_mock: WhisperMock,
    whisper_url: str,
) -> None:
    settings(transcription={"backend": "remote", "remote": {"base_url": whisper_url}})
    whisper_mock.responder = lambda call: {
        "language": "fr",
        "segments": [{"start": 1, "end": 2, "text": " (rires) Viens."}],
        "words": [
            {"word": "rires", "start": 1, "end": 1.4},
            {"word": "Viens", "start": 1.5, "end": 2},
        ],
    }
    video = synth_media_factory("audio_only").video
    assert cli.main(["generate", str(video), "--language", "fr", "--source", "whisper"]) == 0
    (line,) = dialogues(video.with_name(f"{video.stem}.fr.learn.ass"))
    assert "Viens." in line
    assert "rires" not in line


def test_lesson10_dry_run_prints_estimate(
    settings: Any,
    synth_media_factory: SynthFactory,
    anthropic_mock: LlmMockServer,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Lesson 10: the plan and a cost estimate before anything runs; no LLM request."""
    media = synth_media_factory()
    assert cli.main(["generate", str(media.video), "--dry-run"]) == 0
    out, _ = capsys.readouterr()
    assert "Language: French (fr)" in out
    assert "Source: embedded · Embedded #2" in out
    assert "skipped: hybrid: transcription is not configured" in out
    assert re.search(
        r"Estimate: \$\d+\.\d{4} \(\$\d+\.\d{4} to \$\d+\.\d{4}\) for about 28 cues", out
    )
    assert cli.main(["generate", str(media.video), "--dry-run", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["plan"]["primary"]["kind"] == "embedded"
    assert data["estimate"]["cueCount"] == 28 and data["estimate"]["priceKnown"]
    assert anthropic_mock.calls == []
    assert not media.video.with_name(f"{media.video.stem}.fr.learn.ass").exists()


def test_dry_run_honours_source(
    settings: Any,
    synth_media_factory: SynthFactory,
    anthropic_mock: LlmMockServer,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``--source whisper --dry-run`` previews the Whisper run (estimated from the duration),
    not the embedded track a run without ``--source`` would use."""
    settings(transcription={"backend": "remote", "remote": {"base_url": "http://w.invalid"}})
    media = synth_media_factory()
    args = ["generate", str(media.video), "--language", "fr", "--dry-run", "--source", "whisper"]
    assert cli.main(args) == 0
    out, _ = capsys.readouterr()
    assert "Source: whisper · Whisper transcription" in out
    assert cli.main([*args, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["plan"]["primary"]["kind"] == "whisper"
    assert data["plan"]["fallbacks"] == []
    assert anthropic_mock.calls == []


def test_cli_generate_json_and_language_from_the_audio(
    settings: Any, synth_media_factory: SynthFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    media = synth_media_factory()
    assert cli.main(["generate", str(media.video), "--json", "--layout", "inline"]) == 0
    data = json.loads(capsys.readouterr().out)  # one JSON document on stdout
    assert data["job"]["status"] == "completed"
    assert data["job"]["requestedBy"] == "cli"
    assert data["result"]["language"] == "fr"
    assert data["result"]["outputs"] == [
        str(media.video.with_name(f"{media.video.stem}.fr.learn.ass"))
    ]


def test_cli_usage_errors_exit_2(
    settings: Any, synth_media_factory: SynthFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    media = synth_media_factory()
    assert cli.main(["generate", str(media.video.with_name("missing.mkv"))]) == 2
    assert cli.main(["generate", str(media.video), "--language", "Klingon"]) == 2
    settings(languages={"native_language": "en", "learning_languages": []})
    assert cli.main(["generate", str(media.video)]) == 2
    err = capsys.readouterr().err
    assert "is not a file" in err
    assert "unknown language 'Klingon'" in err
    assert "use --language; the file has audio in fr" in err
    with pytest.raises(SystemExit) as caught:
        cli.main(["generate", str(media.video), "--layout", "diagonal"])
    assert caught.value.code == 2


def test_cli_failed_job_exits_1(
    settings: Any, synth_media_factory: SynthFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    media = synth_media_factory("audio_only")
    assert cli.main(["generate", str(media.video), "--language", "fr"]) == 1
    assert "failed (source_unavailable)" in capsys.readouterr().err


def test_cli_paused_job_exits_3(
    settings: Any, synth_media_factory: SynthFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    settings(budgets={"job_limit_usd": 0.000001})
    media = synth_media_factory()
    assert cli.main(["generate", str(media.video), "--language", "fr"]) == 3
    assert "paused (budget_job)" in capsys.readouterr().err


def test_cli_asks_before_an_expensive_run(
    settings: Any,
    translation_settings: TranslationSettings,
    synth_media_factory: SynthFactory,
    anthropic_mock: LlmMockServer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    prices = [
        {"provider": "anthropic", "model": "claude-test-model", "input_per_mtok_usd": 150,
         "output_per_mtok_usd": 750},
    ]  # fmt: skip
    settings(translation={"price_table": prices, "batch_size": 5})
    media = synth_media_factory()
    monkeypatch.setattr("sys.stdin", io.StringIO("n\n"))
    assert cli.main(["generate", str(media.video), "--language", "fr"]) == 1
    err = capsys.readouterr().err
    assert "Continue? [y/N]" in err and "nothing was done" in err
    assert anthropic_mock.calls == []
    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))
    assert cli.main(["generate", str(media.video), "--language", "fr", "--yes"]) == 0


def test_cli_interrupt_exits_130(
    settings: Any,
    synth_media_factory: SynthFactory,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def interrupted(*args: Any, **kwargs: Any) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(queue, "run_inline", interrupted)
    media = synth_media_factory()
    assert cli.main(["generate", str(media.video), "--language", "fr"]) == 130
    assert "interrupted" in capsys.readouterr().err


def test_cli_probe_text_and_json(
    settings: Any, synth_media_factory: SynthFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    media = synth_media_factory()
    assert cli.main(["probe", str(media.video), "--language", "fr"]) == 0
    out = capsys.readouterr().out
    assert "Embedded #3 · SubRip · French (forced): usable as none (Marked as forced" in out
    assert cli.main(["probe", str(media.video), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["language"] == "fr"
    assert data["probe"]["videoPath"] == str(media.video)
    assert cli.main(["probe", "/nonexistent/file.mkv"]) == 2


@pytest.mark.parametrize("command", ["generate", "probe"])
def test_cli_help(command: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        cli.main([command, "--help"])
    assert caught.value.code == 0
    assert "--language" in capsys.readouterr().out
