"""Documentation (PR-28): generated references, README items, example frames and local links."""

import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import tomllib
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

# PyYAML is installed with uvicorn[standard], a runtime dependency.
import yaml

from parlarr.api.app import openapi_document
from parlarr.jobs.maintenance.usage import ping_body
from parlarr.settings.registry import load_sections
from parlarr.settings.service import section_schema

REPO = Path(__file__).resolve().parents[2]
README = REPO / "README.md"
DOCS = REPO / "docs"
RAW_MAIN = "https://raw.githubusercontent.com/signal15/parlarr/main/"
BLOB_MAIN = "https://github.com/signal15/parlarr/blob/main/"
TREE_MAIN = "https://github.com/signal15/parlarr/tree/main/"
# The owner's PayPal donation page (issue #94); DONATE_URL in frontend/src/app/nav.ts matches.
DONATE_URL = "https://www.paypal.com/donate/?hosted_button_id=MSQPHLCM9CEUJ"
# PayPal's Donate button in the README support section: the one remote image the README may show
# (GitHub proxies README images), and only as a link to the donation page.
DONATE_BUTTON = re.compile(
    r"\[!\[Donate with PayPal\]\(https://[^)\s]+\)\]\(" + re.escape(DONATE_URL) + r"\)"
)


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gen = load("gen_docs_reference")
examples = load("render_examples")


# --- generated references ---------------------------------------------------------------------


def _fields(schema: dict[str, Any]) -> set[str]:
    """Names of every field of a section: its own properties and those of each nested model."""
    names = set(schema.get("properties", {}))
    for model in schema.get("$defs", {}).values():
        names |= set(model.get("properties", {}))
    return names


def test_configuration_reference_lists_every_settings_field_of_every_section() -> None:
    text = (DOCS / "reference" / "configuration.md").read_text(encoding="utf-8")
    parts = re.split(r"^## ", text, flags=re.M)
    sections = load_sections()
    assert len(sections) >= 12
    for info in sections.values():
        part = next(p for p in parts if p.startswith(f"{info.title} (`{info.name}`"))
        rows = set(re.findall(r"^\| `([^`]+)` \|", part, flags=re.M))
        leaves = {re.split(r"\.|\[\]\.", row)[-1] for row in rows}
        missing = _fields(section_schema(info)) - leaves
        assert not missing, f"{info.name}: {sorted(missing)}"


def test_api_reference_lists_every_endpoint() -> None:
    text = (DOCS / "reference" / "api.md").read_text(encoding="utf-8")
    doc = openapi_document()
    operations = [(m, p) for p, item in doc["paths"].items() for m in item]
    assert len(operations) > 80
    for method, path in operations:
        assert f"### `{method.upper()} {path}`" in text
    for name in doc["components"]["schemas"]:
        assert f"### `{name}` {{#{gen._anchor(name)}}}" in text


def test_api_reference_links_command_variants_and_names() -> None:
    """The command body is a oneOf over the commands; each command's name is a const."""
    text = (DOCS / "reference" / "api.md").read_text(encoding="utf-8")
    body = next(
        line
        for line in text.splitlines()
        if line.startswith("Request body") and "GenerateCommand" in line
    )
    assert "[`CancelJobCommand`](#schema-canceljobcommand)" in body
    assert '| `name` | `"Generate"` |' in text


def test_generated_references_are_current() -> None:
    """Reference freshness check (docs.yml runs the same command)."""
    assert gen.main(["--check"]) == 0


def test_check_fails_on_a_stale_reference_and_a_rewrite_fixes_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    shutil.copy(README, tmp_path / "README.md")
    shutil.copytree(DOCS / "reference", tmp_path / "docs" / "reference")
    stale = tmp_path / "docs" / "reference" / "api.md"
    stale.write_text(stale.read_text(encoding="utf-8").replace("GET /ping", "GET /pong"))
    assert gen.main(["--check", "--root", str(tmp_path)]) == 1
    assert "docs/reference/api.md" in capsys.readouterr().err
    assert gen.main(["--root", str(tmp_path)]) == 0
    assert gen.main(["--check", "--root", str(tmp_path)]) == 0


