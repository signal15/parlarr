"""scripts/fetch_model.py (pinned, checksum-verified model downloads) and the docker.yml jobs
that run the real transcription backends with those models (docs/maintainers/ci.md)."""

import hashlib
import importlib.util
import re
from pathlib import Path
from types import ModuleType

import pytest
import yaml

from tests.helpers import TESTS_DIR

REPO = TESTS_DIR.parent
WORKFLOW = yaml.safe_load((REPO / ".github" / "workflows" / "docker.yml").read_text("utf-8"))


def load_fetch_model() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "fetch_model", REPO / "scripts" / "fetch_model.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def fetcher(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """The script with one fake model, served from a local directory laid out like Hugging Face."""
    module = load_fetch_model()
    upstream = tmp_path / "upstream"
    (upstream / "org/model/resolve/abc123").mkdir(parents=True)
    (upstream / "org/model/resolve/abc123/model.bin").write_bytes(b"weights")
    digest = hashlib.sha256(b"weights").hexdigest()
    monkeypatch.setattr(module, "BASE_URL", upstream.as_uri())
    monkeypatch.setattr(module, "MODELS", {"fake": ("org/model", "abc123", {"model.bin": digest})})
    return module


def test_fetch_downloads_and_verifies(fetcher: ModuleType, tmp_path: Path) -> None:
    assert fetcher.main(["fake", str(tmp_path / "dest")]) == 0
    assert (tmp_path / "dest/model.bin").read_bytes() == b"weights"
    assert sorted(p.name for p in (tmp_path / "dest").iterdir()) == ["model.bin"]


def test_fetch_keeps_a_verified_cache_without_downloading(
    fetcher: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / "model.bin").write_bytes(b"weights")
    monkeypatch.setattr(fetcher, "BASE_URL", (tmp_path / "offline").as_uri())
    fetcher.fetch("fake", dest)
    assert "verified (cached): model.bin" in capsys.readouterr().out


def test_fetch_replaces_a_corrupted_cache(fetcher: ModuleType, tmp_path: Path) -> None:
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / "model.bin").write_bytes(b"truncated")
    fetcher.fetch("fake", dest)
    assert (dest / "model.bin").read_bytes() == b"weights"


def test_fetch_rejects_a_checksum_mismatch(fetcher: ModuleType, tmp_path: Path) -> None:
    (tmp_path / "upstream/org/model/resolve/abc123/model.bin").write_bytes(b"tampered")
    with pytest.raises(SystemExit, match=r"checksum mismatch for .*model\.bin"):
        fetcher.fetch("fake", tmp_path / "dest")
    assert list((tmp_path / "dest").iterdir()) == []


def test_fetch_usage_errors(capsys: pytest.CaptureFixture[str]) -> None:
    module = load_fetch_model()
    assert module.main([]) == 2
    assert module.main(["no-such-model", "dest"]) == 2
    assert "usage: fetch_model.py {faster-whisper-tiny,ggml-tiny} DEST" in capsys.readouterr().err


def test_pinned_models_name_a_commit_and_every_checksum() -> None:
    module = load_fetch_model()
    assert module.BASE_URL == "https://huggingface.co"
    for _repo, commit, files in module.MODELS.values():
        assert re.fullmatch(r"[0-9a-f]{40}", commit)
        assert all(re.fullmatch(r"[0-9a-f]{64}", digest) for digest in files.values())
    # Everything faster-whisper loads from a CTranslate2 model directory.
    files = module.MODELS["faster-whisper-tiny"][2]
    assert {"config.json", "model.bin", "tokenizer.json", "vocabulary.txt"} <= set(files)


def run_lines(job: str) -> str:
    return "\n".join(step.get("run", "") for step in WORKFLOW["jobs"][job]["steps"])


def cache_keys(job: str) -> list[str]:
    steps = WORKFLOW["jobs"][job]["steps"]
    return [s["with"]["key"] for s in steps if s.get("uses", "").startswith("actions/cache@")]


def test_ci_transcribes_locally_inside_the_built_image() -> None:
    build = run_lines("build")
    assert "scripts/fetch_model.py faster-whisper-tiny" in build
    assert "--network none" in build and "parlarr:ci" in build
    assert "verify_whisper_server.py --local-model" in build
    assert '--expect "$SPEECH_EXPECT"' in build
    assert cache_keys("build") == ["faster-whisper-tiny-${{ hashFiles('scripts/fetch_model.py') }}"]


def test_ci_runs_a_real_whisper_server_pinned_by_digest() -> None:
    job = WORKFLOW["jobs"]["whisper-server"]
    assert "if" not in job  # runs on pull requests too
    assert re.fullmatch(
        r"ghcr\.io/ggml-org/whisper\.cpp:main-[0-9a-f]{40}@sha256:[0-9a-f]{64}",
        job["env"]["WHISPER_IMAGE"],
    )
    steps = run_lines("whisper-server")
    assert "scripts/fetch_model.py ggml-tiny" in steps
    assert "-p 127.0.0.1::8080" in steps  # random host port
    assert 'verify_whisper_server.py --url "$WHISPER_URL"' in steps
    assert '--expect "$SPEECH_EXPECT"' in steps
    assert 'docker rm -f "$WHISPER_CONTAINER"' in steps
    assert cache_keys("whisper-server") == ["ggml-tiny-${{ hashFiles('scripts/fetch_model.py') }}"]


def test_ci_expects_a_word_of_the_spoken_sentence() -> None:
    env = WORKFLOW["env"]
    assert env["SPEECH_EXPECT"] in env["SPEECH_TEXT"].lower().split()
