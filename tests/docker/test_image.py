"""Tests of a built image. They need Docker and an image in PARLARR_TEST_IMAGE (`make docker-smoke`
builds one and sets it; docker.yml does the same with PARLARR_REQUIRE=docker, so they never skip
in CI)."""

import json
import os
import shutil
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.helpers import require

pytestmark = [pytest.mark.integration, pytest.mark.slow]

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def image() -> str:
    name = os.environ.get("PARLARR_TEST_IMAGE", "")
    docker_ok = (
        shutil.which("docker") is not None
        and subprocess.run(["docker", "info"], capture_output=True, check=False).returncode == 0
    )
    require("docker", bool(name) and docker_ok, "needs Docker and PARLARR_TEST_IMAGE")
    return name


@pytest.fixture
def volumes() -> Iterator[list[str]]:
    """Uniquely named volumes for a test; append names to it and they are removed afterwards."""
    names: list[str] = []
    yield names
    if names:
        subprocess.run(["docker", "volume", "rm", "-f", *names], capture_output=True, check=False)


def new_volume(volumes: list[str]) -> str:
    name = f"parlarr-test-{uuid.uuid4().hex[:12]}"
    volumes.append(name)
    return name


def run(
    image: str, *args: str, env: dict[str, str] | None = None, flags: tuple[str, ...] = ()
) -> subprocess.CompletedProcess[str]:
    """``docker run --rm`` with a unique name; --rm also removes the anonymous /config volume."""
    flags = (f"--name=parlarr-test-{uuid.uuid4().hex[:12]}", *flags)
    for key, value in (env or {}).items():
        flags += ("-e", f"{key}={value}")
    return subprocess.run(
        ["docker", "run", "--rm", *flags, image, *args],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_lesson8_image_ffmpeg_has_libass(image: str) -> None:
    result = run(image, "ffmpeg", "-hide_banner", "-filters")
    assert result.returncode == 0, result.stderr
    names = [line.split()[1] for line in result.stdout.splitlines() if len(line.split()) > 1]
    assert "subtitles" in names
    assert "ass" in names


def test_the_usage_ping_reports_the_official_image(image: str) -> None:
    """Brief D22: the Dockerfile sets PARLARR_CONTAINER=1, so the ping body says "docker": true."""
    code = (
        "import json; from parlarr.jobs.maintenance import usage; "
        "print(json.dumps(usage.ping_body('x')))"
    )
    result = run(image, "python", "-c", code)
    assert result.returncode == 0, result.stderr
    body = json.loads(result.stdout.strip().splitlines()[-1])
    assert (body["docker"], body["os"]) == (True, "linux")
    assert body["arch"] in ("amd64", "arm64")


def test_container_smoke(image: str) -> None:
    """scripts/docker_smoke.sh: /ping, healthy, UI, PUID/PGID, hasLibass, cleanup."""
    result = subprocess.run(
        ["bash", str(REPO / "scripts" / "docker_smoke.sh"), image],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "docker smoke test passed" in result.stdout


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"PUID": "0"}, "must not be 0"),
        ({"PGID": "0"}, "must not be 0"),
        ({"PUID": "abc"}, "PUID must be a number"),
        ({"PGID": "x"}, "PGID must be a number"),
        ({"UMASK": "99"}, "UMASK must be an octal mask"),
    ],
)
def test_entrypoint_refuses_root_and_invalid_values(
    image: str, env: dict[str, str], message: str
) -> None:
    result = run(image, "true", env=env)
    assert result.returncode == 64
    assert message in result.stderr


def test_entrypoint_with_user_flag_runs_as_that_user(image: str) -> None:
    """--user (rootless Podman, Kubernetes runAsUser): no setpriv, no ownership changes."""
    result = run(
        image, "sh", "-c", 'id -u; id -g; umask; stat -c %u:%g "$HOME"', flags=("--user=1234:1234",)
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["1234", "1234", "0022", "0:0"]


def test_entrypoint_reowns_existing_files(image: str, volumes: list[str]) -> None:
    """A changed PUID/PGID and a file created as root (docker exec) are both re-owned."""
    config = ("-v", f"{new_volume(volumes)}:/config")
    first = run(
        image,
        "sh",
        "-c",
        "mkdir /config/d && touch /config/a /config/d/b",
        env={"PUID": "2345", "PGID": "2345"},
        flags=config,
    )
    assert first.returncode == 0, first.stderr
    as_root = run(image, "-c", "touch /config/root-file", flags=(*config, "--entrypoint=sh"))
    assert as_root.returncode == 0, as_root.stderr
    second = run(
        image,
        "find",
        "/config",
        "-exec",
        "stat",
        "-c",
        "%n %u:%g",
        "{}",
        "+",
        env={"PUID": "3456", "PGID": "4567"},
        flags=config,
    )
    assert second.returncode == 0, second.stderr
    owners = dict(line.rsplit(" ", 1) for line in second.stdout.splitlines())
    assert {"/config/a", "/config/d/b", "/config/root-file"} <= set(owners)
    assert set(owners.values()) == {"3456:4567"}, owners


@pytest.mark.parametrize(
    "mount_point", ["/config/shared", "/config/x[1]", "/config/a*?b", "/config/back\\slash"]
)
def test_entrypoint_leaves_nested_mounts_alone(
    image: str, volumes: list[str], mount_point: str
) -> None:
    """A mount under /config (a model cache, a NAS share) keeps its owners, glob characters too."""
    shared = new_volume(volumes)
    seed = run(
        image,
        "-c",
        "touch /v/f && chown 4242:4242 /v/f",
        flags=("-v", f"{shared}:/v", "--entrypoint=sh"),
    )
    assert seed.returncode == 0, seed.stderr
    mounts = ("-v", f"{new_volume(volumes)}:/config", "-v", f"{shared}:{mount_point}")
    result = run(image, "stat", "-c", "%u:%g", f"{mount_point}/f", "/config", flags=mounts)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["4242:4242", "1000:1000"]


def test_entrypoint_applies_puid_pgid_umask_and_tz(image: str) -> None:
    env = {"PUID": "2345", "PGID": "3456", "UMASK": "027", "TZ": "Asia/Tokyo"}
    script = 'id -u; id -g; id -G; umask; date +%Z; stat -c %u:%g "$HOME"'
    result = run(image, "sh", "-c", script, env=env)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["2345", "3456", "3456", "0027", "JST", "2345:3456"]


def test_image_runs_nothing_as_root_by_default(image: str) -> None:
    result = run(image, "id", "-u")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "1000"