def test_readme_without_cost_table_markers_is_reported(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("# no markers\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="cost-table"):
        gen.outputs(tmp_path)


def test_cost_table_comes_from_the_estimator_with_the_default_model_marked() -> None:
    table = gen.cost_table()
    assert "`claude-sonnet-5-5` (default)" in table
    assert "| Film, 1 h 40 min | 1,400 |" in table
    assert gen.cost_table() in README.read_text(encoding="utf-8")


# --- README content (spec section 13, build plan PR-28 acceptance 4) --------------------------

SPEC_13_ITEMS = {
    "hero screenshot": "![Parlarr's movie library](docs/screenshots/library-movies.png)",
    "inline example frame": "(docs/examples/example-inline.png)",
    "column example frame": "(docs/examples/example-column.png)",
    "features": "## Features",
    "quick start: docker run": "docker run -d --name parlarr",
    "quick start: compose": "services:\n  parlarr:",
    "first-run setup": "## First-run setup",
    "reverse proxy": "## Reverse proxy",
    "proxy sends X-Forwarded-For": "proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;",
    "proxy overwrites X-Forwarded-Host (nginx)": "proxy_set_header X-Forwarded-Host $host;",
    "proxy overwrites X-Forwarded-Host (HAProxy)": "set-header X-Forwarded-Host %[req.hdr(host)]",
    "Apache appends X-Forwarded-Host": "Apache `mod_proxy`",
    "Sonarr/Radarr webhook": "/api/v1/webhook/sonarr?apikey=",
    "Bazarr post-processing command": "Custom Post-Processing",
    "media server refresh": "### Jellyfin, Emby and Plex",
    "whisper-server install": "brew install whisper-cpp",
    "model download": "ggml-large-v3-turbo.bin",
    "launchd plist": "<key>ProgramArguments</key>",
    "LAN-only advice": "never forward the port",
    "token advice": "Authorization: Bearer",
    "Anthropic": "**Anthropic**",
    "OpenAI": "https://api.openai.com/v1",
    "OpenRouter": "https://openrouter.ai/api/v1",
    "Ollama": ":11434/v1",
    "cost expectations table": "### Cost expectations",
    "player compatibility": "## Player compatibility",
    "FAQ": "## FAQ",
    "troubleshooting": "## Troubleshooting",
    "contributing": "## Contributing",
    "support: PayPal (#210, #94)": f"[PayPal]({DONATE_URL})",
    "licence": "AGPL-3.0-or-later",
    "acknowledgements: Whisper": "OpenAI Whisper",
    "acknowledgements: *arr community": "The *arr community",
    "backups contain secrets (#96)": "Backups contain your secrets.",
    "Docker Desktop and the local bypass (#122)": "192.168.65.0/24",
    "Bazarr regenerate policy (#121)": "**Bazarr counts as an\nexplicit regenerate**",
    "right-to-left lines (#118)": "read right to left",
    "Mandarin cross-check (#119)": "Unihan",
}


@pytest.mark.parametrize("item", SPEC_13_ITEMS)
def test_readme_contains_every_spec_section_13_item(item: str) -> None:
    assert SPEC_13_ITEMS[item] in README.read_text(encoding="utf-8")


def test_readme_docs_home_and_landing_page_have_no_legal_note_section() -> None:
    """Brief D23 (issue #121): no "Legal note" heading and no link to one, in any letter case. The
    README FAQ and the docs security guide still say where audio and subtitle text go."""
    heading = re.compile(r"^#+\s*legal note|<h[1-6][^>]*>\s*legal note", re.I | re.M)
    for name in ("README.md", "docs/index.md", "website/index.html"):
        text = (REPO / name).read_text(encoding="utf-8")
        assert not heading.search(text), name
        assert "#legal-note" not in text.lower(), name
    faq = " ".join(README.read_text(encoding="utf-8").split())
    assert "**Does my audio leave my network?** Only if you choose a cloud transcription" in faq
    security = " ".join((DOCS / "guides" / "security.md").read_text(encoding="utf-8").split())
    assert "audio and subtitle text go only to the transcription and translation" in security


def test_support_goes_through_paypal_with_a_button_and_a_plain_link() -> None:
    """Issue #94: the support section shows PayPal's Donate button next to a plain text link to
    the same page, so it reads without images. GitHub strips forms, so there is no form and no
    tracking pixel; FUNDING.yml points the repository's Sponsor button at the same page."""
    readme = README.read_text(encoding="utf-8")
    section = readme.split("## Support Parlarr\n", 1)[1].split("\n## ", 1)[0]
    assert len(DONATE_BUTTON.findall(section)) == 1
    assert len(DONATE_BUTTON.findall(readme)) == 1
    assert f"[PayPal]({DONATE_URL})" in section
    assert "<form" not in readme and "pixel" not in readme
    funding = yaml.safe_load((REPO / ".github" / "FUNDING.yml").read_text(encoding="utf-8"))
    assert funding == {"custom": [DONATE_URL]}


def test_readme_top_links_end_with_donate_next_to_website_and_documentation() -> None:
    """Issue #118: GitHub visitors find the Donate link in the README's first line of links."""
    top = README.read_text(encoding="utf-8").split("\n## ", 1)[0]
    links = " ".join(next(p for p in top.split("\n\n") if p.startswith("**Website:**")).split())
    assert links == (
        "**Website:** [parlarr.app](https://parlarr.app) · **Documentation:** "
        f"[parlarr.app/docs](https://parlarr.app/docs/) · **Donate:** [PayPal]({DONATE_URL})"
    )


def test_copyright_notice_and_metadata_name_snow_automation_llc() -> None:
    """Issue #109: one notice in the README licence section, the docs site footer, the landing
    page footer and the app's About card; the company in the package metadata and the image
    labels; and no other spelling of its name in any of these files."""
    holder = "Snow Automation, LLC"
    notice = f"Copyright © 2026 {holder}"
    files = {
        name: (REPO / name).read_text(encoding="utf-8")
        for name in (
            "README.md",
            "mkdocs.yml",
            "website/index.html",
            "frontend/src/i18n/en/system.json",
            "pyproject.toml",
            "frontend/package.json",
            "e2e/package.json",
            "usage/package.json",
            "docker/Dockerfile",
            ".github/workflows/release.yml",
        )
    }
    assert f"## Licence\n\n{notice}.\n" in files["README.md"]
    assert f"copyright: >-\n  {notice}." in files["mkdocs.yml"]
    assert f"<p>{notice}." in files["website/index.html"].split('<footer class="foot">', 1)[1]
    assert json.loads(files["frontend/src/i18n/en/system.json"])["about"]["copyright"] == notice
    assert tomllib.loads(files["pyproject.toml"])["project"]["authors"] == [{"name": holder}]
    for package in ("frontend", "e2e", "usage"):
        assert json.loads(files[f"{package}/package.json"])["author"] == holder
    for name, text in files.items():
        spellings = re.findall(r"snow\W*automation[^\n\"<]{0,6}", text, re.IGNORECASE)
        assert spellings and all(s.startswith(holder) for s in spellings), (name, spellings)


def test_docs_footer_and_readme_acknowledgements_say_parlarr_is_not_affiliated() -> None:
    line = "Parlarr is not affiliated with or endorsed by any app or service named here."
    config = (REPO / "mkdocs.yml").read_text(encoding="utf-8")
    footer = re.search(r"^copyright: >-\n((?:  .*\n)+)", config, re.M)
    assert footer and " ".join(footer[1].split()).endswith(line)
    acknowledgements = README.read_text(encoding="utf-8").split("\n## Acknowledgements\n", 1)[1]
    assert f"\n\n{line}\n" in acknowledgements.split("\n## ", 1)[0]


# sha256 of https://www.gnu.org/licenses/agpl-3.0.txt, which GitHub detects as AGPL-3.0.
AGPL_3_0_SHA256 = "0d96a4ff68ad6d4b6f1f30f713b18d5184912ba8dd389f86aa7710db079abcb0"


def test_licence_is_the_verbatim_agpl_text_and_the_metadata_says_agpl() -> None:
    """Issue #112: LICENSE is the unmodified AGPL-3.0 text and nothing else, and the package
    metadata names AGPL-3.0-or-later (the image label and annotation: tests/release/)."""
    assert hashlib.sha256((REPO / "LICENSE").read_bytes()).hexdigest() == AGPL_3_0_SHA256
    project = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert (project["license"], project["license-files"]) == ("AGPL-3.0-or-later", ["LICENSE"])
    for package in ("frontend", "e2e", "usage"):
        meta = json.loads((REPO / package / "package.json").read_text(encoding="utf-8"))
        assert meta["license"] == "AGPL-3.0-or-later", package


def test_readme_licence_section_explains_agpl_and_grants_the_section_7_permission() -> None:
    """Issue #112: what the AGPL asks of someone who hosts a modified version, and the additional
    permission for the proprietary libraries inside the ctranslate2 wheels, from the licensor."""
    section = README.read_text(encoding="utf-8").split("\n## Licence\n", 1)[1].split("\n## ", 1)[0]
    text = " ".join(section.split())
    assert "(AGPL-3.0-or-later); see [LICENSE](LICENSE)." in text
    assert "over a network, you must offer those people its source code" in text
    assert "**Additional permission under GNU AGPL version 3 section 7.**" in text
    for library in ("Intel Math Kernel Library", "NVIDIA CUDA libraries", "ctranslate2"):
        assert library in text
    assert "Snow Automation, LLC, the licensor of Parlarr, grants you additional permission" in text
    assert "*arr applications" not in text


def test_every_gpl_mention_is_about_the_agpl() -> None:
    """Issue #112: every line that mentions the GPL is about the AGPL. Lockfiles (the licences of
    dependencies), images and fonts are skipped."""
    mention, agpl = re.compile(r"\bGPL\b|GPL-3", re.I), re.compile(r"AGPL|Affero GPL", re.I)
    left = []
    for name in sorted(committed()):
        path = REPO / name
        if not name or name.endswith((".lock", "-lock.yaml")) or not path.is_file():
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        left += [
            f"{name}:{n}"
            for n, line in enumerate(lines, 1)
            if mention.search(line) and not agpl.search(line)
        ]
    assert left == []


def test_lesson9_readme_says_metal_whisper_runs_only_natively_on_macos() -> None:
    """Spec section 1 lesson 9: remote transcription is first-class because Metal Whisper cannot
    run inside Docker."""
    text = README.read_text(encoding="utf-8")
    assert "runs only natively on macOS, never inside Docker" in text


# --- docs site pages ---------------------------------------------------------------------------

SNIPPET = re.compile(r'^--8<-- "README\.md:([a-z-]+)"$', re.M)


def test_every_included_readme_section_exists_once() -> None:
    readme = README.read_text(encoding="utf-8")
    included = {m for page in DOCS.rglob("*.md") for m in SNIPPET.findall(page.read_text())}
    assert len(included) >= 12
    for name in included:
        assert readme.count(f"<!-- --8<-- [start:{name}] -->") == 1, name
        assert readme.count(f"<!-- --8<-- [end:{name}] -->") == 1, name


def test_readme_sections_shared_with_the_site_use_only_absolute_links() -> None:
    """Relative links resolve differently on GitHub and on the site, so shared text avoids them."""
    readme = README.read_text(encoding="utf-8")
    for body in re.findall(r"\[start:[a-z-]+\] -->(.*?)<!-- --8<-- \[end:", readme, flags=re.S):
        for target in re.findall(r"\]\(([^)]+)\)", body):
            assert target.startswith("https://"), target


def test_site_logo_is_the_small_brand_mark() -> None:
    """The header logo (about 24 px) and the favicon use the brand's 16 to 32 px variant."""
    logo = (DOCS / "assets" / "parlarr-mark-small.svg").read_bytes()
    assert logo == (REPO / "assets" / "brand" / "parlarr-mark-small.svg").read_bytes()
    config = (REPO / "mkdocs.yml").read_text(encoding="utf-8")
    assert "logo: assets/parlarr-mark-small.svg" in config
    assert "favicon: assets/parlarr-mark-small.svg" in config


def test_site_palette_uses_the_app_accent() -> None:
    """Stock amber failed WCAG contrast for the active link and focus outline (review of PR-28);
    the site uses the app's parlarr accent tokens (03-ui section 9.2) instead."""
    config = (REPO / "mkdocs.yml").read_text(encoding="utf-8")
    assert "amber" not in config and "indigo" not in config
    css = (DOCS / "assets" / "extra.css").read_text(encoding="utf-8").lower()
    for scheme, colour in (("default", "#0b6f7c"), ("slate", "#4cc3d1")):
        block = css.split(f'[data-md-color-scheme="{scheme}"]', 1)[1].split("}", 1)[0]
        for var in ("--md-accent-fg-color", "--md-typeset-a-color"):
            assert f"{var}: {colour};" in block, (scheme, var)


# --- links and images (build plan PR-28 acceptance 2) ------------------------------------------

LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
HTML_SRC = re.compile(r"""(?:src|srcset)="([^"]+)\"""")


@cache
def committed() -> frozenset[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=REPO, capture_output=True, text=True, check=True
    ).stdout
    return frozenset(out.split("\0"))


def _targets(path: Path) -> list[str]:
    text = re.sub(r"```.*?```", "", path.read_text(encoding="utf-8"), flags=re.S)
    return LINK.findall(text) + HTML_SRC.findall(text)


def _resolve(page: Path, target: str) -> str | None:
    """Repository path a link points at, or None for links to other sites and anchors."""
    for prefix in (RAW_MAIN, BLOB_MAIN, TREE_MAIN):
        if target.startswith(prefix):
            return target.removeprefix(prefix).split("#")[0]
    if re.match(r"^[a-z]+:", target) or target.startswith("#"):
        return None
    if page.is_relative_to(DOCS) and target.startswith("/img/"):
        # the site's images (the scene frames), which the site serves from website/img/
        return "website" + target.split("#")[0]
    local = (page.parent / target.split("#")[0]).resolve()
    return local.relative_to(REPO).as_posix()


def _pages() -> list[Path]:
    skip = {"design", "milestones"}
    pages = [p for p in DOCS.rglob("*.md") if not skip & set(p.relative_to(DOCS).parts)]
    return [README, REPO / "CONTRIBUTING.md", REPO / "SECURITY.md", *pages]


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_readme_and_index_images_resolve_to_committed_files() -> None:
    images = 0
    for page in (README, DOCS / "index.md"):
        # PayPal's Donate button is the one allowed remote image (see DONATE_BUTTON).
        text = DONATE_BUTTON.sub("", page.read_text(encoding="utf-8"), count=1)
        targets = re.findall(r"!\[[^\]]*\]\(([^)\s]+)\)", text) + HTML_SRC.findall(text)
        for target in targets:
            path = _resolve(page, target)
            assert path in committed(), f"{page.name}: {target} is not a committed file"
            images += 1
    assert images >= 10


def test_repository_links_to_main_are_checked_as_local_paths() -> None:
    """The README sections shared with the site link to github.com/.../blob|tree/main/ (absolute,
    so they work in both places); the link check must still resolve them to repository paths."""
    assert _resolve(README, BLOB_MAIN + "SECURITY.md#reporting") == "SECURITY.md"
    assert _resolve(README, TREE_MAIN + "docs/examples") == "docs/examples"
    assert _resolve(README, "https://github.com/signal15/parlarr/issues") is None


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_local_links_resolve() -> None:
    """Link check for local paths: every relative link of the README, the community files and the
    docs pages points at a file or folder that exists."""
    broken = []
    for page in _pages():
        for target in _targets(page):
            path = _resolve(page, target)
            if path is not None and not (REPO / path).exists():
                broken.append(f"{page.relative_to(REPO)}: {target}")
    assert not broken


# --- example frames (build plan PR-28 acceptance 3) --------------------------------------------


# Every committed example frame and its expected height: the Arabic frame has a fourth line
# (the transliteration), so it gets the taller crop of render_examples.py.
FRAME_HEIGHTS = {
    "inline": examples.STRIP_HEIGHT,
    "column": examples.STRIP_HEIGHT,
    "column-ar": examples.STRIP_HEIGHT_4,
}


def _png_size(png: Path) -> tuple[int, int]:
    data = png.read_bytes()
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    return int.from_bytes(data[16:20]), int.from_bytes(data[20:24])


def test_example_frames_exist_for_both_layouts_and_match_the_script() -> None:
    assert set(FRAME_HEIGHTS) == set(examples.scripts())
    for layout, height in FRAME_HEIGHTS.items():
        png = DOCS / "examples" / f"example-{layout}.png"
        assert _png_size(png) == (examples.STRIP_WIDTH, height)
    assert examples.main(["--check"]) == 0


def _text_touches_the_border(png: Path) -> bool:
    """Whether any border pixel differs from the corner (the background): text cut by the crop."""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(png), "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True,
        check=True,
    ).stdout
    w, h = _png_size(png)
    rows = [raw[y * w : (y + 1) * w] for y in range(h)]
    border = rows[0] + rows[-1] + bytes(r[0] for r in rows) + bytes(r[-1] for r in rows)
    return any(abs(px - rows[0][0]) > 8 for px in border)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
def test_example_frames_are_cropped_to_the_text_without_cutting_it() -> None:
    """The frames keep only the text and a margin, so the gloss stays legible at phone width
    (review of PR-28), and the crop never cuts a line."""
    assert examples.STRIP_WIDTH <= 1280
    for layout in FRAME_HEIGHTS:
        assert not _text_touches_the_border(DOCS / "examples" / f"example-{layout}.png")


def test_example_check_reports_a_changed_script(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert examples.main(["--ass-only", "--out", str(tmp_path)]) == 0
    assert examples.main(["--check", "--out", str(tmp_path)]) == 0
    (tmp_path / "example-column.ass").write_text("changed", encoding="utf-8")
    assert examples.main(["--check", "--out", str(tmp_path)]) == 1
    assert "example-column.ass" in capsys.readouterr().err


def test_example_cue_aligns_every_gloss_to_a_source_token() -> None:
    cue = examples.CUE
    assert {pair.token for pair in cue.lit} <= set(range(len(cue.tokens)))
    scripts = examples.scripts()
    assert "it is" in scripts["column"]  # one-to-many gloss under one column
    assert r"\pos(" in scripts["column"] and r"\pos(" not in scripts["inline"]


@pytest.mark.libass
def test_example_frames_render_with_libass(tmp_path: Path) -> None:
    assert examples.main(["--out", str(tmp_path)]) == 0
    for layout, height in FRAME_HEIGHTS.items():
        assert _png_size(tmp_path / f"example-{layout}.png") == (examples.STRIP_WIDTH, height)
        assert not _text_touches_the_border(tmp_path / f"example-{layout}.png")


# --- docs.yml ----------------------------------------------------------------------------------

WORKFLOW = REPO / ".github" / "workflows" / "docs.yml"


@cache
def workflow() -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return loaded


def test_docs_workflow_builds_strictly_and_checks_generated_files_on_pull_requests() -> None:
    doc = workflow()
    triggers = doc.get("on") or doc[True]  # PyYAML reads the key `on` as True
    assert set(triggers["pull_request"]["branches"]) == {"staging", "main"}
    runs = [step.get("run", "") for step in doc["jobs"]["docs-build"]["steps"]]
    assert "uv run --locked python scripts/gen_docs_reference.py --check" in runs
    assert "uv run --locked python scripts/render_examples.py --check" in runs
    assert "uv run --locked --group docs zensical build --strict" in runs


def test_docs_workflow_builds_checks_and_validates_the_website_on_pull_requests() -> None:
    """Issue #93: the combined site (landing page at /, docs under /docs/), its checks and an
    offline dry run of the Wrangler configuration, in that order, after the docs build."""
    runs = [step.get("run", "") for step in workflow()["jobs"]["docs-build"]["steps"]]
    order = [
        "uv run --locked --group docs zensical build --strict",
        "uv run --locked python scripts/build_site.py",
        "uv run --locked python scripts/check_site.py",
    ]
    assert [runs.index(run) for run in order] == sorted(runs.index(run) for run in order)
    dry_run = [run for run in runs if "wrangler@" in run]
    assert len(dry_run) == 1 and re.fullmatch(
        r"npx --yes wrangler@\d+\.\d+\.\d+ deploy --dry-run", dry_run[0]
    )
    assert runs.index(dry_run[0]) > runs.index(order[-1])


def test_docs_workflow_only_builds_and_publishes_nothing() -> None:
    """Publishing lives only in release.yml behind PUBLISH_ENABLED (D17, CQ-84); the one
    Wrangler call is the offline dry run, with no Cloudflare secret."""
    doc = workflow()
    assert list(doc["jobs"]) == ["docs-build"]
    assert doc["permissions"] == {"contents": "read"}
    assert "permissions" not in doc["jobs"]["docs-build"]
    text = re.sub(r"wrangler@[\d.]+ deploy --dry-run", "", WORKFLOW.read_text(encoding="utf-8"))
    for word in ("pages", "deploy", "secrets.", "environment:", "CLOUDFLARE_"):
        assert word not in text


def test_docs_workflow_pins_actions_and_bounds_jobs() -> None:
    fork_safe = "github.event.pull_request.head.repo.full_name == github.repository"
    for job in workflow()["jobs"].values():
        assert job["timeout-minutes"] <= 15
        assert fork_safe in job["runs-on"]
        for step in job["steps"]:
            if "uses" in step:
                assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", step["uses"]), step["uses"]


def test_security_policy_matches_the_readme_proxy_guidance() -> None:
    """The README tells nginx users to append X-Forwarded-For; the policy must not call that
    unsupported (only a passed-through host header is out of scope)."""
    text = " ".join((REPO / "SECURITY.md").read_text(encoding="utf-8").split())
    assert "must send `X-Forwarded-For`" in text
    assert "appending to a client's `X-Forwarded-For` is supported" in text
    assert "must overwrite them" not in text


def test_privacy_page_names_the_contact_the_retention_and_the_ping_fields() -> None:
    """Issue #126: the privacy page gives the one published contact address, the collector's
    13-month retention, and the same ping fields as the security guide and the app's ping.
    Issue #135: it says that GitHub sees the IP address of the update check and offers no
    per-installation deletion."""
    page = (DOCS / "privacy.md").read_text(encoding="utf-8")
    text = " ".join(page.split())
    assert "GitHub sees the connection's IP address, as with any request." in text
    assert "Deleting the records" not in page and "docker exec" not in page
    assert re.search(r"^Last updated: \d{1,2} [A-Z][a-z]+ \d{4}$", page, re.M)
    assert set(re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", page)) == {"privacy@parlarr.app"}
    assert "deletes records after 13 months" in page
    field = re.compile(r"^\| `(\w+)` \|", re.M)
    security = (DOCS / "guides" / "security.md").read_text(encoding="utf-8")
    assert field.findall(page) == field.findall(security)
    assert set(field.findall(page)) == set(ping_body("0b8f2c4e-3a51-4f7d-9c2e-6d1a7e5b9f30"))
