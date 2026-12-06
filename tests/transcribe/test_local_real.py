"""Real faster-whisper run (docs/design/04-testing.md section 16). Tests never download models:
point PARLARR_TEST_WHISPER_MODEL_DIR at a downloaded model (a CTranslate2 model directory or a
download root that holds one, e.g. ``models--Systran--faster-whisper-tiny``)."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from parlarr.settings.sections.transcription import LocalTranscriptionConfig
from parlarr.transcribe import AudioInput, LocalTranscriber

pytestmark = [pytest.mark.anyio, pytest.mark.slow, pytest.mark.usefixtures("ffmpeg")]

SENTENCE = "Bonjour Margaux. On va au marché demain matin ?"


def model_dir() -> Path:
    pytest.importorskip("faster_whisper", reason="the local-whisper extra is not installed")
    root = os.environ.get("PARLARR_TEST_WHISPER_MODEL_DIR")
    if not root:
        pytest.skip("PARLARR_TEST_WHISPER_MODEL_DIR is not set")
    found = [p.parent for p in sorted(Path(root).glob("**/model.bin"))]
    if not found:
        pytest.fail(f"no model.bin under {root}")
    return found[0]


def clip(tmp_path: Path) -> tuple[Path, bool]:
    """Speech from macOS `say` when available, else a synthetic tone (no speech)."""
    if shutil.which("say"):
        aiff = tmp_path / "speech.aiff"
        subprocess.run(["say", "-v", "Thomas", "-o", str(aiff), SENTENCE], check=True)
        return aiff, True
    tone = tmp_path / "tone.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=duration=3",
            str(tone),
        ],
        check=True,
    )
    return tone, False


async def test_local_backend_transcribes_the_synthetic_clip(tmp_path: Path) -> None:
    model = model_dir()
    source, speech = clip(tmp_path)
    cfg = LocalTranscriptionConfig(model=str(model), beam_size=1)
    transcriber = LocalTranscriber(cfg, vad=False, models_dir=tmp_path / "models")

    async def checkpoint() -> None:
        return None

    result = await transcriber.transcribe(
        AudioInput(path=source, source_path=source, start_ms=1000, end_ms=6000),
        language="fr",
        progress=lambda fraction, message: None,
        checkpoint=checkpoint,
    )
    await transcriber.aclose()
    transcript = result.transcript
    assert result.model == str(model)
    assert transcript.language == "fr"
    if speech:
        words = [w for seg in transcript.segments for w in seg.words]
        assert words and all(w.start_ms >= 1000 for w in words)
        assert "bonjour" in " ".join(s.text for s in transcript.segments).lower()
