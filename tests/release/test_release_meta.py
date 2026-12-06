"""scripts/release_meta.py: image tags, version alignment and the image description (PR-27)."""

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

import parlarr

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "release_meta.py"

_spec = importlib.util.spec_from_file_location("release_meta", SCRIPT)
assert _spec is not None and _spec.loader is not None
release_meta = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release_meta)


def run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args], capture_output=True, text=True, check=False
    )


def test_tags_for_a_release_tag_are_latest_full_version_and_minor() -> None:
    assert release_meta.image_tags("refs/tags/v1.2.3") == ["latest", "1.2.3", "1.2"]
    assert release_meta.image_tags("refs/tags/v0.10.0") == ["latest", "0.10.0", "0.10"]


def test_tags_for_a_release_tag_through_the_cli() -> None:
    result = run("tags", "refs/tags/v1.2.3")
    assert result.returncode == 0
    assert result.stdout.split() == ["latest", "1.2.3", "1.2"]


def test_main_publishes_develop_only() -> None:
    assert release_meta.image_tags("refs/heads/main") == ["develop"]


@pytest.mark.parametrize("ref", ["refs/tags/v1.2.3-rc.1", "refs/tags/v2.0.0-beta"])
def test_prerelease_never_moves_latest_or_minor(ref: str) -> None:
    (tag,) = release_meta.image_tags(ref)
    assert tag == ref.removeprefix("refs/tags/v")


@pytest.mark.parametrize(
    "ref",
    [
        "refs/heads/staging",
        "refs/heads/feature/x",
        "refs/tags/1.2.3",
        "refs/tags/v1.2",
        "refs/tags/v01.2.3",
        "refs/tags/v1.2.3+build",
        "refs/tags/latest",
        "v1.2.3",
    ],
)
def test_other_refs_have_no_tags(ref: str) -> None:
    with pytest.raises(ValueError, match="not refs/heads/main"):
        release_meta.image_tags(ref)
    assert run("tags", ref).returncode == 1


def test_app_version_is_semver_and_matches_the_package() -> None:
    # A release candidate carries its pre-release suffix (docs/maintainers/releasing.md).
    assert re.fullmatch(r"\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?", parlarr.__version__)
    assert release_meta.app_version() == parlarr.__version__
    assert run("app-version").stdout.strip() == parlarr.__version__


def test_release_tag_must_equal_the_app_version() -> None:
    """The in-app update check compares __version__ with the latest GitHub Release."""
    assert run("check-version", f"refs/tags/v{parlarr.__version__}").returncode == 0
    bad = run("check-version", "refs/tags/v99.0.0")
    assert bad.returncode == 1
    assert "!= __version__" in bad.stderr
    assert run("check-version", "refs/heads/main").returncode == 0


def test_prerelease_tag_must_equal_a_prerelease_app_version(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(release_meta, "app_version", lambda: "1.2.3-rc.1")
    assert release_meta.main(["check-version", "refs/tags/v1.2.3-rc.1"]) == 0
    assert release_meta.main(["check-version", "refs/tags/v1.2.3"]) == 1
    assert "1.2.3 != __version__ 1.2.3-rc.1" in capsys.readouterr().err
    monkeypatch.setattr(release_meta, "app_version", lambda: "1.2.3")
    assert release_meta.main(["check-version", "refs/tags/v1.2.3-rc.1"]) == 1


def test_short_description_is_the_dockerfile_description_label() -> None:
    """GHCR shows the index annotation the release sets from it; one source for both."""
    text = release_meta.short_description()
    assert 0 < len(text) <= 100
    dockerfile = (ROOT / "docker" / "Dockerfile").read_text(encoding="utf-8")
    assert f'org.opencontainers.image.description="{text}"' in dockerfile
    assert run("short-description").stdout.strip() == text


def test_short_description_over_100_characters_or_missing_is_rejected(tmp_path: Path) -> None:
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text(
        f'LABEL org.opencontainers.image.description="{"x" * 101}"\n', encoding="utf-8"
    )
    with pytest.raises(ValueError, match="101 characters"):
        release_meta.short_description(dockerfile)
    dockerfile.write_text('LABEL org.opencontainers.image.title="Parlarr"\n', encoding="utf-8")
    with pytest.raises(ValueError, match=r"no org\.opencontainers\.image\.description"):
        release_meta.short_description(dockerfile)


def test_docker_hub_commands_are_gone() -> None:
    """Images are published only to GHCR (brief D17, issue #209)."""
    assert run("dockerhub-sync").returncode == 2
    assert not hasattr(release_meta, "sync_dockerhub_description")


def test_unknown_command_exits_2() -> None:
    assert run("nope").returncode == 2
