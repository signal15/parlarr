#!/usr/bin/env python3
"""Release helpers for .github/workflows/release.yml (brief D17, spec section 12). Stdlib only.

  release_meta.py tags REF            image tags for a git ref, one per line
  release_meta.py check-version REF   fail unless a v* tag equals __version__
  release_meta.py app-version        __version__ of the app
  release_meta.py short-description   image description (the OCI label in docker/Dockerfile)

Tags: refs/tags/vX.Y.Z gives latest, X.Y.Z and X.Y; a pre-release such as v1.2.3-rc.1 gives only
its own version (it never moves latest or X.Y); refs/heads/main gives develop. The version in
backend/parlarr/__init__.py must equal the tag, because the in-app update check compares
__version__ with the latest GitHub Release by SemVer.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEMVER_TAG = re.compile(
    r"refs/tags/v(?P<core>(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?:0|[1-9]\d*))"
    r"(?P<pre>-[0-9A-Za-z.-]+)?"
)
SHORT_DESCRIPTION_MAX = 100
DOCKERFILE = ROOT / "docker" / "Dockerfile"
DESCRIPTION_LABEL = re.compile(r'org\.opencontainers\.image\.description="([^"]*)"')


def tag_version(ref: str) -> str | None:
    """The version of a v* tag ref ("1.2.3" or "1.2.3-rc.1"), or None for any other ref."""
    match = SEMVER_TAG.fullmatch(ref)
    return match["core"] + (match["pre"] or "") if match else None


def image_tags(ref: str) -> list[str]:
    if ref == "refs/heads/main":
        return ["develop"]
    match = SEMVER_TAG.fullmatch(ref)
    version = tag_version(ref)
    if match is None or version is None:
        raise ValueError(f"{ref!r} is not refs/heads/main or a refs/tags/vX.Y.Z tag")
    if match["pre"]:
        return [version]
    return ["latest", version, f"{match['major']}.{match['minor']}"]


def app_version(root: Path = ROOT) -> str:
    text = (root / "backend" / "parlarr" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__ = "([^"]+)"$', text, re.MULTILINE)
    if match is None:
        raise ValueError("no __version__ in backend/parlarr/__init__.py")
    return match[1]


def short_description(path: Path = DOCKERFILE) -> str:
    """The OCI description label of the Dockerfile, which the release also sets as the index
    annotation that GHCR shows as the package description."""
    match = DESCRIPTION_LABEL.search(path.read_text(encoding="utf-8"))
    if match is None:
        raise ValueError(f"no org.opencontainers.image.description label in {path}")
    text = match[1].strip()
    if not 0 < len(text) <= SHORT_DESCRIPTION_MAX:
        raise ValueError(
            f"short description is {len(text)} characters (max {SHORT_DESCRIPTION_MAX})"
        )
    return text


def main(argv: list[str]) -> int:
    try:
        match argv:
            case ["tags", ref]:
                print("\n".join(image_tags(ref)))
            case ["check-version", ref]:
                version = tag_version(ref)
                if version is not None and version != app_version():
                    raise ValueError(f"tag version {version} != __version__ {app_version()}")
            case ["app-version"]:
                print(app_version())
            case ["short-description"]:
                print(short_description())
            case _:
                print(__doc__, file=sys.stderr)
                return 2
    except ValueError as err:
        print(f"release_meta: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
