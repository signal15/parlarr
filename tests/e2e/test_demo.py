"""``parlarr demo`` as a real process (docs/design/04-testing.md section 12.1; marker ``e2e``, run
by the ``python-e2e`` job of e2e.yml).

``--seed-only`` writes a consistent ``demo.json`` and probe-able media; a full start answers
``/ping``, rejects the API without a key and serves every mock URL in ``demo.json``; a second
start with the same config dir reuses the seed and the ports.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest

from tests.helpers import TESTS_DIR, has_ffmpeg, require, wait_for

pytestmark = pytest.mark.e2e

REPO_ROOT = TESTS_DIR.parent
START_TIMEOUT_S = 120


@pytest.fixture
def demo_env(config_dir: Path) -> dict[str, str]:
    require("ffmpeg", has_ffmpeg(), "ffmpeg/ffprobe not installed")
    return {**os.environ, "PARLARR_CONFIG_DIR": str(config_dir), "PARLARR_DEMO_LATENCY_MS": "0"}


def state(config_dir: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((config_dir.resolve() / "demo" / "demo.json").read_text())
    return data


def start(config_dir: Path, env: dict[str, str], port: int = 0) -> subprocess.Popen[bytes]:
    """``python -m parlarr demo``; returns once it printed its URL line (into ``demo.log``)."""
    log = config_dir / "demo.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    offset = log.stat().st_size if log.exists() else 0
    with log.open("ab") as out:
        process = subprocess.Popen(
            [sys.executable, "-m", "parlarr", "demo", "--port", str(port)],
            cwd=REPO_ROOT,
            env=env,
            stdout=out,
            stderr=subprocess.STDOUT,
        )

    def started() -> bool:
        assert process.poll() is None, log.read_text(errors="replace")[-4000:]
        return b"PARLARR_DEMO_URL=" in log.read_bytes()[offset:]

    wait_for(started, timeout=START_TIMEOUT_S, interval=0.2)
    return process


def stop(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.send_signal(signal.SIGKILL)
    process.wait(timeout=30)


@pytest.fixture
def demo(config_dir: Path, demo_env: dict[str, str]) -> Iterator[subprocess.Popen[bytes]]:
    process = start(config_dir, demo_env)
    yield process
    stop(process)


def test_seed_only_writes_a_consistent_demo_json_and_probeable_media(
    config_dir: Path, demo_env: dict[str, str]
) -> None:
    done = subprocess.run(
        [sys.executable, "-m", "parlarr", "demo", "--seed-only"],
        cwd=REPO_ROOT,
        env=demo_env,
        capture_output=True,
        text=True,
        timeout=START_TIMEOUT_S,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "PARLARR_DEMO_URL" not in done.stdout
    seeded = state(config_dir)
    assert seeded["seedVersion"] == 1
    assert {
        "sonarr",
        "radarr",
        "bazarr",
        "whisper",
        "anthropic",
        "openai",
        "jellyfin",
        "notify",
    } == set(seeded["mocks"])
    video = (
        Path(seeded["mediaRoot"])
        / "movies"
        / "El Faro de Papel (2021)"
        / "El Faro de Papel (2021).mkv"
    )
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(video)],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    streams = json.loads(probe.stdout)["streams"]
    audio = [s for s in streams if s["codec_type"] == "audio"]
    assert audio and audio[0]["tags"]["language"] == "spa"


def test_a_running_demo_answers_rejects_the_api_without_a_key_and_serves_its_mocks(
    demo: subprocess.Popen[bytes], config_dir: Path
) -> None:
    running = state(config_dir)
    assert running["pid"] == demo.pid
    app = running["appUrl"]
    assert httpx2.get(f"{app}/ping").status_code == 200
    # First run: the API is closed until the wizard creates the login, then it needs the key.
    closed = httpx2.get(f"{app}/api/v1/system/status")
    assert closed.status_code == 403 and closed.json()["code"] == "setup_required"
    with httpx2.Client(base_url=app) as browser:
        created = browser.post(
            "/api/v1/setup/credentials", json={"username": "demo", "password": "demo-password"}
        )
        assert created.status_code == 204
        key = browser.get("/initialize.json").json()["apiKey"]
    assert httpx2.get(f"{app}/api/v1/system/status").status_code == 401
    status = httpx2.get(f"{app}/api/v1/system/status", headers={"X-Api-Key": key})
    assert status.status_code == 200
    for name, mock in running["mocks"].items():
        calls = httpx2.get(mock["url"] + "/__mock/calls")
        assert calls.status_code == 200, name


def test_a_second_start_reuses_the_seed_and_the_ports(
    config_dir: Path, demo_env: dict[str, str]
) -> None:
    first = start(config_dir, demo_env)
    before = state(config_dir)
    video = (
        Path(before["mediaRoot"])
        / "movies"
        / "Le Dernier Croissant (2022)"
        / "Le Dernier Croissant (2022).mkv"
    )
    inode = video.stat().st_ino
    stop(first)
    second = start(config_dir, demo_env)
    try:
        after = state(config_dir)
        assert after["port"] == before["port"] and after["mocks"] == before["mocks"]
        assert after["pid"] == second.pid != before["pid"]
        assert video.stat().st_ino == inode
        assert httpx2.get(after["appUrl"] + "/ping").status_code == 200
        sonarr = after["mocks"]["sonarr"]
        cover = httpx2.get(
            sonarr["url"] + "/MediaCover/1/poster.jpg", params={"apikey": sonarr["apiKey"]}
        )
        assert cover.headers["content-type"] == "image/png" and cover.content[:4] == b"\x89PNG"
    finally:
        stop(second)
