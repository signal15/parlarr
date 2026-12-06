"""The compose examples in docker/ (spec section 12)."""

import shutil
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

# PyYAML is installed with uvicorn[standard], a runtime dependency.
import yaml

from parlarr.settings.sections.transcription import TranscriptionSettings
from tests.helpers import require

DOCKER_DIR = Path(__file__).resolve().parents[2] / "docker"
COMPOSE = DOCKER_DIR / "docker-compose.yml"
MAC_WHISPER = DOCKER_DIR / "docker-compose.mac-whisper.yml"


def load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data


def test_compose_example_runs_parlarr_with_sonarr_radarr_and_bazarr() -> None:
    services = load(COMPOSE)["services"]
    assert set(services) == {"parlarr", "sonarr", "radarr", "bazarr"}
    for name in ("sonarr", "radarr", "bazarr"):
        assert services[name]["image"].startswith(f"lscr.io/linuxserver/{name}:")
    parlarr = services["parlarr"]
    assert parlarr["build"] == {"context": "..", "dockerfile": "docker/Dockerfile"}
    assert "9797:9797" in parlarr["ports"]
    assert {"PUID", "PGID", "TZ", "UMASK"} <= set(parlarr["environment"])


def test_compose_example_shares_media_paths_and_keeps_config_per_app() -> None:
    services = load(COMPOSE)["services"]
    media = set()
    for name, service in services.items():
        mounts = dict(volume.rsplit(":", 1) for volume in service["volumes"])
        assert mounts.get(f"./config/{name}") == "/config"
        media.update(f"{source}:{target}" for source, target in mounts.items() if "MEDIA" in source)
    # One media mount, at the same path in every container: no path mappings needed.
    assert media == {"${MEDIA_DIR:-./media}:/data/media"}


def test_lesson9_compose_example_points_transcription_at_remote_host() -> None:
    overlay = load(MAC_WHISPER)
    settings = TranscriptionSettings.model_validate(overlay["x-parlarr-settings"]["transcription"])
    assert settings.backend == "remote"
    url = urlsplit(settings.remote.base_url)
    assert url.scheme == "http"
    assert url.port == 8080
    assert url.hostname is not None and url.hostname.endswith(".local")
    # Bonjour names do not resolve inside containers: the overlay maps the Mac's name.
    hosts = [entry.split(":", 1)[0] for entry in overlay["services"]["parlarr"]["extra_hosts"]]
    assert url.hostname in hosts
    # Metal Whisper cannot run in Docker, so the overlay must not switch to the local backend.
    assert "local" not in overlay["x-parlarr-settings"]["transcription"]


@pytest.mark.integration
@pytest.mark.parametrize("files", [[COMPOSE], [COMPOSE, MAC_WHISPER]], ids=["base", "mac-whisper"])
def test_compose_config_validates(files: list[Path]) -> None:
    docker = shutil.which("docker")
    ok = docker is not None and (
        subprocess.run(
            ["docker", "compose", "version"], capture_output=True, check=False
        ).returncode
        == 0
    )
    require("docker", ok, "needs docker compose")
    args = [arg for path in files for arg in ("-f", str(path))]
    result = subprocess.run(
        ["docker", "compose", *args, "config", "--quiet"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
