# Parlarr: notes for coding agents

Parlarr is a self-hosted, *arr-style web app that generates colour-coded language-learning
subtitles (.ass) for a Sonarr/Radarr library. Python 3.14 FastAPI backend, React + TypeScript +
Vite + Mantine frontend, SQLite (default) or PostgreSQL, one Docker image. Licence AGPL-3.0-or-later.

## Read first

- `docs/design/00-brief.md`: binding decisions (D1-D21), shared contracts, conventions. It wins
  over everything else; then `docs/design/spec.md`, then `docs/design/01..05-*.md`, then
  `docs/milestones/build-plan.md` (PR-by-PR scope, owned paths, acceptance criteria).
- If code and docs disagree, follow the docs. If the docs are ambiguous, pick the option most
  consistent with them and record it under "Decisions" in the PR body. Do not stop to ask.

## Commands

| Command | What it does |
|---|---|
| `make install` | `uv sync --locked` (runtime + dev group) |
| `make lint` | `ruff check .` and `ruff format --check .` |
| `make format` | `ruff format .` and `ruff check --fix .` |
| `make typecheck` | `mypy` (strict, `backend/parlarr`) |
| `make test` | `pytest --cov` (coverage of `backend/parlarr`, fails under 85 %) |
| `make media-check` | `scripts/check_no_media.py` (brief D18) |
| `make check` | everything CI runs; must pass before every push |

Run one test file while iterating: `uv run pytest tests/core/test_http.py -q`.
Tooling: uv only (`uv add`, `uv run`; never `pip install`, never global installs); frontend uses
plain `pnpm`; Node version is pinned in `.node-version`, Python in `.python-version`.

## Layout

```
backend/parlarr/      Python package (console script: parlarr = parlarr.__main__:main)
  __init__.py         APP_NAME and __version__: the only place the product name lives
  __main__.py         CLI: parlarr --version, parlarr serve [--host --port] (PARLARR_PORT, 9797)
  api/                FastAPI app factory (api/app.py: create_app) and routers
  core/               shared utilities, no dependencies on other packages (see below)
  db/ jobs/ settings/ integrations/ library/ sources/
  transcribe/ translate/ transliterate/ pipeline/ renderer/
tests/                pytest; tests/core/ mirrors backend/parlarr/core/; tests/mocks/ for
                      ASGI mock servers; tests/fixtures/ for synthetic fixtures
frontend/ e2e/ docker/ docs/ scripts/ assets/brand/
.github/workflows/    one workflow per area (backend.yml, frontend.yml, ...)
```

## Shared core (`parlarr.core`, brief sections 2 and 3)

- `models`: pipeline contracts (`Word`, `TranscriptSegment`, `Transcript`, `SourceCue`,
  `LitPair`, `Cue`, `CueFlag`). camelCase JSON, snake_case Python, integer milliseconds.
  `CamelModel` is the base for other API models.
- `languages`: `Language`, `get_language()`, `all_languages()`.
- `scripts`: `Script`, `script_of`, `dominant_script`, `split_by_script`, `is_rtl`,
  `needs_transliteration`.
- `paths`: `PathMapping`, `map_to_local`, `map_to_remote`, `resolve_within`,
  `PathNotAllowedError`. Every incoming path goes through `resolve_within`.
- `http`: `OutboundPolicy`, `validate_url`, `create_client`, `BlockedDestinationError`.
  **All outbound HTTP uses `create_client`** (SSRF guard, IP pinning, mandatory timeouts). It
  returns an `httpx2.AsyncClient` (httpx2 is the maintained httpx continuation the Anthropic SDK
  requires). Unit tests fake HTTP with `httpx2.MockTransport`.
- `redact`: `register_secret`, `redact`, `RedactingFilter`. Register every secret you load.
- `ffmpeg`: `run` (argument list, never a shell, mandatory timeout), `probe`, `capabilities`.

## Conventions

- Implement the full scope of your build-plan entry; keep the code lean (stdlib first, no
  speculative abstractions). Stay inside your owned paths.
- Python: ruff (lint + format, line length 100), mypy strict, pytest with the anyio plugin
  (`pytestmark = pytest.mark.anyio`). Tests live with the change. Test at the layer users
  reach (HTTP endpoints, CLI, UI), not only helpers. Every route gets an auth test (no key ->
  401). Each spec section 1 lesson your PR touches becomes a named test (`test_lessonN_...`).
- Markers: `libass` (skips when ffmpeg lacks libass, as Homebrew's does), `slow`, `postgres`,
  `integration`, `e2e`.
- Tests never bind fixed ports (use port 0) and remove any Docker resources they create.
- Logs and API errors never contain secrets or other users' media paths.
- Commits: conventional prefix + issue, e.g. `feat: add track-quality gate (#7)`, ending with
  `Co-Authored-By: Claude <model> <noreply@anthropic.com>`. Small, atomic commits.
- Branches: `feature/<issue#>-<slug>` from `origin/staging`. Never force-push or rebase pushed
  commits; update with `git merge origin/staging`.
- PRs: `--base staging`. Body sections: Summary, Changes, Tests (commands and results),
  Decisions, New dependencies, then `Closes #<issue>` and the Claude Code footer.

## Dependency policy (brief D19)

Prefer the standard library and dependencies already in `pyproject.toml`. Any new package,
Docker image or GitHub Action must be well respected and actively maintained: established
maintainer or organization, broad adoption, a release within the last 12 months, not archived
or deprecated, no unpatched advisories, licence compatible with AGPL-3.0. List each new one with
that evidence in the PR body. Heavy optional features go in extras (`postgres`,
`local-whisper`, `translit`). Actions are pinned to full commit SHAs with a version comment.

## Copyright (brief D18)

No copyrighted media, posters, frames or film-derived subtitle text anywhere in the repo:
code, tests, fixtures, golden files, docs or screenshots. Fixtures are synthetic (ffmpeg
`lavfi` test patterns, invented titles and dialogue). The prototype material next to the
checkout is reference only. `scripts/check_no_media.py` (CI) rejects video/audio files anywhere
and subtitle files outside `tests/fixtures/` and `docs/examples/`.

One narrow exception, on the website, its docs pages and the README: frames from works that are
verifiably in the public domain or licensed for commercial reuse and adaptation (CC0 or CC BY;
CC BY-SA only if the frame itself is released under CC BY-SA) may live in `website/img/frames/`,
the only place they are stored (the docs pages and the README show them from there). Each is
recorded in the rights file `website/img/frames/CREDITS.md` and credited next to the image
wherever it is shown (title, author, licence linked to its deed, source page, "subtitles added
by Parlarr"); `check_no_media.py` fails on a frame without a complete entry and on an entry that
names a missing file. Such a frame may show the subtitles Parlarr burned into it, and its alt
text may quote them. Those works' titles and authors appear only in their credits, captions, alt
text and the rights file. Everything else stays: no other copyrighted media, posters or frames,
no subtitle files from films or series, and no film-derived text anywhere else.
