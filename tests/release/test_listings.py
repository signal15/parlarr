"""Unraid template, install guide and maintainer docs match the image (PR-27, spec section 12)."""

import re
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
UNRAID = ROOT / "docker" / "unraid" / "parlarr.xml"
INSTALL = ROOT / "docs" / "install.md"
README = ROOT / "README.md"
RELEASING = ROOT / "docs" / "maintainers" / "releasing.md"
DOCKERFILE = (ROOT / "docker" / "Dockerfile").read_text(encoding="utf-8")
CONFIG_PY = (ROOT / "backend" / "parlarr" / "core" / "config.py").read_text(encoding="utf-8")


def image_env_vars() -> set[str]:
    """Every variable the image or the app reads: Dockerfile ENV plus parlarr.core.config."""
    runtime = DOCKERFILE.split("AS runtime", 1)[1]
    block = re.search(r"^ENV (.*?)(?<!\\)\n", runtime, re.MULTILINE | re.DOTALL)
    assert block is not None
    declared = set(re.findall(r"(\w+)=", block[1].replace("\\\n", " ")))
    declared.discard("PATH")
    declared -= {"PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE"}
    return declared | set(re.findall(r'env\.get\("(PARLARR_\w+)"\)', CONFIG_PY))


def template() -> ET.Element:
    return ET.parse(UNRAID).getroot()  # noqa: S314 (our own file, not untrusted input)


def configs(kind: str) -> dict[str, ET.Element]:
    return {c.attrib["Target"]: c for c in template().findall("Config") if c.attrib["Type"] == kind}


def test_unraid_template_is_well_formed_xml_for_community_applications() -> None:
    root = template()
    assert root.tag == "Container"
    assert root.attrib["version"] == "2"
    assert root.findtext("Name") == "parlarr"
    for tag in ("Repository", "Overview", "Category", "WebUI", "Icon", "TemplateURL", "Support"):
        assert (root.findtext(tag) or "").strip(), tag


def test_unraid_template_lists_every_env_var_of_the_image() -> None:
    expected = image_env_vars()
    assert {"PUID", "PGID", "UMASK", "TZ", "HF_HOME", "PARLARR_PORT"} <= expected
    assert {"PARLARR_CONFIG_DIR", "PARLARR_DATABASE_URL", "PARLARR_LOG_LEVEL"} <= expected
    assert "PARLARR_URL_BASE" in expected
    assert set(configs("Variable")) == expected


def test_unraid_template_lists_the_volume_and_port_of_the_image() -> None:
    volume = re.search(r"^VOLUME (\S+)$", DOCKERFILE, re.MULTILINE)
    port = re.search(r"^EXPOSE (\d+)$", DOCKERFILE, re.MULTILINE)
    assert volume is not None and port is not None
    paths = configs("Path")
    assert volume[1] in paths
    assert "/data/media" in paths  # the media library, same path as Sonarr and Radarr
    assert set(configs("Port")) == {port[1]}


def test_unraid_defaults_follow_unraid_conventions_and_the_entrypoint() -> None:
    variables = configs("Variable")
    assert variables["PUID"].attrib["Default"] == "99"
    assert variables["PGID"].attrib["Default"] == "100"
    assert variables["UMASK"].attrib["Default"] == "022"
    assert template().findtext("WebUI") == "http://[IP]:[PORT:9797]"
    assert "9797" in configs("Port")
    assert configs("Variable")["PARLARR_DATABASE_URL"].attrib["Mask"] == "true"


def test_unraid_icon_and_repository_point_at_the_brand_asset_and_the_published_image() -> None:
    """The website publishes the template and the brand icon (scripts/build_site.py), so they
    load while the repository is private (issue #93)."""
    assert template().findtext("Icon") == "https://parlarr.app/unraid/parlarr-icon-512.png"
    assert template().findtext("TemplateURL") == "https://parlarr.app/unraid/parlarr.xml"
    build = (ROOT / "scripts" / "build_site.py").read_text(encoding="utf-8")
    assert '"unraid/parlarr.xml": ROOT / "docker" / "unraid" / "parlarr.xml"' in build
    assert '"unraid/parlarr-icon-512.png": ROOT / "assets" / "brand" / "png"' in build
    assert (ROOT / "assets" / "brand" / "png" / "parlarr-icon-512.png").is_file()
    assert (template().findtext("Repository") or "").startswith("ghcr.io/signal15/parlarr:")


def test_unraid_links_need_no_access_to_the_private_repository() -> None:
    assert template().findtext("Project") == "https://parlarr.app"
    assert (template().findtext("Support") or "").startswith("https://parlarr.app/docs/")
    for tag in ("Registry", "Support", "Project", "TemplateURL", "Icon"):
        assert "github.com/signal15/parlarr" not in (template().findtext(tag) or ""), tag
        assert "raw.githubusercontent.com" not in (template().findtext(tag) or ""), tag


def test_every_listing_pulls_the_same_image() -> None:
    """The image is published only to GHCR (brief D17, issue #209)."""
    compose = ROOT / "docker" / "docker-compose.yml"
    for path in (README, INSTALL, UNRAID, compose):
        refs = set(
            re.findall(r"(?<![\w/:.-])(?:[\w.-]+/)+parlarr:[\w.-]+", path.read_text("utf-8"))
        )
        assert refs == {"ghcr.io/signal15/parlarr:latest"}, path.name


def test_install_guide_documents_every_env_var_volume_port_tag_and_architecture() -> None:
    text = INSTALL.read_text(encoding="utf-8")
    for name in image_env_vars():
        assert f"`{name}`" in text, name
    assert "`/config`" in text and "`/data/media`" in text
    assert "`9797/tcp`" in text
    for tag in ("latest", "X.Y.Z", "X.Y", "develop"):
        assert f"`{tag}`" in text
    assert "`linux/amd64`" in text and "`linux/arm64`" in text


def test_maintainer_docs_cover_the_publishing_protections() -> None:
    text = RELEASING.read_text(encoding="utf-8")
    for needle in (
        "`publish`",
        "Selected branches and tags",
        "`v*`",
        "Restrict creations",
        "Restrict updates",
        "Restrict deletions",
        "Maintain and Admin",
        "`packages: write`",
        "Change visibility: **Public**",
        "`PUBLISH_ENABLED`",
        "fail closed",
        "GitHub Free",
        "Pro, Team or Enterprise",
        "Required reviewers",
        "can never be made private again",
        "docker buildx imagetools inspect",
        "__version__",
        "cannot limit a `GITHUB_TOKEN`",
        "Restrict file paths",
    ):
        assert needle.lower() in text.lower(), needle


def test_platform_sections_point_at_the_quick_start_compose_file() -> None:
    # The Synology Compose file (with ./config and /volume1 paths) sits above TrueNAS and
    # Portainer, so "the Compose file from above" would send readers to the wrong one.
    text = INSTALL.read_text(encoding="utf-8")
    assert "Compose file from above" not in text
    for section in ("## TrueNAS SCALE", "## Portainer"):
        body = text.split(section, 1)[1].split("\n## ", 1)[0]
        assert "(#docker-and-docker-compose)" in body, section
