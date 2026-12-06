# Parlarr — build plan

Status: binding for every PR (precedence: `docs/design/00-brief.md` > `spec.md` > `01..05-*.md` > this file).
Amended 2026-12-01 (owner decision, issue #209, brief D17): the image is published only to GHCR; every Docker Hub item in this plan (PR-27, the brand and README entries, the coverage tables) is historical.
Owner: PR-00 (#1). This file expands the orchestrator's PR skeleton. Ids, issue numbers and titles are the skeleton's. Dependencies are the skeleton's plus the proposals of §6 that the orchestrator accepted (P1, P2, P4: extra deps; P3: an endpoint moved to PR-16); they are applied throughout this file.

Names used below (modules, tables, endpoints, events, settings fields, stage ids, error codes) are the ones in `01-architecture.md` (abbreviated **A§**) and `02-contracts.md` (**C§**). Spec sections are **S§**, brief decisions are **D1..D21**, architecture decisions are **D-A1..D-A15**. Where this plan and those documents disagree, the documents win; record the difference under "Decisions" in the PR body.

---

## 1. Conventions

### 1.1 Ids, issues, branches, commits

- PR id `PR-NN`; issue `#(NN+1)`; issues #1..#29 exist before work starts; pull requests get numbers from #30 up.
- Branch `feature/<issue>-<slug>` from `origin/staging` (the exact names are in each entry). Never reuse a branch name.
- Update a branch only with `git merge origin/staging`. Never rebase pushed commits and never force-push.
- Commits: conventional prefix + issue reference, e.g. `feat: add track-quality gate (#7)`, ending with `Co-Authored-By: Claude <model> <noreply@anthropic.com>`.
- PR: `--base staging`; title = the entry title; body sections: Summary, Scope checklist (copied from the entry, every item ticked or explained), Decisions, New dependencies (D19 evidence per package, image or action), Test evidence (the `make check` result), and at the end `Closes #<issue>` and `🤖 Generated with [Claude Code](https://claude.com/claude-code)`.
- Squash merge only, done by the orchestrator. Builders never run `gh pr merge`.

### 1.2 Dependencies and waves

- "Deps" = PRs that must be **merged into staging** before this PR starts. The orchestrator starts a PR as soon as its deps are merged (about 5 in flight).
- Waves are a guide only (§2.2 lists the levels of the graph).
- A PR may rely only on code that is on `origin/staging` when it starts, plus later merges it pulls in. Interfaces from PRs that are not deps are reached only through the documented mechanisms: the event bus, discovery conventions (A§1.2), lazy imports where this plan says so, and API contracts mocked in tests.

### 1.3 Ownership and the add-only rule

- Each entry lists **owned paths** (globs). Only the owner creates or restructures an owned file. Another PR may edit an owned file only where its entry lists that file under "Edits" **and** the owner is merged (a dep, direct or transitive), or the file is add-only.
- PRs that can run at the same time never own or edit the same file, except the add-only shared files below.
- **Add-only shared files**: anyone may add lines; nobody removes, reorders or rewrites existing lines; conflicts are resolved by keeping both sides.

| File | What PRs add | Conflict rule |
|---|---|---|
| `pyproject.toml` | dependencies, extras members, tool config keys; the pytest and coverage blocks already equal `04-testing.md` §4; PR-03 deletes the `[tool.ruff]` `extend-exclude` list (`04-testing.md` §5.1) | keep both; then regenerate `uv.lock` |
| `uv.lock` | (generated) | never hand-merge: take `origin/staging`'s file, run `uv lock`, commit |
| `frontend/package.json` | dependencies, scripts | keep both; then regenerate the lock |
| `frontend/pnpm-lock.yaml` | (generated) | never hand-merge: take staging's file, run `pnpm install`, commit |
| `frontend/src/api/schema.d.ts` | (generated from `parlarr openapi`) | never hand-merge: regenerate with `make types` |
| `e2e/package.json` | dependencies, scripts | keep both; then regenerate the lock |
| `e2e/pnpm-lock.yaml` | (generated) | never hand-merge: take staging's file, run `pnpm --dir e2e install`, commit |
| `backend/parlarr/api/lifespan.py` | one registration line per owner (A§2.1 steps 2, 9, 11, 12) | keep both lines in A§2.1 order |
| `backend/parlarr/api/testers.py` | tester registrations | keep both |
| `backend/parlarr/cli.py` | two lines per subcommand (A§1.2) | keep both |
| `backend/parlarr/pipeline/stages/__init__.py` | one `STAGES` entry (PR-18 `FUSE`, PR-22 `TRANSLITERATE`) | keep both |
| `backend/parlarr/library/jobs.py` | registration lines (PR-16, PR-17) | keep both |
| `backend/parlarr/settings/sections/__init__.py` | nothing (empty file; identical copies merge cleanly) | — |
| `backend/parlarr/core/health.py` | nothing (verbatim content of C§1.4) | identical copies merge cleanly |
| `.github/workflows/backend.yml` | apt packages, service containers, steps | keep both |
| `tests/conftest.py`, `tests/helpers.py`, `tests/corpus.py`, `tests/test_corpus.py`, `tests/synth/timeline.py`, `tests/mocks/base.py`, `tests/mocks/server.py` (the aligned files of `04-testing.md` §5.1) | nothing. PR-03 alone replaces the staging copies with the verbatim blocks. Area fixtures go in each owner's `tests/plugins/<area>.py` | before PR-03 merges, take staging's copy; after it merges, take the block from `04-testing.md` |
| `tests/fixtures/corpus/*.json`, `tests/mocks/__init__.py` | nothing (verbatim content of `04-testing.md` Appendix A; `tests/mocks/__init__.py` is empty). The other shared test files follow the row above and `04-testing.md` §5.1 | identical copies merge cleanly |
| `Makefile` | targets and `check` prerequisites (PR-04 frontend targets, later PRs as needed) | keep both |

- Discovery instead of registries wherever possible: ORM models (`db/models/<area>.py`), settings sections (`settings/sections/<name>.py`), API routers (`api/routes/<area>.py`), and on the frontend (`03-ui.md` §1, all via `import.meta.glob`): routes `frontend/src/features/*/routes.tsx`, WebSocket handlers `features/*/events.ts`, settings widgets `features/settings/widgets/<x-widget>.tsx`, settings tab extensions `features/settings/tabs/<tab>.tsx`, i18n namespaces `frontend/src/i18n/en/<namespace>.json`, Playwright mock handlers `e2e/mocks/handlers/<area>.ts`. Frontend PRs therefore add files and never edit a shared list.
- Frontend layout and test layout are defined by `03-ui.md` §1 and §13; the frontend paths below follow it, and `03-ui.md` wins if they differ. `e2e/` is its own pnpm package (PR-04) holding Playwright; screen specs use `e2e/playwright.config.ts` (PR-04), demo flows use `e2e/flows.config.ts` (PR-26) (`03-ui.md` D-U12).
- API request/response models live in the route module that uses them (`api/routes/<area>.py`); only models shared by several areas (`Page[T]`, `ErrorResponse`) live in `api/models.py` (PR-03). This resolves the "api/models.py per area module" wording of C§13.2. Exception: `CueUpdate` lives in `pipeline/models.py` (PR-19) because `pipeline.cuestore.update_cue` takes it (layer rule A§1.1).

### 1.4 Database migrations

- Schema-changing PRs: PR-03 (`pr03_core`), PR-09 (`pr09_jobs`), PR-10 (`pr10_pipeline`), PR-12 (`pr12_library`), PR-17 (`pr17_rules`). Exactly **one** Alembic revision per such PR: `backend/parlarr/db/migrations/versions/prNN_<slug>.py`, `revision = "prNN_<slug>"`, linear history (A§3.2).
- `down_revision` = the head on `origin/staging`. If two PRs race to the same parent, the second to merge re-points its `down_revision` during merge prep (`git merge origin/staging`, edit, `make check`). Never a merge revision.
- Every revision has a working `downgrade()`; `tests/db/test_migrations.py` (PR-03) covers single head and upgrade → downgrade → upgrade on SQLite and PostgreSQL. A PR not listed above that finds it needs a schema change adds one revision with the same rules and records it under Decisions.

### 1.5 Quality gates that apply to every PR

- `make check` green (ruff, ruff format --check, mypy strict, pytest with coverage ≥ 85 % on new backend code, `scripts/check_no_media.py`; frontend: ESLint, `tsc --noEmit`, Vitest, Playwright screenshot specs).
- `tests/test_import_layers.py` (PR-03) stays green (A§1.1).
- Every new route has an auth test (no key → 401; setup routes per C§13.1 auth column) and is driven over HTTP, not only through helpers (brief §4).
- Every spec S§1 lesson that touches the PR is a named test `test_lesson<N>_<slug>` (backend) or a Vitest/Playwright test whose name starts with `lesson<N>:`, unless `04-testing.md` defines another naming scheme. The entries list the required ones.
- D18: only synthetic or invented fixtures. Tests that need libass skip when `ffmpeg.capabilities().has_libass` is false (they run in CI and in the image).
- No fixed host ports (port 0); Docker resources get unique names and are removed.
- Screens: every UI PR adds Playwright screenshot specs (desktop 1440×900 and 390 px, dark and light) for its pages using the PR-04 harness, keys every visible string (i18n), and meets `03-ui.md` and the UX checklist in `05-review-checklists.md`.

### 1.6 How to read an entry

| Field | Meaning |
|---|---|
| Id / issue / branch | fixed identifiers |
| Deps | must be merged before start |
| Owned paths | files this PR creates and owns (globs, relative to the repo root; `bp/` = `backend/parlarr/`) |
| Edits | files owned by an earlier PR that this PR changes (and how) |
| Scope | required work, each bullet mapped to spec/brief/architecture sections; all items are required |
| Provides | what later PRs rely on (tables, endpoints, events, settings, modules, components) |
| Consumes | what it uses from earlier PRs |
| Acceptance | numbered, testable criteria; reviewers check each one |
| Required tests | tests that must exist (names are indicative except `test_lesson*`) |
| UX review | whether the UX reviewer must approve |

---

## 2. Dependency graph

### 2.1 Edges (PR → deps; "unblocks" = direct dependants)

- PR-00 → none; unblocks 03, 04, 05, 06, 07, 08
- PR-01 → none; unblocks 03, 04, 05, 06, 07, 08
- PR-02 → none; unblocks 04
- PR-03 → 00, 01; unblocks 09, 10, 12, 14, 15, 25
- PR-04 → 00, 01, 02; unblocks 11, 14, 15, 16, 17, 25
- PR-05 → 00, 01; unblocks 10, 20
- PR-06 → 00, 01; unblocks 10
- PR-07 → 00, 01; unblocks 10, 25
- PR-08 → 00, 01; unblocks 10
- PR-09 → 03; unblocks 10, 11, 12, 15
- PR-10 → 03, 05, 06, 07, 08, 09; unblocks 13, 16, 17, 21, 22, 24
- PR-11 → 04, 09; unblocks 26
- PR-12 → 03, 09; unblocks 13, 16, 17, 24
- PR-13 → 10, 12; unblocks 18
- PR-14 → 03, 04; unblocks 18, 21, 23, 24
- PR-15 → 03, 04, 09; unblocks 26
- PR-16 → 04, 10, 12; unblocks 18, 19
- PR-17 → 04, 10, 12; unblocks 26
- PR-18 → 13, 14, 16; unblocks 26
- PR-19 → 16; unblocks 26
- PR-20 → 05; unblocks 21
- PR-21 → 10, 14, 20; unblocks 26
- PR-22 → 10; unblocks 23
- PR-23 → 14, 22; unblocks 26, 28
- PR-24 → 10, 12, 14; unblocks 26
- PR-25 → 03, 04, 07; unblocks 26, 27
- PR-26 → 11, 15, 17, 18, 19, 21, 23, 24, 25; unblocks 28
- PR-27 → 25; unblocks 28
- PR-28 → 23, 26, 27; unblocks none

### 2.2 Levels (earliest possible start)

| Level | PRs |
|---|---|
| 0 | 00, 01, 02 |
| 1 | 03, 04, 05, 06, 07, 08 |
| 2 | 09, 14, 20, 25 |
| 3 | 10, 11, 12, 15, 27 |
| 4 | 13, 16, 17, 21, 22, 24 |
| 5 | 18, 19, 23 |
| 6 | 26 |
| 7 | 28 |

Critical path: 01 → 03 → 09 → 10 → 13 → 18 → 26 → 28 (PR-10 is the largest PR; start it the moment 05–09 are merged).

### 2.3 Soft dependencies (not deps; the feature degrades until the other PR merges)

The former ordering constraints (PR-18 after PR-16, PR-21 after PR-10) are now deps (P1, P2). These UI features call a route of a PR that is not a dep and hide themselves while it answers 404 (`03-ui.md` §1 "Later-PR endpoints"):

- PR-04 sidebar Status badge → `GET /api/v1/system/health` (PR-15).
- PR-15 health refresher → `HEALTH_SOURCES` in `api/testers.py` (C§10). PR-03 creates the dict (keyed by source label) and registers the untrusted-proxy source under `auth`. PR-12 adds `connection_health` under `connections` in an add-only edit. The refresher runs whatever the dict holds, so without PR-12 the connection checks are absent.
- PR-14 `learning-languages` widget scheme picker → `GET /api/v1/transliteration/schemes` (PR-22).
- PR-16 generate dialog estimate and title-detail Cost card estimate → `POST /api/v1/estimate` (PR-17).
- PR-14 Connect tab Bazarr "Post-processing command" block → `GET /api/v1/integrations/bazarr/command` (PR-13), built against the C§15.2 `BazarrCommandInfo` contract.

---

## 3. PR entries

### PR-00 — docs: design package and build plan

- **Issue** #1 · **Branch** `feature/1-design-docs` · **Deps** none · **UX review** no
- **Owned paths**: `docs/design/00-brief.md`, `docs/design/spec.md`, `docs/design/01-architecture.md`, `docs/design/02-contracts.md`, `docs/design/03-ui.md`, `docs/design/04-testing.md`, `docs/design/05-review-checklists.md`, `docs/milestones/build-plan.md`
- **Scope**
  - `00-brief.md` byte-for-byte copy of the orchestrator brief (D1–D21, shared contracts, conventions).
  - `spec.md` = `BUILD_SPEC.md` with the working name replaced (D1) and a precedence note.
  - `01-architecture.md`: module map and import layers, process model, schema, job model, settings sections, secrets, paths, logging, API conventions, security (D-A1..D-A23).
  - `02-contracts.md`: signatures, payloads, events, endpoint table, WebSocket, webhooks, CLI.
  - `03-ui.md`: navigation, page layouts, components, states, i18n keys, accessibility rules, screenshot list.
  - `04-testing.md`: test layers, fixtures and mock servers, synthetic media, golden files, reference material, CI matrix.
  - `05-review-checklists.md`: code, security, UX, dependency (D19) and copyright (D18) checklists.
  - This build plan.
- **Provides**: every binding name used by PR-01..PR-28.
- **Consumes**: the orchestrator brief, the skeleton, the prototype (read only).
- **Acceptance**
  1. All eight files exist on the branch; `00-brief.md` is identical to the orchestrator's brief (`cmp`), including its amendments (httpx2, faster-whisper exception).
  2. Every spec section, spec bullet and Definition-of-done item maps to at least one PR in §4 of this file.
  3. No film-derived text, frames or media anywhere in `docs/`.
  4. Ids, issues and titles match the skeleton; deps are the skeleton's plus the accepted proposals P1, P2, P4 (§6); branches follow `feature/<issue>-<slug>` (PR-01 and PR-02 list the branches they merged from).
- **Required tests**: none (docs only); `scripts/check_no_media.py` once PR-01 exists.

---

### PR-01 — chore: repository scaffold, shared core utilities and backend CI

- **Issue** #2 · **Branch** `feature/2-scaffold-core` · **Deps** none · **UX review** no
- **Status**: merged as #31. Differences from this entry that later PRs absorb: the argparse parser lives in `bp/__main__.py` and there is no `bp/cli.py` (PR-03 creates it, A§1); CLI and `/ping` tests are in `tests/test_entrypoints.py`; the Makefile has `install`, `lint`, `format`, `typecheck`, `test`, `media-check`, `check` (PR-03 adds `test-unit`, `golden`; PR-04 adds `types` and the frontend targets); `tests/conftest.py` differed from `04-testing.md` §5.1 (PR-05 brought the §4 configuration and an earlier draft of the root test files; PR-03 aligns them, `04-testing.md` §5.1); `anthropic`, `fonttools`, `pysubs2`, `python-multipart` and the `local-whisper` extra (faster-whisper, D19 exception) are already dependencies.
- **Owned paths**
  - `pyproject.toml`, `uv.lock`, `Makefile`, `.gitignore`, `.editorconfig`, `.python-version` (3.14), `.node-version` (24.14.1), `LICENSE` (AGPL-3.0 text), `README.md` (stub), `CLAUDE.md`
  - `bp/__init__.py` (`APP_NAME = "Parlarr"`, `__version__`), `bp/__main__.py`
  - `bp/{api,core,db,jobs,settings,integrations,library,sources,transcribe,translate,transliterate,pipeline,renderer}/__init__.py` (empty)
  - `bp/core/{models,languages,scripts,paths,http,redact,ffmpeg}.py`, `bp/api/app.py` (minimal; PR-03 replaces it)
  - `tests/conftest.py`, `tests/core/test_{models,languages,scripts,paths,http,redact,ffmpeg}.py`, `tests/test_entrypoints.py`
  - `scripts/check_no_media.py`, `tests/scripts/test_check_no_media.py`
  - `.github/workflows/backend.yml`
- **Scope**
  - uv project (D4): package source in `backend/parlarr`, Python 3.14 (D3), core dependencies used by every layer (FastAPI, Uvicorn, Pydantic v2, httpx2, SQLAlchemy 2 async, Alembic, aiosqlite, anyio, pysubs2), extra `postgres` (asyncpg), dev group (ruff, mypy, pytest, anyio plugin, pytest-cov). Extras `local-whisper` and `translit` are added by PR-07 and PR-22/23 (add-only).
  - ruff (lint + format), mypy strict on `backend/parlarr`, pytest config (anyio, coverage), `Makefile` targets `install`, `lint`, `format`, `typecheck`, `test`, `check` (everything CI runs), `types` (placeholder that PR-04 fills), `serve`.
  - `.gitignore` covers `.claude/`, `node_modules/`, `frontend/dist/`, `.venv/`, media extensions (video, audio), `/config/` scratch, coverage files.
  - `CLAUDE.md` for the repo: canonical commands, layering rule, add-only rule, D18 copyright rule, commit/PR conventions, where the design docs are.
  - Brief §2 shared models in `core/models.py`: the camelCase base model (C§0 calls it `CamelModel`), `Word`, `TranscriptSegment`, `Transcript`, `SourceCue`, `LitPair` (array and object input, array output), `Cue` with every validation rule, `CueFlag` constants (S§1 lesson 6).
  - Brief §3 utilities: `core.languages` (curated table: every Sonarr/Radarr language plus every language the spec names; ISO 639-1/2B/2T/3, English names, *arr names, BCP 47), `core.scripts`, `core.paths` (`PathMapping`, `map_to_local`, `map_to_remote`, `resolve_within`, `PathNotAllowedError`), `core.http` (`OutboundPolicy`, `validate_url`, `create_client` connecting to the vetted IP with original Host/SNI, mandatory timeouts, `BlockedDestinationError`; D11), `core.redact` (`redact`, registry, `RedactingFilter`), `core.ffmpeg` (`run` with kill on cancel, `probe`, `capabilities` incl. `has_libass`).
  - Minimal `create_app()` with unauthenticated `GET /ping` → `{"status": "OK"}`; CLI `parlarr --version`, `parlarr serve [--host] [--port]` (stdlib argparse; C§16).
  - `scripts/check_no_media.py`: fails on video/audio files anywhere and subtitle files outside `tests/fixtures/` and `docs/examples/` (D18).
  - `backend.yml` (D17): `runs-on: ${{ fromJSON(vars.RUNS_ON || '"ubuntu-latest"') }}`, actions pinned to SHAs, installs ffmpeg (Ubuntu's, with libass), `uv sync --all-extras`, ruff, ruff format --check, mypy, pytest + coverage, check_no_media.
- **Provides**: `APP_NAME`, `__version__`, every brief §2/§3 name, `CamelModel`, `parlarr` CLI entry point, `make check`, backend CI.
- **Consumes**: brief §2–§4.
- **Acceptance**
  1. `uv sync && make check` passes on a clean checkout; CI `backend.yml` passes on the PR.
  2. `parlarr --version` prints `Parlarr <version>`; `parlarr serve --port 0` answers `GET /ping` with `{"status": "OK"}`.
  3. `get_language` resolves `fr`, `fre`, `fra`, `French`, `french`, `Portuguese (Brazil)`, `Flemish`, `pt-BR`, `zh-Hant`; unknown → `None`.
  4. `resolve_within` rejects NUL bytes, `..` escapes and symlinks leaving the roots (raises `PathNotAllowedError`).
  5. `create_client` refuses link-local (169.254.0.0/16, fe80::/10), metadata, multicast and unspecified addresses unless allowed, allows loopback and RFC 1918, and connects to the vetted IP even if DNS changes between check and connect.
  6. `redact` masks registered secrets, `apikey=`/`api_key=`/`token=` values, `X-Api-Key`/`Authorization` headers, URL user-info and bearer tokens; `RedactingFilter` applies it to log records.
  7. `Cue` validation rejects `start_ms >= end_ms`, empty `tokens`, out-of-range `lit.token`, `translit` of wrong length; `LitPair` serialises as `[gloss, token]` and accepts both forms.
  8. `check_no_media.py` fails on a planted `.mkv`/`.wav` and on an `.srt` outside the allowed folders, passes otherwise.
  9. `.gitignore` ignores `.claude/` and media extensions; `LICENSE` is AGPL-3.0.
- **Required tests**: one test module per core utility (above); `test_lesson6_cue_rejects_gloss_index_out_of_range`, `test_lesson6_one_to_many_and_many_to_one_lit_pairs_valid`; `test_lesson8_capabilities_reports_libass` (parses captured `ffmpeg -filters` output with and without `ass`); CLI and `/ping` over HTTP; DNS-rebinding test with a fake resolver.

---

### PR-02 — feat: Parlarr fish logo and brand assets

- **Issue** #3 · **Branch** `feature/3-fish-logo` · **Deps** none · **UX review** yes
- **Status**: merged as #30 (also added `assets/brand/build_logo.py`, kept next to the assets as recorded in that PR).
- **Owned paths**: `assets/brand/**`, `scripts/render_brand.sh`
- **Scope**
  - Original fish logo (D21): SVG masters for the square mark and the horizontal lockup (mark + "Parlarr" wordmark), dark-background and light-background variants.
  - Exports: PNG at 16, 32, 48, 64, 128, 180 (apple-touch), 192, 256, 512 px; `favicon.ico` (16/32/48); a 512×512 Unraid/Docker Hub icon; a social/README banner.
  - `scripts/render_brand.sh` regenerates every export from the SVG masters with `rsvg-convert` (and ICO packing with a stdlib-only Python helper or an existing tool; no new dependency without D19 evidence).
  - `assets/brand/README.md`: colours (hex), clear space, minimum size, do/don't, licence (AGPL-3.0-or-later with the code, or CC BY-SA 4.0 if recorded as a decision).
- **Provides**: brand files used by PR-04 (favicon, sidebar logo), PR-27 (Unraid icon, Docker Hub), PR-28 (README).
- **Consumes**: nothing.
- **Acceptance**
  1. Every export is reproducible: running `scripts/render_brand.sh` produces byte-identical or pixel-identical files to the committed ones.
  2. SVGs are hand-authored vector paths (no embedded raster, no external fonts: the wordmark is outlined).
  3. Mark is legible at 16 px and on both dark and light backgrounds.
  4. README documents colours, usage and licence.
- **Required tests**: a CI-free check in the script (`--check` mode compares renders); reviewer visual check.

---

### PR-03 — feat: backend core

- **Issue** #4 · **Branch** `feature/4-backend-core` · **Deps** 00, 01 · **UX review** no
- **Owned paths**
  - `bp/core/{config,logging,errors,events,health}.py`
  - `bp/db/{base,session,migrate}.py`, `bp/db/migrations/**` (env and `versions/pr03_core.py`), `bp/db/models/{__init__,core}.py`
  - `bp/settings/{registry,service,secrets}.py`, `bp/settings/sections/{__init__,general,ui}.py`
  - `bp/api/{app,lifespan,auth,deps,errors,public,ws,spa,testers,models}.py` (`app.py` replaces PR-01's minimal factory), `bp/api/routes/{__init__,setup,auth,settings,languages,system}.py`
  - `bp/cli.py` (moves the parser out of `bp/__main__.py`, which then calls `cli.main`)
  - `tests/core/test_{config,logging,errors,events,health}.py`, `tests/db/**`, `tests/settings/**`, `tests/api/test_{auth,auth_matrix,setup,settings,languages,system,ws,spa,errors,security_headers,cors,rate_limit}.py`, `tests/cli/**`, `tests/plugins/app.py`, `tests/test_import_layers.py`, `scripts/check_coverage.py`
- **Edits**: `bp/__main__.py` (delegate to `cli.main`), `.github/workflows/backend.yml` (`test-postgres` job, coverage step, and the fork-safe `runs-on` expression of `04-testing.md` §13 on every job), `Makefile` (`test-unit`, `golden`, `test-postgres`; add-only), `pyproject.toml` and test root files (the `04-testing.md` §5.1 alignment; otherwise add-only)
- **Scope**
  - Bootstrap config `core.config.load_bootstrap()` from `PARLARR_PORT`, `PARLARR_URL_BASE`, `PARLARR_DATABASE_URL`, `PARLARR_LOG_LEVEL`, `PARLARR_CONFIG_DIR` (D9, C§1.1); `/config` subdirectories (A§11).
  - `core.logging` (A§9, C§1.2): JSON file `/config/logs/parlarr.log` rotating 10 MB × 5, one-line console, `RedactingFilter` on both, `requestId`/`jobId`/`stage` context vars, `log_context()`, run-time level from `general.log_level` (S§10).
  - `core.errors` (`ParlarrError` + subclasses, C§1.3), `core.health` verbatim (C§1.4), `core.events` bus with every event model of C§9 (D7, A§2.4).
  - DB (A§3.1–3.2, D5): async engine/session, SQLite pragmas (WAL, busy_timeout, foreign_keys, synchronous), PostgreSQL via asyncpg, `UtcDateTime`, naming convention, programmatic Alembic, upgrade to head on start, revision `pr03_core` (`app_state`, `users`, `settings`), `tests/db/test_migrations.py` (single head; up → down → up on SQLite and PostgreSQL).
  - Settings (D9, A§6.1, C§10): registry discovering `settings/sections/*` by module constants, `SettingsService` (cache, `get`, `put`, secret merge, `settings.updated`), `secrets.mask`/`merge` (A§7), JSON Schema export with `x-*` UI hints, sections `general` and `ui` (A§6.2 fields), `parlarr settings schema --format json|markdown`.
  - Endpoints owned by PR-03 in C§13.1: `/ping`, `/initialize.json`, `POST /login`, `GET /logout`, `/api/openapi.json`, `/api/docs`, SPA fallback, `/api/v1/setup/{status,credentials,complete}`, `/api/v1/auth/credentials`, `/api/v1/auth/apikey/regenerate`, `/api/v1/ws`, `/api/v1/settings/schema`, `GET/PUT /api/v1/settings/{section}`, `POST /api/v1/settings/{section}/test` (dispatch to `api/testers.py`), `/api/v1/languages`, `/api/v1/system/status` (`SystemStatus` incl. ffmpeg capabilities and `has_libass`, tesseract, `local_whisper_available`).
  - Auth (D10, A§12): API key (32 hex) generated on first run, header or `apikey` query, `hmac.compare_digest`; forms (signed `parlarr_session` cookie, HMAC-SHA256, HttpOnly, SameSite=Strict, Secure behind HTTPS) or basic; `authentication_required` `enabled`/`disabledForLocalAddresses` (wire values of D10; RFC 1918, loopback, link-local, ULA); trusted proxies for `X-Forwarded-For` (the client is the rightmost address not in `trusted_proxies`; with no usable `X-Forwarded-For` from a trusted proxy the client is unknown, never local, and rate-limited by the peer address; proxy headers from untrusted peers make a request non-local, with a health warning); allowlist for the effective host (`Host`, or from a trusted proxy the last `X-Forwarded-Host` value, else the last `Forwarded` host; IP literal, `localhost`, `general.allowed_hosts`) for the local bypass and setup routes, `Sec-Fetch-Site` checks on login and setup posts with `Origin` compared to the effective host only when `Sec-Fetch-Site` is absent (DNS rebinding, A§12); `users.session_epoch` in the cookie; rate-limit keys per IPv4 / IPv6 /64 with IPv4-mapped addresses normalised to IPv4, capped table, never 429 for a valid key; secret merge only for an unchanged URL origin (A§7); session-only API docs with SRI-pinned Swagger assets; scrypt password hashing; first-run state (`setup_required` everywhere except `/ping`, static assets, `/login`/`/setup` page shells and `/api/v1/setup/*`); rate limit 10 failures / 5 min / IP → 429 + `Retry-After: 300`; CORS off unless `general.cors_allowed_origins`; security headers and CSP.
  - Page shells without a session (A§12, C§13.1): `GET {urlBase}/login`, `{urlBase}/setup` and `{urlBase}/setup/*` serve `index.html` (with the rewritten `<base href>`) without a session; every other page path redirects to `/login?returnUrl=…` (forms), challenges (basic), or redirects to `/setup` while no user exists. A rate-limited form login answers 303 to `/login?error=rate_limited`.
  - Body limits (A§12): 1 MB for every request body except the backup upload (2 GB), enforced while streaming.
  - Test alignment (`04-testing.md` §5.1). In its last merge of `origin/staging`, PR-03 replaces every aligned file on staging (`tests/conftest.py`, `helpers.py`, `corpus.py`, `test_corpus.py`, `synth/timeline.py`, `mocks/base.py`, `mocks/server.py`) with the verbatim block. It deletes the `[tool.ruff]` `extend-exclude` list and adapts any staging test that relied on the earlier draft, for example on the DNS guard raising `RuntimeError`. It also adds `scripts/check_coverage.py`.
  - WebSocket hub (C§14): `hello`, every C§9 event, `resync` on overflow, ping/pong, close codes 4401/4403, `system.shutdown` on stop.
  - Error shape and code table (A§10) in `api/errors.py`, including `PathNotAllowedError` → 403 and `BlockedDestinationError` → 422; `X-Request-Id`.
  - SPA serving from `frontend/dist` with URL base, `resolve_within`, cache headers, fallback to `index.html` (D8).
  - Lifespan (A§2.1–2.2) with the documented order, 8 s shutdown budget, and comments marking where later PRs add their registration lines.
  - `tests/test_import_layers.py` (A§1.1) parsing every module with `ast`.
  - CLI: `parlarr db upgrade|downgrade|current`, `apikey [--regenerate]`, `auth reset`, `settings schema`, `openapi [--output]`.
- **Provides**: tables `app_state`, `users`, `settings`; settings sections `general`, `ui`; `SettingsService`; event bus and every event model; auth dependencies (`api/deps.py`, including `UNTRUSTED_PROXY_PEERS`); router auto-discovery; `api/testers.py` with `SECTION_TESTERS` and `HEALTH_SOURCES` (C§10, the latter holding `untrusted_proxy_health`); `HealthCheck` in `api/models.py`; `Page[T]`, error shape; WebSocket; lifespan; `parlarr openapi`.
- **Consumes**: PR-01 core utilities and models.
- **Acceptance**
  1. Fresh `/config`: start-up creates directories, DB, API key, session secret; `/api/v1/*` returns 403 `setup_required` until `POST /api/v1/setup/credentials`.
  2. Every `/api/v1` route returns 401 without a key and with a wrong key; `apikey` query works; WebSocket closes 4401 with a wrong key.
  3. Forms login sets a cookie with HttpOnly, SameSite=Strict, path = URL base; `/initialize.json` returns the key with `Cache-Control: no-store`; a cookie-only request to `/api/v1/system/status` is 401.
  4. `disabledForLocalAddresses`: a 192.168.x client with an allowed `Host` skips the UI session; `X-Forwarded-For` is honoured only from a trusted proxy; a proxy header from an untrusted peer (e.g. `172.18.0.2`) makes the request non-local, records the peer in `UNTRUSTED_PROXY_PEERS`, logs one warning line for it (captured, also on a repeat request), and `untrusted_proxy_health()` returns a `warning` naming the peer; `Host: evil.example` from 192.168.1.5 does not skip the session; from trusted proxy `10.0.0.2` with `X-Forwarded-For: 192.168.1.5`, `Host: 10.0.0.5:9797` plus `X-Forwarded-Host: evil.example` does not skip the session, and neither does the same request without a forwarded host; from that proxy `X-Forwarded-Host: 192.168.1.10, evil.example` (effective host is the last value, `evil.example`) does not skip the session; `X-Forwarded-For: 192.168.1.5, 203.0.113.9` from that proxy resolves to client `203.0.113.9` (rightmost untrusted address), so the request is not local; from that proxy, `X-Forwarded-Host: 192.168.1.10` with no `X-Forwarded-For` does not skip the session (`/initialize.json` → 401: client address unknown, not the proxy's private address), nor does the same request with only `Forwarded: for=192.168.1.5`, and failed logins from it count against the key of `10.0.0.2` (A§12, SEC-06, SEC-15).
  5. 11th failed auth in 5 minutes from one IP (or one IPv6 /64) → 429 with `Retry-After`; two IPv4-mapped peers (`::ffff:192.0.2.1`, `::ffff:192.0.2.2`) have separate windows; a request with the valid API key from that address still succeeds; the table stays capped at 10,000 keys (SEC-07).
  6. Settings: a `SecretStr` field is returned as `null` + `<field>Set: true`; PUT without it keeps the stored value; `""` clears it; the value never appears in logs (captured) or responses; a PUT or Test that changes the secret's URL origin without re-entering the secret → 422 (A§7, SEC-43).
  7. `GET /api/v1/settings/schema` lists every discovered section with `x-section`, `x-tab`, `x-order`, `x-title`; adding a new module under `settings/sections/` needs no registry edit.
  8. Migrations: single head; upgrade → downgrade → upgrade passes on SQLite and PostgreSQL in CI.
  9. `GET /api/v1/system/status` reports versions, DB type and revision, ffmpeg version and `hasLibass`.
  10. URL base `/parlarr`: SPA, API, WebSocket, `/ping` and cookies all work under it.
  11. JSON log lines contain `requestId`; a registered secret written to a log is redacted.
  12. `tests/test_import_layers.py` fails on a planted upward import and passes on the tree.
  13. First run: `POST /api/v1/setup/credentials` with `Host: evil.example`, or with `Origin: https://evil.example` / `Sec-Fetch-Site: cross-site`, → 403; `POST /login` with a cross-site `Origin` and no `Sec-Fetch-Site` → 403; a login through trusted proxy `10.0.0.2` with `Host: parlarr:9797`, `X-Forwarded-Host: subs.example.com`, `Origin: https://subs.example.com` and `Sec-Fetch-Site: same-origin` succeeds. Without `Sec-Fetch-Site` (the `Origin` path): (a) through trusted proxy `10.0.0.2`, `Host: parlarr:9797`, `X-Forwarded-Host: subs.example.com`, `Origin: https://subs.example.com` → login succeeds; (b) the same request with no forwarded host → 403; (c) from a direct peer, `Host: subs.example.com:443` with `Origin: https://subs.example.com` → login succeeds, and with `Origin: http://subs.example.com` → 403 (a missing port is the scheme's default) (SEC-15).
  14. A password change or `parlarr auth reset` rejects cookies issued before it (`session_epoch`, SEC-03, SEC-14).
  15. `/api/openapi.json`, `/api/docs` and `/api/docs/init.js` need the UI session; the docs page has no inline script, pinned SRI-protected `swagger-ui-dist` tags and its own CSP (SEC-16).
- **Required tests**: listed under owned paths; `test_lesson8_system_status_reports_libass`; auth matrix (no key, wrong key, header, query, session-only, local bypass, trusted proxy); WebSocket protocol; migration up/down on both databases; secret masking round-trip; rate limiting; CORS allowlist; SPA fallback with URL base; CLI subcommands.

---

### PR-04 — feat: frontend shell

- **Issue** #5 · **Branch** `feature/5-frontend-shell` · **Deps** 00, 01, 02 · **UX review** yes
- **Owned paths**
  - `frontend/{package.json,pnpm-lock.yaml,index.html,vite.config.ts,tsconfig*.json,eslint.config.js}`, `frontend/public/**`
  - `frontend/src/{main.tsx,app/**,api/**,components/**,lib/**,theme/**}` (except `components/GenerateDialog.tsx`, PR-16; `components/JobDrawer.tsx` is a placeholder that PR-11 replaces), `frontend/src/i18n/index.ts`, `frontend/src/i18n/en/{common,shell}.json`
  - `frontend/src/features/auth/**` (login), `frontend/src/features/setup/**` (step `account` only; PR-24 adds the other steps), placeholder `routes.tsx` modules for areas whose owner has not merged yet (each owner replaces its own area folder)
  - `e2e/{package.json,pnpm-lock.yaml,tsconfig.json,playwright.config.ts}`, `e2e/mocks/{base,api,posters}.ts`, `e2e/screens/{shell,login,setup-account}.spec.ts`
  - `.github/workflows/frontend.yml`
- **Edits**: `Makefile` (`types`, `frontend-test`, `frontend-screenshots` and their `check` prerequisites; add-only lines)
- **Scope**
  - Vite + React 19 + TypeScript strict + Mantine + `@tabler/icons-react` + TanStack Query + React Router + i18next (D8); pnpm; Node from `.node-version`.
  - *arr-style layout (S§2, S§9, `03-ui.md`): left sidebar with Library (Movies, Series), Recommendations (Recommended, Add manually, Rules), Activity (Queue, History, Failed, Blocklist, Costs; `03-ui.md` D-U2), Settings (General, Languages, Media Management, Sources, Transcription, Translation, Transliteration, Output & Style, Connect, UI), System (Status, Tasks, Logs, Backup, Updates); top search box (wired to `GET /api/v1/library/search` by PR-16); collapsible sidebar on mobile; dark default and light theme, persisted (and synced with `ui.theme` once settings load).
  - Routes for every page of `03-ui.md` §2, discovered from `features/*/routes.tsx`; placeholder pages for areas built later (owners: library and title 16, review 19, recommendations 17, activity 11, settings 14, system 15, setup 24).
  - Login page (forms auth; posts to `{urlBase}/login`, shows `?error=1` and `?error=rate_limited`) and the setup credentials step (`POST /api/v1/setup/credentials`), so a fresh instance is usable before PR-24; PR-24 builds the full wizard around this step.
  - API client: reads `apiKey` and `urlBase` from `GET {urlBase}/initialize.json`, sends `X-Api-Key`, maps the error shape (A§10) to typed errors, 401 → login; types generated from `parlarr openapi` with `openapi-typescript` into `frontend/src/api/schema.d.ts` (`make types`); if PR-03 is not merged when PR-04 starts, the shell endpoints are typed in `frontend/src/api/shell-types.ts` until the first frontend PR after PR-03 regenerates the types and removes it (`03-ui.md` §1). The API key stays in memory only.
  - WebSocket hook (C§14): reconnect backoff 1→30 s, invalidate all queries on (re)connect, `job.progress` patches cached rows, `resync` refetches, reconnect banner on `system.shutdown`.
  - i18n: every visible string keyed; namespaces loaded with `import.meta.glob` from `i18n/en/*.json` (no shared registry).
  - Shared components and utilities for later PRs: page header/toolbar, view switcher (table/poster/overview), status badges, progress bar with ETA, confirm modal, empty/error/loading states, formatters (dates per `ui` settings, durations, bytes, USD).
  - Accessibility baseline (S§9): keyboard navigation of the sidebar and menus, visible focus states, skip-to-content link, colour-contrast-checked theme tokens.
  - Logo and favicons from `assets/brand` (copied into `frontend/public` by a script or Vite config; no manual edits).
  - Tooling: ESLint flat config, `tsc --noEmit`, Vitest + Testing Library, the `e2e/` pnpm package with the Playwright screen-spec harness running against `vite build` + `vite preview` with API route mocks (desktop 1440×900 and 390 px, dark and light), accessibility check with `@axe-core/playwright` (D19 evidence in PR body).
  - `frontend.yml`: lint, typecheck, unit tests, screenshot specs, upload screenshots as an artefact.
- **Provides**: shell, routing, theme, API client and generated types, WebSocket hook, i18n loader, shared components, screenshot harness and mock registry, frontend CI.
- **Consumes**: PR-02 brand files; C§13/§14 contracts (mocked).
- **Acceptance**
  1. `pnpm install`, lint, typecheck, unit tests and the Playwright screen specs (`e2e/screens`) pass; `frontend.yml` passes.
  2. Every route in the sidebar renders (placeholder or page) at 1440×900 and 390 px in both themes; screenshots uploaded as artefacts.
  3. Theme toggle persists across reloads.
  4. The API client sends `X-Api-Key` from `/initialize.json` on every request; a 401 redirects to `/login`.
  5. WebSocket hook reconnects with backoff and invalidates queries (Vitest with a fake socket).
  6. No hard-coded visible English strings outside locale files (ESLint rule or test).
  7. Keyboard-only navigation reaches every sidebar item with a visible focus ring; axe reports no serious violations on the shell.
  8. `make types` regenerates `schema.d.ts` deterministically.
- **Required tests**: Vitest for layout, theme, API client, WebSocket hook, i18n loader; Playwright screenshot specs for shell, login and setup credentials step; axe check.

---

### PR-05 — feat: prototype core port (segmentation, cleaning, merge/verify, inline renderer)

- **Issue** #6 · **Branch** `feature/6-prototype-core-port` · **Deps** 00, 01 · **UX review** no
- **Owned paths**
  - `bp/pipeline/{segment,clean,merge,verify}.py`
  - `bp/renderer/{ass,inline,srt,style}.py`
  - `bp/settings/sections/{processing,output_style}.py`, `bp/settings/sections/__init__.py` (empty)
  - `tests/pipeline/test_{segment,clean,merge,verify}.py`, `tests/renderer/test_{ass,inline,srt,style,palette}.py`, `tests/fixtures/cues/**`, `tests/fixtures/golden/{inline,srt,segment}/**`
  - verbatim shared test files of §1.3 that it needs first (corpus loader and data)
- **Scope**
  - `pipeline/segment.py` (port `prep_whisper.py`; S§1, S§3 stage 5, C§6.5): `filter_segments` (S§1 lesson 5: collapse exact back-to-back repeats, never drop on `compression_ratio` alone, drop letterless segments and credit junk), `segment_transcript` (max chars/line, max lines, min/max duration, gap split from `processing.segmentation`), `batch_ranges`; `_selfcheck()` cases become tests.
  - `pipeline/clean.py` (S§3 stage 6): `is_music`, `strip_sdh`, `clean_cues` with keep options from `processing.cleaning`.
  - `pipeline/merge.py` + `pipeline/verify.py` (port `merge.py`; S§3 stage 8): `merge_batches`, `source_similarity`, `verify` (index ranges, counts, fuzzy contamination guard, empty fields, duplicate-run detection) returning `VerifyReport`.
  - `renderer/ass.py` (header, times, colours, escaping of `{`, `}`, `\`), `renderer/inline.py` (port `make_ass.py`: lines A, optional B, C, D; per-word colours; `\fn` switches for non-Latin scripts; S§6), `renderer/srt.py` (three/four plain lines), `renderer/style.py` (`PalettePreset`, `PRESETS` with the colour-blind-safe default `parlarr` and `classic`, CIEDE2000, CVD simulation, contrast; D13).
  - Settings sections `processing` and `output_style` (A§6.2 fields and owners; `LayoutMode` defined in `output_style.py`).
  - Golden `.ass` snapshots from invented cues: inline LTR (French-like invented text), inline RTL (invented Hebrew/Arabic words), with and without line B; SRT snapshot.
- **Provides**: C§6.5 and C§7 (ass, style, inline, srt) functions; sections `processing`, `output_style`; `PRESETS`.
- **Consumes**: PR-01 models, languages, scripts.
- **Acceptance**
  1. All ported `_selfcheck()` cases pass as pytest tests.
  2. A transcript with a 30-second high-`compression_ratio` window of real dialogue keeps that dialogue; three identical consecutive segments collapse to one; "Sous-titrage" and subtitling-community credit junk and letterless segments are dropped.
  3. `verify` flags a batch whose cues match a different batch's sources (contamination), out-of-range indices, empty fields and repeated runs.
  4. Inline golden snapshots match byte for byte; `{`, `}` and `\` in source text cannot inject override tags.
  5. The default palette's minimum adjacent CIEDE2000 distance under protan, deutan and tritan simulation is above the threshold fixed in the test, and every colour meets the contrast threshold against the outline colour (D13); `classic` equals the prototype palette.
- **Required tests**: `test_lesson5_exact_repeats_collapsed`, `test_lesson5_compression_ratio_does_not_drop_dialogue`, `test_lesson5_letterless_and_credit_junk_dropped`, `test_lesson6_verify_flags_bad_token_index`, `test_lesson7_contamination_guard_flags_swapped_batch`, `test_palette_colorblind_safe_adjacent_distance`, golden snapshot tests.

---

### PR-06 — feat: subtitle sources and track-quality gate

- **Issue** #7 · **Branch** `feature/7-subtitle-sources` · **Deps** 00, 01 · **UX review** no
- **Owned paths**
  - `bp/sources/{models,probe,sidecars,extract,read,gate,bilingual,langid,ocr}.py`
  - `bp/settings/sections/sources.py`, `bp/settings/sections/__init__.py` (empty)
  - `tests/sources/**`, `tests/fixtures/subtitles/**` (invented subtitle text only), `tests/synth/**` except `png.py` (`04-testing.md` §6; `timeline.py` verbatim), `tests/plugins/synth.py`
  - verbatim shared test files of §1.3 that it needs first
- **Edits**: `.github/workflows/backend.yml` (install `tesseract-ocr` and the traineddata used by tests; add-only)
- **Scope** (C§2, S§3 stages 1 and 3, S§4)
  - `probe`: ffprobe streams into `ProbeResult`/`TrackInfo` (codec, language, title, forced/default/hearing-impaired dispositions, cue count where cheap); `discover_sidecars` for `.srt/.ass/.ssa/.vtt/.sub/.idx/.sup` with language and flags parsed from the file name.
  - `extract_text_track` via ffmpeg, `read_subtitle_file`/`read_cues` via pysubs2 into `SourceCue` (line breaks normalised).
  - Track-quality gate `evaluate` (S§4, S§1 lesson 1): forced disposition, title keywords from `sources.quality_gate.reject_title_keywords` ("forced", "signs", …), cue-count ratio vs the reference track below `min_cue_ratio` (default 0.6), mostly-non-target-language content (`language_share` with `langid.py` script and stopword profiles), image tracks (S§1 lesson 2) → `TrackVerdict` with `VerdictReason`s carrying human-readable English messages.
  - `split_bilingual` (S§1 lesson 3, S§4) by script runs and per-line language detection; verdict `bilingual_split` informational.
  - OCR source `ocr_track` for PGS/VobSub via the `tesseract` CLI (subprocess, argument list, timeout), `tesseract_languages`; off by default (`sources.priority` has `ocr` disabled).
  - Settings section `sources` (A§6.2: `priority`, `quality_gate`, `bilingual_split`, `ocr`; `SourceKind`, `SourcePriorityItem`, `QualityGateConfig`, `OcrConfig`); the `hybrid` field is added by PR-18.
  - `tests/synth/`: synthetic media generator (stdlib + ffmpeg, `04-testing.md` §6) producing a short test-pattern video with generated tone audio and text tracks (full, forced, bilingual) plus a PGS track built from a generated `.sup`, and sidecars (including the SDH English sidecar `<base>.en.sdh.srt` and a VobSub pair); used by tests and by `parlarr demo` (PR-26). Test code, not part of the package. All text invented.
  - Errors: `SourceError` with codes `unreadable`, `ocr_failed` (C§2.2).
- **Provides**: `parlarr.sources` API (C§2), section `sources` with `SourceKind`, the `tests/synth` generator and `synth_media` fixtures, gate verdict reasons used by PR-10/16/18.
- **Consumes**: PR-01 `core.ffmpeg`, `core.languages`, `core.scripts`, models.
- **Acceptance**
  1. Probing the synthetic file lists every stream with language, title and dispositions, and discovers each sidecar format.
  2. The gate rejects: a forced-disposition track, a track titled "Forced" or "Signs", a track with 254 cues against a 563-cue reference, a track whose text is mostly another language, an image track (needs OCR); each with a readable reason.
  3. A bilingual track with `zh\Nfr`-style invented cues yields only the wanted language's lines.
  4. OCR on the generated PGS track returns the invented text (runs where tesseract is installed; CI installs it); OCR is disabled in the default priority.
  5. `sources` never imports `parlarr.db` or `parlarr.settings.service`.
- **Required tests**: `test_lesson1_forced_disposition_rejected`, `test_lesson1_forced_title_rejected`, `test_lesson1_partial_track_rejected_by_cue_ratio`, `test_lesson1_mostly_other_language_rejected`, `test_lesson2_image_track_needs_ocr`, `test_lesson2_ocr_off_by_default`, `test_lesson3_bilingual_track_split`; integration tests on generated media; sidecar discovery table test.

---

### PR-07 — feat: transcription backends

- **Issue** #8 · **Branch** `feature/8-transcription-backends` · **Deps** 00, 01 · **UX review** no
- **Owned paths**
  - `bp/transcribe/{base,audio,remote,local,chunking,parse}.py`
  - `bp/settings/sections/transcription.py`, `bp/settings/sections/__init__.py` (empty), `bp/core/health.py` (verbatim, if first)
  - `tests/transcribe/**`, `tests/mocks/whisper.py`, `tests/plugins/whisper.py`, `tests/fixtures/transcripts/**`, `scripts/verify_whisper_server.py`
  - verbatim shared test files of §1.3 that it needs first (mock base and server)
- **Edits**: none (the `local-whisper` extra already exists, PR-01)
- **Scope** (C§3, S§5 Transcription, D14)
  - `extract_audio`: 16 kHz mono FLAC or Opus via ffmpeg (`transcription.remote.upload_format`).
  - Remote OpenAI-compatible `Transcriber`: multipart `POST {base_url}{endpoint_path}` with `response_format=verbose_json`, `timestamp_granularities[]=word`, model, language hint, prompt, temperature, API key, timeout, extra fields; shared-path mode sending a mapped path (`map_to_remote` with `shared_path_mappings`); `parse_verbose_json` into `Transcript` (words and segment metrics); transcription retries ×2 for 429/5xx/timeouts.
  - Chunking (`plan_chunks`, `stitch`) for size limits (`max_upload_mb`, OpenAI 25 MB) with overlap and timestamp stitching that removes duplicated words in the overlap.
  - Local faster-whisper backend (extra `local-whisper`; model download on demand into `/config/models`; device, compute type, threads, beam size); a missing extra raises `extra_missing`.
  - VAD option (`vad`), hallucination-filtering hook (calls `pipeline`-independent filter supplied by the caller, so PR-10 can pass `segment.filter_segments`).
  - `leaves_local_network(url)` and `Transcriber.leaves_local_network()` for the privacy notice (S§5, C§3).
  - Section `transcription` (A§6.2 fields), `build_transcriber`, `TranscriptionError` codes.
  - `tests/mocks/whisper.py`: ASGI mock implementing the endpoint with canned verbose_json, size limit and failure modes.
  - `scripts/verify_whisper_server.py`: runs a real whisper.cpp `whisper-server` check (URL argument; uses a speech clip generated at run time with the macOS `say` command or a file the user passes; nothing committed) and prints the result; documented, not run in CI.
- **Provides**: `parlarr.transcribe` API, section `transcription`, whisper mock, `CheckResult`-returning `check()` for the tester PR-10 registers.
- **Consumes**: PR-01 `core.http`, `core.ffmpeg`, `core.paths`, models.
- **Acceptance**
  1. Against the mock, a 3-chunk upload is stitched with monotonic, de-duplicated word timestamps.
  2. Requests carry `verbose_json`, word granularity, language hint and the API key; the key never appears in logs or exceptions.
  3. Shared-path mode sends the mapped server path and no audio.
  4. The local backend raises `extra_missing` without the extra; with the extra and a pre-downloaded model (`PARLARR_TEST_WHISPER_MODEL_DIR`) the `slow` test `tests/transcribe/test_local_real.py` transcribes the synthetic clip (skipped in CI because tests never download models; run once locally and reported in the PR body, `04-testing.md` §16).
  5. `leaves_local_network` is true for a public hostname, false for RFC 1918/loopback/`.local`.
  6. Remote backend is the default `transcription.backend`.
  7. `scripts/verify_whisper_server.py --url …` succeeds against a running whisper-server (evidence in the PR body; this is the DoD "verified against whisper.cpp whisper-server").
- **Required tests**: `test_lesson5_hallucination_hook_applied`, `test_lesson9_remote_backend_is_default`, chunk planning and stitching, verbose_json parsing (with and without words), retries, shared-path mapping, local backend (skip without extra).

---

### PR-08 — feat: translation backends, prompts and cost estimation

- **Issue** #9 · **Branch** `feature/9-translation-backends` · **Deps** 00, 01 · **UX review** no
- **Owned paths**
  - `bp/translate/{base,batch,schema,prompts,cost}.py`, `bp/translate/providers/{__init__,anthropic,openai_compatible}.py`, `bp/translate/prompts/**` (default templates, if kept as files)
  - `bp/settings/sections/translation.py`, `bp/settings/sections/__init__.py` (empty), `bp/core/health.py` (verbatim, if first)
  - `tests/translate/**`, `tests/mocks/{llm_openai,llm_anthropic,llm_responder}.py`, `tests/plugins/llm.py`, `tests/fixtures/golden/prompts/**`
  - verbatim shared test files of §1.3 that it needs first
- **Edits**: none (the `anthropic` SDK is already a dependency, PR-01)
- **Scope** (C§4.1–4.6, S§5 Translation, D15)
  - `LlmProvider` protocol; Anthropic provider (official SDK given an httpx2 client from `core.http`; tool use for structured output; prompt caching usage counted); OpenAI-compatible provider (plain httpx2 `/v1/chat/completions`; `json_schema` response format, tool calling, or parse-and-validate per `openai_compatible.structured_output`).
  - `TRANSLATION_SCHEMA` exactly as C§4.3 (object-form `{gloss, token}` pairs); `validate_batch` (token indices, counts, translit length, non-empty fields; S§1 lesson 6).
  - `LlmTranslator` (C§4.2, §4.4): batching, context cues, repair attempts, resume from the first missing cue, `TranslationError` after `repair_attempts`; review-model re-translation entry point used by PR-10's verify stage.
  - Prompt templates with `string.Template` (D15), defaults porting the prototype prompt (fix only obvious source errors and record them in `notes`, literal gloss in source order with index alignment, idiomatic natural line keeping tone and swearing, never consult native-language subs unless `reference_mode`); editable via section fields.
  - Per-task model selection (`models.translation`, `models.fusion`, `models.review`), temperature, max output tokens, batch size, concurrency, request timeout, retries with exponential backoff + jitter honouring `Retry-After`.
  - Cost (C§4.6, S§5 cost control, S§1 lesson 10): `find_price`, `cost_microusd`, `estimate_tokens`, `estimate_cue_count`, `estimate_translation`, `estimate_remaining_microusd`; editable `price_table` (micro-USD per million tokens for input, output, cached).
  - Section `translation` (A§6.2 fields); provider `check()` returning `CheckResult`.
  - Mock servers: OpenAI-compatible and Anthropic Messages APIs with canned responses, malformed responses, missing cues, 429 with `Retry-After`.
- **Provides**: `parlarr.translate` API, schema, prompts, cost functions, section `translation`, LLM mocks.
- **Consumes**: PR-01 models (`Cue`, `LitPair`), `core.http`, `core.redact`.
- **Acceptance**
  1. Both providers translate a 30-cue invented batch against their mocks into valid `TranslatedCue`s.
  2. A response missing cues 18–30 triggers a follow-up request starting at cue 18; the merged result is complete.
  3. An out-of-range gloss index is repaired by a re-request or raises `TranslationError` with `validation_failed`; it is never written silently.
  4. A source typo fixed by the model appears in `notes` and keeps the original text available.
  5. `reference_mode=false` sends no native-language subtitle text; `true` includes it.
  6. `estimate_translation` for 1,400 cues with a known price returns the documented formula's value; unknown model → `cost_usd=None`.
  7. 429 with `Retry-After: 2` is retried after ≥ 2 s; API keys never appear in logs or errors.
- **Required tests**: `test_lesson4_source_fix_recorded_in_notes`, `test_lesson6_invalid_gloss_index_rejected_or_repaired`, `test_lesson7_resume_from_first_missing_cue`, `test_lesson10_estimate_uses_price_table`; schema conformance; both providers' structured-output modes; prompt rendering; retry/backoff.

---

### PR-09 — feat: job system, scheduler, cost tracking and budgets

- **Issue** #10 · **Branch** `feature/10-job-system` · **Deps** 03 · **UX review** no
- **Owned paths**
  - `bp/jobs/{payloads,queue,workers,context,resources,scheduler,costs,registry}.py`, `bp/jobs/maintenance/{__init__,cleanup}.py`
  - `bp/db/models/jobs.py`, `bp/db/migrations/versions/pr09_jobs.py`
  - `bp/settings/sections/{jobs,budgets}.py`
  - `bp/api/routes/{activity,costs,tasks}.py`
  - `tests/jobs/**`, `tests/api/test_{activity,costs,tasks}.py`, `tests/plugins/jobs.py`
- **Edits**: `bp/api/lifespan.py` (recover, start lanes and scheduler, `jobs.maintenance.register`; add-only)
- **Scope** (S§2 Jobs, D6, A§2.3, A§4, C§8)
  - Revision `pr09_jobs`: `jobs`, `job_stages`, `job_batches`, `blocklist`, `usage_ledger`, `scheduled_tasks` (A§3.3).
  - Every `JobType` and payload model (C§8.1–8.2), so later PRs can enqueue before handlers exist.
  - Queue API (C§8.3): `enqueue`, `enqueue_generate`, `cancel`, `pause`, `resume`, `retry` (`fromScratch`), `set_priority`, `remove`, `recover`, `run_inline` (CLI), `is_blocklisted`, handler registry.
  - Worker lanes `media`/`probe`/`system`, atomic claim, per-resource `anyio.CapacityLimiter` (`ffmpeg`, `transcription`, `translation`) resized on `settings.updated` (A§2.3).
  - State machine (A§4.2), dedupe keys (A§4.9), priorities, cancellation and pause checkpoints with grace timeout (A§4.7), retries with `retry_delays_s` and `max_attempts`, error codes (A§4.8), blocklist semantics.
  - `JobContext` implementation (C§8.4): work dir, snapshot, throttled progress + ETA, stages and batches persistence, `checkpoint`, `resource`, `ensure_budget`, `record_usage`, `warn`.
  - Crash recovery at start-up (A§4.6 steps 1–2); graceful shutdown returning jobs to `queued` (A§2.2).
  - Events: `job.*`, `cost.updated`, `budget.cap_reached`, `task.started/finished` (C§9).
  - Scheduler + scheduled-task registry with persisted state and "run now" (A§2.3 table); task `cleanup` (work dirs per A§4.11, and job history older than `jobs.history_retention_days`) and the internal `budget_window` check (auto-resume; not a scheduled task, A§2.3).
  - Cost ledger and budgets (A§4.10, S§5 cost control): `CostService.check/record`, per-job/daily/monthly caps in local time (`TZ`), `pause_on_unknown_price`, `auto_resume`, `overrideBudget`.
  - Settings sections `jobs` and `budgets` (A§6.2).
  - Endpoints (C§13.1, owner 09): `/system/tasks*`, `/queue`, `/history`, `/jobs/{id}` and actions, `/jobs/bulk`, `/blocklist*`, `/costs/summary`, `/costs/ledger`.
- **Provides**: job tables, `JobType`/payloads, queue API, `JobContext`, `register`/`register_task`, `CostService`, Activity and cost endpoints, `jobs` and `budgets` sections, job events.
- **Consumes**: PR-03 DB, settings, events, lifespan.
- **Acceptance**
  1. Two `media` workers run two jobs at once; a third waits; a `probe` flood does not delay `generate` claims.
  2. Killing the process with jobs running and restarting re-queues them; completed stages and batches stay completed.
  3. Cancel of a running job is acknowledged at the next checkpoint and, after `cancel_grace_s`, forced; work dir kept.
  4. A transient error re-queues with the configured delay until `max_attempts`, then `failed` with `error_code`.
  5. Duplicate enqueue returns the existing job with `created=false`.
  6. A job whose next batch would exceed the daily cap pauses with `budget_daily`, publishes `budget.cap_reached`, and auto-resumes after the day rolls over (frozen clock).
  7. `job.progress` events are throttled to ≤ 2/s per job; ETA is null below 5 %.
  8. Scheduled tasks run at their interval, never twice at once, and "run now" enqueues immediately.
  9. All endpoints return 401 without a key; paging follows A§10.
  10. Migration up/down passes on both databases.
  11. `cleanup` deletes terminal jobs whose `finished_at` is older than `jobs.history_retention_days` (frozen clock), keeps newer and non-terminal ones, and leaves their ledger rows with `job_id` null.
- **Required tests**: `test_lesson7_completed_batches_survive_restart`, `test_lesson10_budget_cap_pauses_job`, `test_lesson10_unknown_price_pauses_when_configured`; state-machine table test; dispatcher claim race (two dispatchers); limiter resize; scheduler; cleanup size cap and history pruning; a second "all languages" (`language` NULL) blocklist row for the same path is rejected on SQLite and PostgreSQL (A§3.3 partial unique index); endpoint tests.

---

### PR-10 — feat: generation pipeline, outputs and CLI

- **Issue** #11 · **Branch** `feature/11-generation-pipeline` · **Deps** 03, 05, 06, 07, 08, 09 · **UX review** no
- **Owned paths**
  - `bp/pipeline/{models,runner,context,select,language,outputs,cuestore,jobs,cli}.py`, `bp/pipeline/stages/**` except `stages/fuse.py` and `stages/transliterate.py`
  - `bp/db/models/pipeline.py`, `bp/db/migrations/versions/pr10_pipeline.py`
  - `bp/settings/sections/{languages,media_management}.py`
  - `bp/api/routes/{generate,probe,outputs,cuesets,filesystem}.py`
  - `tests/pipeline/test_{runner,select,language,outputs,cuestore,stages,resume,cli}.py`, `tests/api/test_{generate,probe,outputs,cuesets,filesystem}.py`, `tests/plugins/pipeline.py`
- **Edits**: `bp/api/lifespan.py` (`pipeline.jobs.register`; add-only), `bp/api/testers.py` (testers for `transcription` and `translation`; add-only), `bp/api/routes/system.py` (fill `transcription_leaves_local_network`), `bp/cli.py` (`probe`, `generate`; add-only)
- **Scope** (S§3, S§4, S§6 Files, A§4–5, C§6)
  - Revision `pr10_pipeline`: `probe_results`, `cue_sets`, `cues`, `generated_files` (A§3.3).
  - Runner (C§6.1–6.3): `GENERATE_STAGES`, `STAGE_WEIGHTS`, explicit `STAGES` dict, `StageContext` wrapping `JobContext`, `PipelineSnapshot` (secrets stripped), `WorkDir` with atomic artefact writes; unregistered stages (`fuse`, `transliterate`) marked `skipped`; resume rules A§4.6 steps 3–4.
  - Stages (A§4.3): `probe` (store `probe_results`), `select` (`resolve_language`, gate, `build_plan` with the non-hybrid source kinds; `hybrid` treated as unavailable until PR-18), `transcribe` (audio, chunks as batches, hallucination filter hook), `acquire` (embedded, sidecar, OCR; native reference track when `reference_mode`), `segment`, `clean`, `translate` (budget check per batch, `LlmTranslator`, batches in `job_batches`), `verify` (`pipeline.verify`, review-model re-translation, permanent failure on unresolved cues per D-A10, cue set persisted with flags `source_fixed`, `contamination_suspect`, `sdh_stripped`, `music` and `original_text`), `render` (inline via `renderer.inline`; column via a lazy import of `parlarr.renderer.column` and `renderer.fonts` so PR-20 needs no pipeline edit; until PR-20 merges a column request fails permanently with code `layout_unavailable`; SRT fallback when `media_management.srt_fallback`), `write` (A§5).
  - Source priority chain (S§4 items 2–6): availability rules of A§4.4; disabled kinds never used; forced kind/track from payload; no silent fallback after `select` (D-A9); `source_unavailable` lists every kind's reason.
  - Title-level lookups without a PR-12 dependency (C§6.7): `pipeline.select` defines `TitleOverrides` (language override, original language, title and connection `source_priority_override`, layout override) and `set_title_override_lookup()`; the default lookup returns no overrides. PR-16 registers the library implementation (D-A4).
  - Output writing (A§5): naming patterns with `{base}`, `{lang}`, `{lang3}`, `{layout}`, `{native}`; layout `inline`/`column`/`both`; overwrite policy (`never` default, `own_files`, explicit regenerate); atomic writes; `generated_files` registry with sha256 and video size/mtime; `delete_output` and `rename_outputs` (used by PR-13); `output.written`/`output.deleted` events.
  - Bazarr hook point: `build_plan(…, bazarr: BazarrLookup | None)` with `None` from PR-10; PR-13 supplies the implementation.
  - Cue store (`save_cue_set`, `load_cues`), re-render jobs (`from_cue_set_id`: only `render` and `write`).
  - Settings sections `languages` (native language, learning languages with per-language transliteration toggle, scheme, order; S§7) and `media_management` (roots, mappings, patterns, overwrite, cleanup; S§9 Media Management).
  - Endpoints (owner 10): `POST /generate`, `GET /probe`, `/outputs*`, `/cuesets` (list, get, cues with `filter=review`), `GET /filesystem` (D-A13).
  - Testers for `POST /settings/transcription/test` and `/settings/translation/test`; `SystemStatus.transcription_leaves_local_network`.
  - CLI (C§16): `parlarr probe <video>` and `parlarr generate <video> [--language] [--layout] [--source] [--regenerate] [--dry-run] [--yes] [--json]` via `jobs.queue.run_inline` with a progress line; `--dry-run` prints plan + cost estimate (S§1 lesson 10).
  - Every stage logs with `log_context`, reports progress (`batch 3/8`, `transcribing 42%`) and can be retried alone (resume from the failed stage; S§3).
- **Provides**: pipeline tables, generate/probe job handlers, `TitleOverrides` hook, `BazarrLookup` protocol, `write_outputs`/`delete_output`/`rename_outputs`, cue store, `output.*` events, sections `languages` and `media_management`, generate/probe/outputs/cuesets/filesystem endpoints, CLI `probe`/`generate`.
- **Consumes**: PR-05 logic and renderer, PR-06 sources and synth media, PR-07 transcription, PR-08 translation and cost, PR-09 jobs and budgets, PR-03 settings, events, auth.
- **Acceptance**
  1. `parlarr generate <synthetic.mkv> --language fr` with the mock LLM writes `<base>.fr.learn.ass` next to the video; the file has lines A, C, D per cue with per-word colours.
  2. With only a forced French track and Whisper configured (mock), `select` rejects the track with the forced reason and uses `whisper`; with Whisper disabled the job fails `source_unavailable` listing both reasons.
  3. Killing the server process mid-`translate` (subprocess, SIGKILL) and restarting resumes from the first incomplete batch; completed batch files are not re-requested (mock request count).
  4. Two jobs on different videos never write into each other's work dirs; a failed job keeps its dir, a completed one removes it.
  5. Overwrite rules: existing foreign file → `output_exists`, untouched; own unmodified file + `own_files` → replaced; own modified file → `output_modified`, untouched.
  6. `layout=both` writes both pattern files; `srt_fallback` writes a plain SRT; `layout=column` with a fake column module injected dispatches to it, without it fails `layout_unavailable`.
  7. `--dry-run` prints the source plan and a cost estimate and makes no LLM request.
  8. `POST /generate` with a path outside `library_roots` → 403 `path_not_allowed`; `GET /filesystem` lists directory names but video files only inside roots.
  9. A budget cap reached before batch 2 pauses the job; resuming continues at batch 2.
  10. Migration up/down passes on both databases; all endpoints have auth tests.
- **Required tests**: `test_lesson1_select_skips_forced_track`, `test_lesson2_ocr_used_only_when_enabled`, `test_lesson4_source_fixed_flag_and_original_text_persisted`, `test_lesson7_work_dirs_isolated_per_job`, `test_lesson7_resume_after_kill`, `test_lesson10_dry_run_prints_estimate`; stage-by-stage tests with fakes; output-policy table test; a second current cue set for the same `(video_path, language)` is rejected on SQLite and PostgreSQL (A§3.3 partial unique index); CLI tests; endpoint tests.

---

### PR-11 — feat: Activity UI

- **Issue** #12 · **Branch** `feature/12-activity-ui` · **Deps** 04, 09 · **UX review** yes
- **Owned paths**: `frontend/src/features/activity/**`, `frontend/src/components/JobDrawer.tsx` (replaces PR-04's placeholder, `03-ui.md` §4.4), `frontend/src/i18n/en/activity.json`, `e2e/mocks/{handlers,fixtures}/activity.ts`, `e2e/screens/activity.spec.ts`
- **Edits**: `frontend/src/api/schema.d.ts` (regenerated)
- **Scope** (S§9 Activity, S§5 running cost, C§13.1 Activity endpoints, `03-ui.md`)
  - Queue: table of `media` lane jobs (and a lane switch), live per-stage progress bars and overall ETA from `job.progress`, stage list with status, cancel, pause/resume (with budget override for `budget_job`/`price_unknown`), priority change, bulk actions.
  - History: terminal jobs with filters (status, type, title/path, since), duration, cost, warnings, error message; job detail drawer (stages, batches, usage).
  - Failed and Blocklist pages (`03-ui.md` §5.10, D-U2): failed jobs with retry (resume or from scratch); blocklist list, add and remove.
  - Cost display: running cost per job, today/month totals vs caps (`/costs/summary`), paused-by-budget banner from `budget.cap_reached`, and the Costs page (summary, by model, ledger from `/costs/ledger`).
- **Provides**: Activity pages.
- **Consumes**: PR-04 shell, client, WebSocket hook; PR-09 endpoints and events.
- **Acceptance**
  1. A mocked `job.progress` stream moves the matching row's bar and ETA without refetching.
  2. Cancel, pause, resume, retry and priority actions call the documented endpoints and reflect the returned state.
  3. A budget-paused job shows its reason and offers resume with override.
  4. Today/month totals and caps render from `/costs/summary`.
  5. Screenshots at both sizes and themes; keyboard operable; all strings keyed.
- **Required tests**: Vitest for queue row updates, actions and cost widgets; Playwright screenshot specs (queue with running jobs, history, failed, blocklist, costs, budget-paused state).

---

### PR-12 — feat: Sonarr and Radarr integration and library sync

- **Issue** #13 · **Branch** `feature/13-arr-integration` · **Deps** 03, 09 · **UX review** no
- **Owned paths**
  - `bp/integrations/{connections,arr,webhooks,subscribers}.py`
  - `bp/library/{sync,targets,arr_webhooks,jobs}.py`
  - `bp/db/models/library.py`, `bp/db/migrations/versions/pr12_library.py`
  - `bp/api/routes/{connections,library,webhooks_arr,mediacover}.py`
  - `tests/integrations/test_{connections,arr,subscribers}.py`, `tests/library/test_{sync,targets,arr_webhooks}.py`, `tests/api/test_{connections,library,webhooks_arr,mediacover}.py`, `tests/mocks/{arr,arr_library}.py`, `tests/plugins/arr.py`, `tests/fixtures/webhooks/{sonarr,radarr}/**` (invented payloads)
- **Edits**: `bp/api/lifespan.py` (`library.jobs.register`, `integrations.subscribers.start`; add-only), `bp/api/testers.py` (`connection_health` in `HEALTH_SOURCES`, C§10; add-only)
- **Scope** (S§7 Library sync, S§8 Sonarr/Radarr inbound and outbound, A§6.3, C§11.1–11.2, C§12 sync/targets, C§15.1)
  - Revision `pr12_library`: `connections`, `series`, `seasons`, `episodes`, `movies`, `media_files` with override columns `language_override`, `layout_override`, `source_priority_override` (D-A6). No tracks table (D-A3: track data is `probe_results`).
  - Connections store and kind registry `KINDS` (sonarr, radarr; Test and PUT merge stored secrets only for an unchanged URL origin, A§7; `SonarrConfig`/`RadarrConfig` of C§11.1 including `source_priority_override` with a `None` default, which PR-18 only gives its widget), CRUD, schema, Test (saved and unsaved with secret merge), root folders, webhook info (`?apikey=` URL) endpoints (C§13.1 owner 12); secrets masked as in A§7; `connections.changed`.
  - Sonarr/Radarr API v3 clients (multiple instances, `X-Api-Key`, `core.http` policy per connection): system status, series/episodes/episode files, movies/movie files, root folders, tags, quality profiles, rescan command, media covers.
  - Sync (C§12): full and incremental, scheduled task `library_sync` (6 h), `POST /library/sync`; original language, mediaInfo audio/subtitle languages, tags, quality, paths mapped and resolved (A§8); unmappable files recorded as errors; `library.sync_started/finished`, `library.item_changed`.
  - Library read endpoints: `/movies`, `/movies/{id}`, `/series`, `/series/{id}` (with `TitleBase.flags` and `EpisodeResource.generation` declared with empty defaults per D-A15), `/library/search`, `/mediacover/{kind}/{id}/{type}` (cached in `/config/cache/mediacover`).
  - Title-based generation `POST /library/generate` (`resolve_targets`, `enqueue_targets`; D-A12) with blocklist and priority rules.
  - Webhooks `POST /api/v1/webhook/sonarr|radarr` (C§15.1): Test, Download (import/upgrade → single-item sync, `media.imported`), Rename and file/title Delete (library rows updated); 1 MB limit; unknown events accepted=false; paths validated (422 `path_not_allowed`, file name only in logs); idempotent. Output renames/deletes on these events are added by PR-13 (needs PR-10).
  - Rescan after outputs are written: subscriber on `output.written` triggers the owning connection's rescan when `rescan_after_write`.
  - `tests/mocks/arr.py`: mock Sonarr and Radarr v3 APIs with an invented library.
- **Provides**: library tables and override columns, connections API and `KINDS`, *arr clients, sync service and task, library endpoints, `POST /library/generate`, *arr webhooks, `library.*`/`media.imported`/`connections.changed` events, *arr mock.
- **Consumes**: PR-09 queue (enqueue generate/library_sync), PR-03 auth, settings, events; `media_management` paths through the settings service (section owned by PR-10; until it exists, sync uses no mappings and rejects all paths with a clear error).
- **Acceptance**
  1. Two Sonarr and one Radarr mock instances sync fully; a second run is incremental (only changed items written).
  2. Paths are mapped and must resolve inside library roots; others are reported, not stored.
  3. Test returns `CheckResult` ok for a valid key, failure with a redacted message for a wrong key; a link-local URL is refused unless allowed. `connection_health()` (registered in `HEALTH_SOURCES`) returns `ok` for the valid connection, `error` with the redacted message for the wrong key, and nothing for a disabled connection. With a second enabled connection whose mock server accepts the request and never answers, `connection_health()` returns within 10 s (patched 8 s timeout): the hanging connection gets an `error` entry with `source="connection:<name>"` and the other connection still reports `ok`.
  4. A Download webhook for a new episode file syncs that item, publishes `media.imported`, and answers `action="synced"`; Grab answers `accepted=false`; a payload > 1 MB → 413.
  5. `output.written` for a file of a Sonarr series triggers one rescan call on that instance.
  6. `POST /library/generate` for a series enqueues one generate job per episode file, skipping blocklisted ones (reported in `skipped`).
  7. Connection secrets are write-only (null + `apiKeySet`).
  8. Migration up/down passes on both databases.
- **Required tests**: mock-server integration tests for sync (full, incremental, multi-instance), webhook table test for every event type, path validation, rescan subscriber, connections CRUD/Test with secret merge, mediacover cache, auth tests.

---

### PR-13 — feat: Bazarr, media servers, notifications and command API

- **Issue** #14 · **Branch** `feature/14-bazarr-mediaservers-notifications` · **Deps** 10, 12 · **UX review** no
- **Owned paths**
  - `bp/integrations/{bazarr,mediaservers,notifications}.py`
  - `bp/library/commands.py`
  - `bp/api/routes/{webhooks_bazarr,command}.py`
  - `tests/integrations/test_{bazarr,mediaservers,notifications}.py`, `tests/library/test_{commands,arr_outputs}.py`, `tests/api/test_{webhooks_bazarr,command}.py`, `tests/mocks/{bazarr,mediaservers,notify,smtp}.py`, `tests/plugins/integrations.py`, `tests/fixtures/webhooks/bazarr/**`
- **Edits**: `bp/integrations/connections.py` (append kinds to `KINDS`), `bp/integrations/subscribers.py` (media-server refresh, notifications), `bp/library/arr_webhooks.py` (outputs follow Rename/Delete), `bp/pipeline/stages/select.py` and `bp/pipeline/stages/acquire.py` (pass the Bazarr lookup; `acquire` fetches the subtitle it returns)
- **Scope** (S§8, C§11.3–11.5, C§15.2, C§13.1 owner 13)
  - Bazarr client (`X-API-KEY`): read available subtitles for a file, trigger a search for the original language; `BazarrLookup` implementation `integrations.bazarr.BazarrLookupImpl` (layer 3; its tests live in `tests/integrations/test_bazarr.py`) used by `select` and `acquire` (A§4.4 `bazarr` kind with `search_on_missing`).
  - Bazarr post-processing: `POST /api/v1/webhook/bazarr` (JSON or form; path mapped and validated; new original-language subtitle → enqueue (re)generation preferring Hybrid, LOW priority), `GET /api/v1/integrations/bazarr/command` returning the ready-to-paste `sh -c 'curl …'` command with the Bazarr placeholders as standalone arguments (C§15.2).
  - Media servers Jellyfin, Emby, Plex: refresh the item (or its library path) after `output.written`, with `map_to_remote` per connection.
  - Notifications: generic webhook, Discord, Telegram (`api_base_url` configurable), ntfy, Gotify, email (stdlib `smtplib`), Apprise URL list delivered through an Apprise API server (C§11.1; no `apprise` library dependency); events job done, job failed, budget cap hit, new recommendations (`NotificationEvents` toggles); bodies redacted.
  - Command API `POST /api/v1/command` (C§13.2 union: Generate, Regenerate, Probe, LibrarySync, RunTask, CancelJob), remote paths mapped.
  - Connection Test for every new kind through `POST /connections/test` and `/connections/{id}/test` (S§8 "each with test button").
  - Outputs on *arr events (C§15.1, A§5 steps 5–6): Rename → `pipeline.outputs.rename_outputs`; file/title Delete with `delete_outputs_with_media` and `deleteReason != "upgrade"` → delete own outputs; upgrade → outputs become out of date.
  - Mocks: Bazarr API, Jellyfin/Emby/Plex refresh endpoints, notification sinks (capture requests).
- **Provides**: connection kinds bazarr, jellyfin, emby, plex, webhook, discord, telegram, ntfy, gotify, email, apprise; Bazarr lookup; Bazarr and command endpoints; notification and refresh subscribers.
- **Consumes**: PR-12 connections, subscribers, webhooks; PR-10 outputs, select hook, generate enqueue; PR-09 events.
- **Acceptance**
  1. The Bazarr command endpoint returns the `sh -c` command of C§15.2 containing the instance URL, URL base, API key and the Bazarr placeholders as standalone arguments. A test replicates Bazarr's `pp_replace` (shlex split, whole-argument placeholder replacement, empty values dropped, double quotes stripped from both ends of each argument), runs the argument list with `shell=False` and a stub `curl` on `PATH`, using hostile paths (spaces, `'`, `"`, `$`, backticks, `$(...)`) and an empty `{{provider}}`, and shows the recorded `video`/`subtitle` values equal the paths and nothing else ran (SEC-26). Posting the equivalent request with a mapped path enqueues generation; a path outside roots → 422.
  2. `select` with an enabled Bazarr connection and no local text track asks Bazarr, triggers a search when missing, and rediscovers the sidecar.
  3. `output.written` triggers exactly one refresh per enabled media server with the mapped server path.
  4. Each notification kind delivers to its mock for job completed/failed, budget cap and new recommendations according to toggles; secrets never appear in bodies.
  5. Each new kind's Test returns `CheckResult` ok/failed against mocks.
  6. Command API: every command name works; `Generate` with a remote path maps and validates it.
  7. Sonarr Rename moves own outputs to the new base name; a modified output is left alone and only unregistered.
- **Required tests**: per-kind client tests against mocks; Bazarr webhook (form and JSON); command union table test; rename/delete outputs; notification toggles; redaction of notification bodies; auth tests.

---

### PR-14 — feat: Settings UI

- **Issue** #15 · **Branch** `feature/15-settings-ui` · **Deps** 03, 04 · **UX review** yes
- **Owned paths**: `frontend/src/features/settings/**` (schema form renderer, built-in widgets, `tabs/general.tsx`) except the widget and tab files listed under PR-18, PR-21 and PR-23, `frontend/src/i18n/en/settings.json`, `e2e/mocks/{handlers,fixtures}/{settings,connections}.ts`, `e2e/screens/settings.spec.ts`
- **Edits**: `frontend/src/api/schema.d.ts` (regenerated)
- **Scope** (S§9 Settings tabs, D9, A§6.1)
  - Schema-driven forms from `GET /api/v1/settings/schema`: one page per tab, sections ordered by `x-order`, groups (`x-group`), "Show advanced" (`x-advanced`), conditional fields (`x-show-if`), units (`x-unit`), restart-required notice (`x-restart`), labels/help from i18n keys `settings.<section>.<field>.label|help` with schema fallback.
  - Built-in widgets: text, number, boolean, enum, `textarea`, `prompt` (template editor with variable list), `path-list` and `path-mappings` (with a folder picker using `GET /api/v1/filesystem`), `price-table`, `language`, `language-list`, `learning-languages` (ordered, per-language transliteration toggle and scheme), `string-list`, `key-value`; secret fields (`x-secret`: shows "set"/"not set", replace, clear); unknown `x-widget` falls back to the plain input for its type. Widgets and tab extensions are discovered from `features/settings/widgets/<x-widget>.tsx` and `features/settings/tabs/<tab>.tsx` (`03-ui.md` §7), so PR-18, PR-21 and PR-23 add files without editing PR-14's.
  - Tabs fully delivered here: General (incl. API key show/copy/regenerate via `/auth/apikey/regenerate`, credentials change via `/auth/credentials`, auth method, backups and update settings), Languages, Media Management, Transcription (with the privacy notice when audio would leave the LAN, S§5), Translation (providers, models, prompts, budgets, price table), Connect (connection lists per category from `/connections` and `/connections/schema`: add/edit/delete, enable, Test with secret merge, webhook URL copy, and the Bazarr card's copyable post-processing command block from `GET /integrations/bazarr/command`, a §2.3 soft dep on PR-13), UI (theme, date formats). Sources, Output & Style and Transliteration tabs render generically here and get their custom widgets in PR-18, PR-21, PR-23.
  - Test buttons (`POST /settings/{section}/test`, connection tests) showing `CheckResult` messages.
  - Unsaved-change guard (route leave and tab switch), save/discard, validation errors mapped from `details[].loc`.
- **Provides**: schema form renderer, widget and tab discovery, Settings pages, Connect tab.
- **Consumes**: PR-03 settings and auth endpoints; C§13 contracts for connections, filesystem and testers (mocked in tests; real once PR-10/12/13 merge).
- **Acceptance**
  1. Every tab renders from a mocked schema containing all sections of A§6.2; adding a section to the mock adds it to its tab with no code change.
  2. Secret fields never display a value; saving without touching a secret omits it from the PUT; clearing sends `""`.
  3. Test buttons show success and failure messages from `CheckResult`.
  4. Navigating away with unsaved changes asks for confirmation.
  5. Validation errors from a 422 appear next to the right fields.
  6. The privacy notice appears when the transcription base URL is a public host.
  7. Connect: add a Sonarr connection, Test, save; webhook URL copy shows `?apikey=`. With a mocked `BazarrCommandInfo` the Bazarr card shows the copyable command and its variables; when the route answers 404 the block is hidden.
  8. Screenshots for every tab at both sizes and themes; keyboard operable; strings keyed.
- **Required tests**: Vitest for the form renderer (each widget, `x-show-if`, secrets, errors), unsaved guard, Connect list; Playwright screenshot specs for all tabs.

---

### PR-15 — feat: System pages, logs, backups and updates

- **Issue** #16 · **Branch** `feature/16-system-pages` · **Deps** 03, 04, 09 · **UX review** yes
- **Owned paths**
  - `bp/jobs/maintenance/{backup,updates}.py`
  - `bp/api/routes/{health,logs,backups,updates,restart}.py`
  - `frontend/src/features/system/**`, `frontend/src/i18n/en/system.json`, `e2e/mocks/{handlers,fixtures}/system.ts`, `e2e/screens/system.spec.ts`
  - `tests/jobs/test_{backup,updates}.py`, `tests/api/test_{health,logs,backups,updates,restart}.py`
- **Edits**: `bp/api/lifespan.py` (staged-restore step 2, `backup`/`update_check` task registration; add-only)
- **Scope** (S§9 System, S§10 backups, S§12 versioning, A§11, A§2.2)
  - Status page: versions, platform, Docker flag, DB type/revision, ffmpeg capabilities incl. libass, tesseract, local whisper availability (`/system/status`), backend reachability (`GET /system/health` returning cached `HealthCheck`s from the background refresher specified under `HealthCheck` in C§13.2: PR-15's fixed checks plus every configured `SECTION_TESTERS` entry and every `HEALTH_SOURCES` entry of `api/testers.py` (C§10), 5-minute and change-triggered refresh, 10 s per-check timeout; connection checks appear once PR-12 registers `connection_health`, a §2.3 soft dep), disk usage of `/config/work`.
  - Tasks page: scheduled tasks with interval, last/next run, enable toggle, "Run now" (`/system/tasks*` from PR-09), live `task.*` events.
  - Logs: `GET /system/logs` (parse JSON log files; filter level, text, `jobId`; paging), file list and download (`text/plain` attachment); viewer with live tail via polling.
  - Backup/Restore (A§11): manual and scheduled `backup` task (`general.backup_interval_days`, retention), SQLite online backup or PostgreSQL JSON export, list/download/delete, restore from a stored backup or upload (≤ 2 GB) with zip-slip-safe validation (allowed member names only, no absolute paths, `..` or symlinks, manifest and `dbRevision` ≤ head), staged to `/config/restore/pending.zip` and applied at next start; UI warns backups contain secrets.
  - Restart `POST /system/restart` (shutdown sequence + `os.execv`; D-A11).
  - Updates: `update_check` task against GitHub Releases for `signal15/parlarr` (through `core.http`), SemVer comparison with `__version__`, changelog link; `general.update_check` toggle.
- **Provides**: health, logs, backups, restore, restart, updates endpoints and tasks; System pages.
- **Consumes**: PR-03 status, logging, lifespan; PR-09 scheduler and tasks endpoints; PR-04 shell.
- **Acceptance**
  1. A backup zip contains `manifest.json` and `parlarr.db`; restoring it after a restart brings back settings and the API key.
  2. A crafted zip with `../evil`, an absolute path, a symlink or an unknown member is rejected with 422 and nothing is staged.
  3. Log viewer filters by level, text and job id; downloaded log files contain no registered secrets.
  4. "Run now" enqueues the task and the page shows it running then finished.
  5. Update check reports a newer release from a mocked GitHub API and links to its changelog; disabled when `update_check` is off.
  6. Restart returns 202 and the process re-executes (test with a patched `os.execv`).
  7. Screens for Status, Tasks, Logs, Backup, Updates at both sizes and themes; keyboard operable; strings keyed.
  8. `GET /system/health` makes no outbound request (served from the cache); a tester that hangs yields an `error` entry after 10 s (frozen clock / patched timeout) without delaying other checks, and a `HEALTH_SOURCES` entry that hangs or raises yields an `error` entry whose `source` is its dict key; a `settings.changed` event triggers one debounced refresh.
  9. Restore rejects a zip bomb (declared total above 8 GB or above free space, and a member whose real size exceeds its declared size, aborted while extracting with the staging removed) and a `parlarr.db` that fails `PRAGMA integrity_check` or lacks `alembic_version`, `app_state` or `users` (A§11, SEC-60).
- **Required tests**: `lesson8: status page warns when libass is missing` (Vitest, mocked status); health cache, timeout and refresh tests; zip-slip and zip-bomb tests; restored-DB validation tests; backup/restore round-trip on SQLite; log parsing; update check with a mocked GitHub API; auth tests; screenshot specs.

---

### PR-16 — feat: Library and title detail UI

- **Issue** #17 · **Branch** `feature/17-library-ui` · **Deps** 04, 10, 12 · **UX review** yes
- **Owned paths**
  - `bp/api/routes/{titles,mediafiles,render}.py`, `bp/library/overrides.py`
  - `frontend/src/features/{library,title}/**`, `frontend/src/components/GenerateDialog.tsx` (`03-ui.md` §4.5), `frontend/src/i18n/en/{library,title}.json`, `e2e/mocks/{handlers,fixtures}/{library,title}.ts`, `e2e/screens/{library,title}.spec.ts`
  - `tests/api/test_{titles,mediafiles,render}.py`, `tests/library/test_overrides.py`
- **Edits**: `bp/library/jobs.py` (register the `TitleOverrides` lookup with `pipeline.select.set_title_override_lookup`; add-only), `frontend/src/app/Header.tsx` (wire the search box; one handler)
- **Scope** (S§9 Library and Title detail, S§4 language override, S§6 per-title layout, S§7 badges display, C§13.1 owner 16)
  - Backend: `PUT /movies/{id}`, `PUT /series/{id}` (`TitleOverridesUpdate`: language, layout, source priority; only fields present change), `PUT /movies/editor`, `PUT /series/editor` (bulk), `GET /mediafiles/{id}` (`MediaFileDetail`), `POST /cuesets/{id}/render` (`RenderRequest` → re-render job with `from_cue_set_id`, only `render` and `write`; P3); `library/overrides.py` implementing the `TitleOverrides` lookup (title override, connection `source_priority_override`, original language) and registering it so `select`/`resolve_language` honour overrides.
  - Movies and Series pages: poster, table and overview views; filters (language, monitored, flag, text-track availability, generation status), sort, search, paging; bulk select with Generate (`POST /library/generate`), set language/layout override (editor endpoints); badges from `TitleFlags` (full text track / forced-only / image-only / none, needs Whisper, generated, out of date; data filled by PR-17, rendered when present); posters via `/mediacover` with `apikey`.
  - Top search: `GET /library/search` results navigate to title detail.
  - Title detail (movie; series with seasons and episodes): files; detected tracks with gate verdicts and reasons (`GET /probe`); chosen source chain and fallbacks (`SourcePlan`); generated outputs with status and delete (`/outputs`); cost and history (`/history?videoPath=`); buttons Generate, Regenerate (`regenerate=true`), Change source (pick kind/track → `POST /generate` with `source`/`track`), Change layout (sets `layout_override`, then re-renders the current cue set with `POST /cuesets/{id}/render`); language override; an Overrides panel (language, layout, source priority; PR-18 adds the source-priority widget).
- **Provides**: title override endpoints and lookup, the re-render endpoint used by PR-19, Library and title detail pages, the title-detail layout PR-18 extends.
- **Consumes**: PR-12 library endpoints, PR-10 probe/outputs/cuesets/generate, PR-09 history, PR-04 shell.
- **Acceptance**
  1. Setting `languageOverride=fr` on a title changes the language `GET /probe` resolves for its file; clearing it restores the default.
  2. Bulk editor sets layout override on 3 movies in one request.
  3. Library views switch between poster/table/overview and persist the choice (`ui.library_view`); filters and search narrow the list.
  4. Title detail shows a rejected forced track with its reason and the chosen source chain.
  5. Generate, Regenerate and Change source send the documented requests; the job appears in Activity.
  6. Change layout stores the override and, when a current cue set exists, enqueues a re-render job that writes only the new layout's outputs (no LLM request).
  7. Badges render for each `TextTrackStatus` and `GenerationStatus` value from mocked flags.
  8. Screens at both sizes and themes; keyboard operable; strings keyed.
- **Required tests**: backend endpoint tests (auth, validation, editor partial updates, re-render job), override lookup test through `resolve_language` and `effective_priority`; Vitest for views, filters, badges, detail actions; `lesson1: title detail shows why a track was rejected`; screenshot specs.

---

### PR-17 — feat: flagging, recommendations and auto-generate rules

- **Issue** #18 · **Branch** `feature/18-recommendations` · **Deps** 04, 10, 12 · **UX review** yes
- **Owned paths**
  - `bp/library/{flags,recommend,rules,estimates,probe_on_change}.py`
  - `bp/db/models/rules.py`, `bp/db/migrations/versions/pr17_rules.py`
  - `bp/api/routes/{recommendations,rules,estimate}.py`
  - `frontend/src/features/recommendations/**`, `frontend/src/i18n/en/recommendations.json`, `e2e/mocks/{handlers,fixtures}/recommendations.ts`, `e2e/screens/recommendations.spec.ts`
  - `tests/library/test_{flags,recommend,rules,estimates,probe_on_change}.py`, `tests/api/test_{recommendations,rules,estimate}.py`
- **Edits**: `bp/library/jobs.py` (tasks `recommendations_refresh`, `auto_generate`; handlers; add-only), `bp/api/lifespan.py` (probe-on-change and import-rule subscribers; add-only), `bp/api/routes/library.py` (fill `flags`/`estimate`; `flag`, `textTrack`, `generation` filters)
- **Scope** (S§7 Flagging, Recommendations, Auto-generate rules, Manual search/add; C§12; A§5 step 7)
  - Revision `pr17_rules`: `auto_rules`, `recommendations`.
  - Flags (`compute_flags`): foreign (effective language ≠ native) or audio includes a learning language; `TextTrackStatus`, needs Whisper, `GenerationStatus` incl. out of date (A§5 step 7), blocklisted; exposed on movie/series resources and filters.
  - Probe on change: `library.item_changed` → enqueue `probe` jobs (LOW) so badges have track data (D-A3).
  - Estimates (`estimate_item`): cue count from duration/probe, translation cost via `translate.cost`, transcription time from history speed factor; `POST /estimate`.
  - Recommendations (`score` with the binding weights, `refresh`): exclusions, series aggregation, explanations per factor; `recommendations_refresh` task (12 h and after each sync / completed job); `recommendations.new` event; `GET /recommendations`.
  - Recommendations page: ranked list with score breakdown and explanations, cost/time estimates, filters (language, kind, min score, connection), one-click Generate and bulk Generate (`POST /library/generate`, NORMAL priority).
  - Auto-generate rules: CRUD, preview, run now (`/rules*`); scope by connection (library), language, tags, quality profile, kinds; triggers on import (`media.imported`) and/or scheduled (`auto_generate` task); budget guards (`max_cost_usd_per_item`, `max_items_per_run`, global caps); episode scope whole series / season / new episodes only; LOW priority, `requested_by=rule`, blocklist respected. UI under the Recommendations section ("Rules" tab).
  - Manual search/add: search by title (`/library/search`) or pick a file (`/filesystem`) and generate (`/library/generate` or `/generate`).
- **Provides**: flags and badges data, estimates, recommendations and rules APIs and tables, `recommendations.new`, Recommendations and Rules pages.
- **Consumes**: PR-12 library tables, endpoints, events; PR-10 probe results, outputs, generate; PR-09 queue, tasks; PR-08 cost.
- **Acceptance**
  1. A French film for an English user with French as learning language #1 and a full French text track scores language 30 + source quality 30 and shows an explanation for each factor.
  2. Titles with up-to-date outputs, active jobs or blocklist entries are excluded.
  3. Changing a video's mtime marks its output out of date in flags and in the list filter.
  4. A rule "on import, language fr, tag `learn`, new episodes only" enqueues a LOW job when a matching `media.imported` arrives and nothing for a non-matching tag; a rule run stops at `max_items_per_run` and skips items above `max_cost_usd_per_item`.
  5. Rule preview lists the targets without enqueueing.
  6. One-click Generate from the page enqueues and the row shows "queued".
  7. Migration up/down passes on both databases; endpoints have auth tests.
  8. Screens (recommendations, rule editor, manual add) at both sizes and themes; keyboard operable; strings keyed.
- **Required tests**: `test_lesson10_recommendation_includes_cost_estimate`; score weight table test; flags table test (each status); rule trigger and guard tests; probe-on-change; Vitest for list, breakdown, rule editor; screenshot specs.

---

### PR-18 — feat: Hybrid mode and source priority

- **Issue** #19 · **Branch** `feature/19-hybrid-mode` · **Deps** 13, 14, 16 (P1) · **UX review** yes
- **Owned paths**
  - `bp/translate/fusion.py`, `bp/pipeline/align.py`, `bp/pipeline/stages/fuse.py`
  - `frontend/src/features/settings/widgets/source-priority.tsx`, `frontend/src/features/settings/tabs/sources.tsx` (if needed), `frontend/src/i18n/en/sources.json`, `e2e/screens/settings-sources.spec.ts`
  - `tests/pipeline/test_{align,fuse,hybrid_select,fallthrough}.py`, `tests/translate/test_fusion.py`
- **Edits**: `bp/settings/sections/sources.py` (add `hybrid: HybridConfig`), `bp/pipeline/stages/__init__.py` (`STAGES[FUSE]`; add-only), `bp/pipeline/select.py` (hybrid availability and reference track), `bp/pipeline/stages/segment.py` (consume `fused.json`), PR-16's title-detail Overrides panel (`frontend/src/features/title/**`: embed the editor)
- **Scope** (S§3 stage 4, S§4, C§4.7, C§6.6, D-A8, D-A9)
  - Alignment `pipeline.align.align`: Whisper words to subtitle cues by time within `max_offset_ms`; cue boundaries follow the subtitles, timing refined from words; confidence = similarity of Whisper text and subtitle text.
  - Fusion prompt and `translate.fusion` (C§4.7): per cue both texts; keep spoken wording and Whisper timing, take spelling, names, slang, speaker dashes from the subtitle; batch size `sources.hybrid.batch_size`; budget check per batch; resumable batches.
  - `fuse` stage: artefacts `fuse/batch_NNN.json`, `fused.json`; per-cue `confidence`, `whisper_text`, `low_confidence` flag below `sources.hybrid.min_confidence`.
  - `select`: `hybrid` available when transcription works and an enabled text kind (embedded, sidecar, Bazarr, in list order) yields an accepted track, which becomes the reference; fallthrough in the configured order when transcription is unavailable (S§4 item 1).
  - Settings → Sources: drag-and-drop ordered list with per-source enable toggles (keyboard reordering too), quality-gate settings (keywords, cue ratio, language share) and OCR options presented in the tab; widget reused for per-library overrides (connection `source_priority_override` in the Connect form; the field itself is declared by PR-12 in `SonarrConfig`/`RadarrConfig`) and per-title overrides (title-detail Overrides panel).
- **Provides**: `fuse` stage, hybrid availability, `HybridConfig`, `SourcePriority` widget.
- **Consumes**: PR-13 Bazarr lookup and outputs, PR-10 pipeline, PR-08 providers, PR-07 transcription, PR-14 widget registry, PR-16 overrides panel and endpoint.
- **Acceptance**
  1. With Whisper (mock) and an accepted sidecar, the plan is `hybrid` with the sidecar as reference; with transcription down it falls through to `sidecar` (default order), and with a custom order to the first available kind.
  2. When Whisper skipped a sung passage, the hybrid output still contains those subtitle cues (with `low_confidence`).
  3. Names misheard by Whisper are taken from the subtitle text in fused cues (mock LLM asserts the prompt contains both texts).
  4. Each fused cue has a confidence in 0..1; cues below the threshold carry `low_confidence`.
  5. Killing during `fuse` resumes from the first incomplete batch.
  6. Reordering and toggling sources in Settings saves `sources.priority`; a disabled kind is never used, neither as primary nor as reference.
  7. Per-connection and per-title overrides take precedence in that order (A§4.4).
  8. Screens for the Sources tab and overrides editor at both sizes and themes; keyboard reordering works.
- **Required tests**: `test_lesson1_hybrid_reference_never_forced_track`, `test_lesson4_fusion_takes_names_from_subtitles`, `test_lesson5_hybrid_keeps_cues_whisper_skipped`, fallthrough matrix test, alignment unit tests, fusion schema validation, resume test, Vitest for the widget (drag, keyboard, toggles), screenshot specs.

---

### PR-19 — feat: cue review editor

- **Issue** #20 · **Branch** `feature/20-cue-review-editor` · **Deps** 16 · **UX review** yes
- **Owned paths**
  - `bp/api/routes/cue_edit.py`
  - `frontend/src/features/review/**`, `frontend/src/i18n/en/review.json`, `e2e/mocks/{handlers,fixtures}/review.ts`, `e2e/screens/review.spec.ts`
  - `tests/api/test_cue_edit.py`, `tests/pipeline/test_update_cue.py`
- **Edits**: `bp/pipeline/cuestore.py` (`update_cue`), `bp/pipeline/models.py` (add `CueUpdate` of C§13.2; add-only)
- **Scope** (S§9 cue review editor, C§13.1 owner 19)
  - `PUT /cuesets/{id}/cues/{index}` (`CueUpdate` merged and re-validated per brief §2; sets `edited`, clears `low_confidence`/`contamination_suspect`; updates `cue_sets.edited_at`; `cueset.updated` event).
  - The editor's "Re-render" uses `POST /cuesets/{id}/render` (PR-16).
  - Editor: list of low-confidence and source-fixed cues (`filter=review`), side by side source (original subtitle text), Whisper text and final cue; edit tokens, glosses (with token links), translit, natural line, timing; validation feedback; save per cue; "Re-render" button; out-of-date indicator after edits.
- **Provides**: cue edit endpoint, review editor.
- **Consumes**: PR-10 cue store, PR-16 re-render endpoint and title detail (its "Review N flagged cues" link opens the editor).
- **Acceptance**
  1. Editing a cue's natural line persists, marks it edited and clears `low_confidence`.
  2. An edit with a gloss pointing at a missing token is rejected with 422 and a field-level message.
  3. Re-render after an edit writes new outputs replacing the job's own files (explicit), and the title's outputs are no longer out of date.
  4. Screens at both sizes and themes; keyboard operable; strings keyed.
- **Required tests**: `test_lesson6_cue_update_rejects_bad_token_index`, `lesson4: editor shows original and fixed source text`, endpoint auth tests, edit-then-re-render test, Vitest for the editor, screenshot specs.

---

### PR-20 — feat: column layout renderer, fonts and RTL

- **Issue** #21 · **Branch** `feature/21-column-renderer` · **Deps** 05 · **UX review** no
- **Owned paths**: `bp/renderer/{column,fonts}.py`, `tests/renderer/test_{column,fonts}.py`, `tests/fixtures/fonts/**` (subsetted OFL fonts + `OFL.txt`), `tests/fixtures/golden/column/**`
- **Edits**: `bp/settings/sections/output_style.py` (add `fonts`, `embed_fonts`, `column_gap_px`, `row_gap_px`); fontTools is already a dependency (PR-01)
- **Scope** (S§6 Column mode, fonts, RTL; C§7 fonts/column)
  - `FontResolver`: font dirs (system Noto from the image, `/config/fonts`, test fonts), per-language and per-script overrides, `DEFAULT_FONTS` (Noto Sans, Noto Sans CJK, Noto Naskh Arabic, Noto Sans Hebrew, Noto Sans Thai, plus Indic/Georgian/Armenian/Ethiopic where packaged), measurement with fontTools against the exact font, bold/italic variants.
  - `render_column`: one column per token, gloss of its `lit` entries beneath (and translit), width = max(A, B, C) + gap, `\pos` placement, greedy wrap into rows within `max_width_pct`, rows centred and stacked, RTL scripts laid out right to left word by word without relying on player bidi.
  - `embed_fonts_section`: subset used glyphs and write the ASS `[Fonts]` section (uuencode-style ASS encoding) when `embed_fonts`.
  - Golden snapshots LTR (invented French-like text), RTL (invented Hebrew and Arabic), CJK (invented), with and without line B, with embedded fonts.
- **Provides**: `render_column`, `FontResolver`, `embed_fonts_section`, font fields of `output_style`.
- **Consumes**: PR-05 renderer base, style, section.
- **Acceptance**
  1. Golden column snapshots match byte for byte using only the committed test fonts.
  2. Every gloss sits under its token column, including one-to-many and many-to-one alignments.
  3. RTL cues place the first token at the right edge and proceed leftwards.
  4. Long cues wrap into multiple rows, none wider than `max_width_pct`.
  5. Embedded-font output contains a valid `[Fonts]` section that libass loads (render check skips without libass).
- **Required tests**: `test_lesson6_column_gloss_under_its_token`, measurement tests, wrap tests, RTL golden, embed round-trip (decode back to the subset), libass render smoke (skip without libass).

---

### PR-21 — feat: style settings and live preview

- **Issue** #22 · **Branch** `feature/22-style-preview` · **Deps** 10 (P2), 14, 20 · **UX review** yes
- **Owned paths**
  - `bp/renderer/preview.py`, `bp/api/routes/style.py`
  - `frontend/src/features/settings/widgets/{palette,font-map}.tsx`, `frontend/src/features/settings/tabs/output_style.tsx` (preview panel), `frontend/src/i18n/en/style.json`, `e2e/screens/settings-output-style.spec.ts`
  - `tests/renderer/test_preview.py`, `tests/api/test_style.py`
- **Edits**: none (widgets and tab extension are discovered)
- **Scope** (S§6 style settings and live preview, S§9 Output & Style, D13, C§7 preview, C§13.1 owner 21)
  - `render_preview` with ffmpeg + libass onto a frame from the selected title (`video_path`, `position_ms`) or a neutral background; `SAMPLE_CUES` (invented) per script group; cache in `/config/cache/preview` pruned to 200 MB.
  - `GET /style/palettes`, `GET /style/fonts`, `POST /style/preview` (`video_path` validated with `resolve_within(library_roots)`).
  - Output & Style tab: layout mode (inline/column/both), palette editor (presets incl. colour-blind-safe default and Classic; custom colours with live adjacent-distance and contrast warnings using the same metrics as D13), fonts per script (`font-map` widget with availability), sizes per line, outline/shadow, translucent backing box and opacity, vertical/horizontal margins, max width, embed fonts; live preview panel (debounced), title/frame picker (library search or file browser).
- **Provides**: preview function and endpoints, Output & Style tab, palette/font widgets.
- **Consumes**: PR-20 fonts/column, PR-05 style and inline, PR-14 registries, PR-10 `media_management` and `/filesystem`.
- **Acceptance**
  1. `POST /style/preview` returns a PNG for inline and column layouts (CI, with libass); without libass it returns a clear 503-style error and the test skips locally.
  2. A `video_path` outside library roots → 403 `path_not_allowed`.
  3. Choosing a custom palette with two adjacent colours too close under deuteranopia shows a warning.
  4. Changing a setting updates the preview within one debounce interval and saving persists `output_style`.
  5. Screens at both sizes and themes; keyboard operable; strings keyed.
- **Required tests**: `test_lesson8_preview_requires_libass` (skip marker locally, runs in CI), preview endpoint tests, palette warning Vitest, screenshot specs.

---

### PR-22 — feat: transliteration I (framework, Cyrillic, Korean, Chinese, Japanese)

- **Issue** #23 · **Branch** `feature/23-transliteration-1` · **Deps** 10 · **UX review** no
- **Owned paths**
  - `bp/transliterate/{base,registry,cyrillic,korean,chinese,japanese}.py`
  - `bp/settings/sections/transliteration.py`, `bp/pipeline/stages/transliterate.py`, `bp/api/routes/transliteration.py`
  - `tests/transliterate/test_{registry,cyrillic,korean,chinese,japanese}.py`, `tests/pipeline/test_stage_transliterate.py`, `tests/api/test_transliteration.py`
- **Edits**: `bp/pipeline/stages/__init__.py` (`STAGES[TRANSLITERATE]`; add-only), `bp/pipeline/context.py` (add `transliteration: TransliterationSettings | None = None` to `PipelineSnapshot`; add-only), `bp/pipeline/stages/translate.py` (pass `TranslitSpec` per scheme), `pyproject.toml` (extra `translit`: pycantonese, SudachiPy + SudachiDict; add-only)
- **Scope** (S§5 Transliteration, C§5, A§4.3 stage 9)
  - `Transliterator` protocol, `SchemeInfo`, `TranslitAuthority`, lazy registry (language → `"module:Class"`), `availability`, `schemes_for`, `resolve_scheme`, `choose_line_b`, `llm.default` fallback (`transliteration.llm_fallback`), missing extra → fallback + job warning.
  - Adapters (C§5 scheme table): Cyrillic (`cyrillic.bgn_pcgn`, `cyrillic.scientific`, `cyrillic.iso9`; optional stress marks from the LLM output), Korean (`ko.rr` Revised Romanization by pronunciation; g2pK-equivalent rules in-house on jamo unless a D19-compliant library exists), Chinese (`yue.jyutping` with pycantonese; LLM resolves polyphones, library cross-checks; Mandarin uses `llm.default` because pypinyin fails D19), Japanese (`ja.hepburn`, `ja.kunrei`, `ja.hiragana`, `ja.katakana` with SudachiPy + SudachiDict readings and the in-house romaji writer).
  - Pipeline integration: `translate` asks the LLM for line B with the scheme; `transliterate` stage computes the library reading, picks line B by authority, flags `translit_mismatch` when they disagree and `transliteration.flag_disagreements` is on (S§5 last bullet).
  - Per-language toggle and scheme from `languages.learning_languages`; section `transliteration` (A§6.2).
  - `GET /api/v1/transliteration/schemes` (`LanguageSchemes`).
- **Provides**: transliteration framework and four adapter families, stage `transliterate`, schemes endpoint, section `transliteration`.
- **Consumes**: PR-10 pipeline, PR-08 schema (`translit`), PR-01 scripts.
- **Acceptance**
  1. Russian invented sentence → BGN/PCGN and ISO 9 outputs match fixed expectations; stress marks appear only when enabled.
  2. Korean RR follows pronunciation (assimilation cases in the test table).
  3. A Chinese polyphone where LLM and pycantonese disagree keeps the LLM reading and flags `translit_mismatch` (Mandarin has no library adapter: pypinyin fails D19).
  4. Japanese tokens produce Hepburn romaji, and kana when chosen.
  5. Without the `translit` extra the language falls back to `llm.default` with a warning; the job still completes.
  6. A generate job for a Cyrillic language writes line B in the output; turning the toggle off removes it.
- **Required tests**: adapter table tests per scheme; `choose_line_b` authority/mismatch tests; stage test with fakes; missing-extra fallback; schemes endpoint auth test.

---

### PR-23 — feat: transliteration II (Arabic, Hebrew, Thai/Lao/Khmer/Burmese, Indic) and settings UI

- **Issue** #24 · **Branch** `feature/24-transliteration-2` · **Deps** 14, 22 · **UX review** yes
- **Owned paths**
  - `bp/transliterate/{arabic,hebrew,thai,sea,indic}.py`
  - `frontend/src/features/settings/tabs/transliteration.tsx` (and widgets it needs under `features/settings/widgets/`), `frontend/src/i18n/en/transliteration.json`, `e2e/screens/settings-transliteration.spec.ts`
  - `tests/transliterate/test_{arabic,hebrew,thai,sea,indic}.py`, `tests/api/test_transliteration_preview.py`
- **Edits**: `bp/transliterate/registry.py` (append), `bp/settings/sections/transliteration.py` (add `vowel_restoration`), `bp/api/routes/transliteration.py` (`POST /transliteration/preview`), `pyproject.toml` (`translit`: PyThaiNLP, indic-transliteration; add-only)
- **Scope** (S§5 Transliteration, S§9 Transliteration tab, C§5)
  - Arabic and Hebrew: LLM vowel restoration (vocalised tokens requested in the translate call; CAMeL Tools/Nakdan not used unless D19-compliant), then `ar.ala_lc`/`ar.practical` and `he.sbl`/`he.practical`; RTL handled by the renderers (PR-05/PR-20).
  - Thai: PyThaiNLP segmentation + `th.rtgs`; Lao, Khmer, Burmese (`sea`): `lo.bgn_pcgn`, `km.ungegn`, `my.mlcts` with LLM authority.
  - Indic: indic-transliteration `indic.iast`, `indic.iso15919`, `indic.hk`, `indic.itrans` with schwa deletion for hi/mr/ne/pa.
  - `POST /transliteration/preview` (`TranslitPreviewRequest`).
  - Transliteration settings tab: per-language toggle and scheme (from `/transliteration/schemes`, showing missing extras), LLM fallback, disagreement flagging, stress marks, vowel restoration, live preview of a sample sentence.
- **Provides**: remaining adapters, preview endpoint, Transliteration tab.
- **Consumes**: PR-22 framework, PR-14 registries.
- **Acceptance**
  1. Each scheme in C§5 rows for PR-23 has a passing table test on invented words.
  2. Hindi schwa deletion: fixed examples drop the inherent vowel where expected.
  3. Arabic preview with `vocalized` input transliterates per scheme; without vowels it uses LLM restoration when enabled.
  4. The tab lists every learning language with its schemes and saves toggles and schemes; preview updates live.
  5. Screens at both sizes and themes; keyboard operable; strings keyed.
- **Required tests**: adapter tests, preview endpoint tests, Vitest for the tab, screenshot specs.

---

### PR-24 — feat: first-run setup wizard

- **Issue** #25 · **Branch** `feature/25-setup-wizard` · **Deps** 10 (P4), 12, 14 · **UX review** yes
- **Owned paths**: `frontend/src/features/setup/**` (steps `languages`, `library`, `transcription`, `translation`, `finish`; takes over the `account` step from PR-04), `frontend/src/i18n/en/setup.json`, `e2e/mocks/{handlers,fixtures}/setup.ts`, `e2e/screens/setup.spec.ts`
- **Edits**: none
- **Scope** (S§15 DoD item 1, D10, C§13.1 setup endpoints)
  - Steps (`03-ui.md` §5.2): `account` (from PR-04), native language and learning languages (ordered), Sonarr/Radarr connections (add, Test, optional skip) with their root folders, library roots and path mappings (`media_management`; without library roots every path is rejected, A§6.2), transcription backend (remote URL/model/key with Test and privacy notice, or local), translation backend (Anthropic or OpenAI-compatible with Test, model choice, budget caps), summary showing the API key (copy) and the webhook URLs; `POST /setup/complete`.
  - Reuses PR-14 widgets for language and secret fields; resumes at the first incomplete step after reload; cannot be bypassed while `setup_required`.
- **Provides**: setup wizard.
- **Consumes**: PR-03 setup/auth/settings endpoints, PR-10 testers, `media_management` and `/filesystem`, PR-12 connections and root folders, PR-14 widgets.
- **Acceptance**
  1. On a fresh mocked instance the wizard completes all steps and calls the documented endpoints in order; the API key is shown at the end.
  2. Test buttons show success/failure for Sonarr, transcription and translation.
  3. Reloading mid-wizard returns to the same step with saved values.
  4. Screens per step at both sizes and themes; keyboard operable; strings keyed.
- **Required tests**: Vitest for step flow and validation; Playwright screenshot specs per step.

---

### PR-25 — feat: Docker image and compose

- **Issue** #26 · **Branch** `feature/26-docker-image` · **Deps** 03, 04, 07 · **UX review** no
- **Owned paths**: `docker/**` except `docker/unraid/**`, `.dockerignore`, `.github/workflows/docker.yml`, `scripts/docker_smoke.sh`, `tests/docker/**`
- **Edits**: `Makefile` (`docker-smoke`; add-only, not part of `check`, `04-testing.md` D-T11)
- **Scope** (S§2 Packaging, S§12 Dockerfile and compose, S§5 `:cuda` variant, D16, D17)
  - Multi-stage `docker/Dockerfile`: frontend build (Node 24, pnpm) → Python deps with uv (`--frozen --no-dev --all-extras`, so `postgres`, `local-whisper` and `translit` are included) → runtime on `python:3.14-slim-trixie` with Debian ffmpeg (libass), Noto font packages (Sans, CJK, Naskh Arabic, Hebrew, Thai, Indic), tesseract + common traineddata, the frontend build; non-root; `HF_HOME=/config/models`; port 9797; `/config` volume.
  - `docker/entrypoint.sh`: `PUID`/`PGID`/`UMASK`/`TZ` via `setpriv`, ownership of `/config`, exec `parlarr serve`.
  - `HEALTHCHECK` on `/ping` (URL base aware); OCI labels (title, description, source, licenses, version, revision, created).
  - `:cuda` variant (S§5 "if feasible"): `docker/Dockerfile` target `runtime-cuda` (amd64 only) adding the NVIDIA CUDA runtime wheels faster-whisper documents (D19 evidence), built in CI without push; if it proves infeasible, the PR records why under Decisions and the docs say so.
  - `docker/docker-compose.yml` example with Parlarr, Sonarr, Radarr and Bazarr (images from established publishers, D19), shared media paths, `/config` volumes; `docker/docker-compose.mac-whisper.yml` (or a commented section) pointing transcription at a whisper-server on a Mac (`http://<mac>.local:8080`).
  - `docker.yml`: on PRs build amd64 (no push) + Trivy scan (fail on fixable HIGH/CRITICAL); on `staging` build amd64 + arm64 (no push); actions pinned to SHAs; `runs-on` variable.
  - `scripts/docker_smoke.sh <image>` (`04-testing.md` §13) and `tests/docker/test_image.py` (skips without Docker, runs the script): build, run with a random host port and unique name, `/ping`, non-root UID, `has_libass` true in `/system/status`, PUID/PGID respected, container removed.
- **Provides**: image and compose files used by PR-26 (optional), PR-27 (release), PR-28 (docs).
- **Consumes**: PR-03 app and CLI, PR-04 frontend build, PR-07 local-whisper extra.
- **Acceptance**
  1. `docker build` succeeds for amd64 and arm64 (CI); image size reported in the PR body.
  2. The container passes its healthcheck, serves the UI on 9797, runs as PUID:PGID, and `/system/status` shows `hasLibass: true` and tesseract available.
  3. `docker compose -f docker/docker-compose.yml config` validates; `docker compose up` on a fresh host gives a working UI and setup wizard (manual evidence once PR-24 is merged; PR-26 automates it).
  4. Trivy reports no fixable HIGH/CRITICAL vulnerabilities.
  5. No publishing step exists in `docker.yml`.
- **Required tests**: `test_lesson8_image_ffmpeg_has_libass`, `test_lesson9_compose_example_points_transcription_at_remote_host` (parses the compose example), container smoke test.

---

### PR-26 — test: end-to-end demo instance, Playwright suite and screenshots

- **Issue** #27 · **Branch** `feature/27-e2e-demo` · **Deps** 11, 15, 17, 18, 19, 21, 23, 24, 25 · **UX review** no
- **Owned paths**: `bp/demo.py` (launcher), `tests/demo/**`, `tests/synth/png.py`, `tests/mocks/__main__.py`, `tests/e2e/**`, `e2e/flows/**`, `e2e/flows.config.ts`, `e2e/support/**`, `scripts/screenshots.ts`, `docs/screenshots/**`, `.github/workflows/e2e.yml`
- **Edits**: `bp/cli.py` (`demo`; add-only), `tests/test_import_layers.py` (treat `parlarr.demo` like `parlarr.cli`: may import anything), `Makefile` (`e2e`, `screenshots`; add-only)
- **Scope** (S§11 Frontend e2e, S§13 Screenshots, S§15 DoD items 1–3 and 7)
  - `parlarr demo [--port 0] [--seed-only]` (C§16): seeds an invented library (invented titles, generated artwork, synthetic media from `tests/synth`, invented dialogue) and starts the ASGI mock servers from `tests/mocks/` (*arr, Bazarr, whisper, LLM; requires a source checkout, exits 2 elsewhere) plus the app with a temp `/config`; prints `PARLARR_DEMO_URL=` and writes `demo.json` (`04-testing.md` §12.1).
  - Playwright e2e suite: setup wizard → library sync → flags and recommendations → generate → live progress → review editor → output file present (inline and column) → restart the app mid-job and verify resume to completion; Hybrid with a Bazarr-provided subtitle; budget cap pause; webhook-triggered generation.
  - `scripts/screenshots.ts` (run with Node 24's built-in TypeScript type stripping; drives the `screenshots` project of `e2e/flows.config.ts`): dark theme, 1440×900 at 2× device scale, every main page and the example states listed in `03-ui.md`, saved to `docs/screenshots/`; deterministic (frozen time, seeded data).
  - `e2e.yml`: build frontend, start demo, run e2e and screenshots, upload artefacts; re-runnable in CI (S§13).
- **Provides**: demo instance, e2e suite, `docs/screenshots/*` used by PR-27 and PR-28.
- **Consumes**: everything before it.
- **Acceptance**
  1. `e2e.yml` passes: the full flow from setup to written outputs, including resume after a restart mid-job.
  2. Rerunning `scripts/screenshots.ts` on the same runner regenerates the same set of files from the same seed (no pixel-diff threshold, `04-testing.md` D-T6; reviewers compare visually).
  3. No real titles, posters or film-derived text anywhere in `docs/screenshots` or the demo seed.
  4. `parlarr demo --seed-only` works on a fresh temp config dir.
- **Required tests**: the e2e specs above (`lesson7: resume after restart mid-job` among them), demo seed unit test.

---

### PR-27 — ci: release workflow, Docker Hub listing and Unraid template

> **Superseded in part (owner decision, 2026-12-01, issue #209, brief D17):** the image is published only to GHCR (`ghcr.io/signal15/parlarr`) with the job's `GITHUB_TOKEN`. Docker Hub, its secrets, its description sync and `docs/DOCKERHUB.md` are dropped; the Docker Hub items below and in the coverage tables are historical. The install guide documents the image, and it gained a Synology section.

- **Issue** #28 · **Branch** `feature/28-release-workflow` · **Deps** 25 · **UX review** no
- **Owned paths**: `.github/workflows/release.yml`, `cliff.toml`, `docs/DOCKERHUB.md`, `docker/unraid/**`, `docs/maintainers/releasing.md`
- **Scope** (S§12 On tag, Docker Hub listing, Unraid, required secrets; D17)
  - `release.yml`: on tag `v*`: buildx multi-arch (amd64, arm64) push to Docker Hub (`<DOCKERHUB_USERNAME>/parlarr`) and GHCR (`ghcr.io/signal15/parlarr`) with tags `latest`, `X.Y.Z`, `X.Y`; `develop` from `main`; `cuda` and `X.Y.Z-cuda` for the CUDA variant (amd64); SBOM and provenance attestations; GitHub Release with git-cliff changelog; Docker Hub description sync from `docs/DOCKERHUB.md` (peter-evans/dockerhub-description). Every publishing step gated on `vars.PUBLISH_ENABLED == 'true'` and the secrets being present; actions pinned to SHAs.
  - `docs/DOCKERHUB.md`: short description ≤ 100 chars, overview, screenshots (links to `docs/screenshots/*` from PR-26), quick start (run and compose), env vars, volumes, ports, architectures, links.
  - `docker/unraid/parlarr.xml`: Community Applications template (repository, network, WebUI `http://[IP]:[PORT:9797]`, `/config`, media paths, PUID/PGID/UMASK/TZ, icon URL from `assets/brand`).
  - Publishing secrets: `DOCKERHUB_USERNAME`/`DOCKERHUB_TOKEN` are secrets of the GitHub environment `publish` (not repository secrets); only the gated push and release jobs of `release.yml` declare `environment: publish`. The environment's deployment branches and tags are limited to `main` and the tag pattern `v*`, so no other branch can use the secrets even if it declares the environment. GitHub checks only the ref name against that policy, not whether a tagged commit is on `main`, so anyone who can push a branch could push a `v*` tag pointing at a commit whose `release.yml` was modified. A repository tag ruleset on `v*` therefore restricts tag creation, update and deletion to maintainers and admins (Settings → Rules → Rulesets → New tag ruleset; target `v*`; rules "Restrict creations", "Restrict updates", "Restrict deletions"; bypass list: the Maintain and Admin roles). Publishing fails closed: it is enabled only when both the `publish` environment (with that deployment branch and tag policy) and the `v*` tag ruleset exist. GitHub offers environments with deployment policies and tag rulesets only on public repositories or on private repositories under a Pro, Team or Enterprise plan; on GitHub Free with a private repository neither exists, so the maintainer creates no `DOCKERHUB_*` secrets and leaves `PUBLISH_ENABLED` unset until the repository is public or the plan allows both. The Docker Hub secrets are never stored as repository or organisation secrets, which a workflow on any branch could read. Required reviewers on `publish` are optional extra hardening, never a substitute for the ruleset. (SEC-65).
  - `docs/maintainers/releasing.md`: how to create the `publish` environment, limit its deployment branches and tags to `main` and `v*` (Settings → Environments → Deployment branches and tags → Selected branches and tags), create the `v*` tag ruleset that restricts tag creation, update and deletion to the Maintain and Admin roles, add `DOCKERHUB_USERNAME`/`DOCKERHUB_TOKEN` to the environment and set `PUBLISH_ENABLED`; it states the fail-closed rule (publish only when both the environment policy and the ruleset exist, which needs a public repository or a private one on Pro, Team or Enterprise; otherwise create no `DOCKERHUB_*` secrets and leave `PUBLISH_ENABLED` unset; never repository-level secrets; required reviewers optional hardening), then how to cut a release, verify images.
- **Provides**: release pipeline, Docker Hub text, Unraid template.
- **Consumes**: PR-25 Dockerfile, PR-02 icon.
- **Acceptance**
  1. `release.yml` passes `actionlint`; a dry run (workflow_dispatch with `PUBLISH_ENABLED` unset) builds both arches and skips every push/release step.
  2. Tag computation yields `latest`, `1.2.3`, `1.2` for `v1.2.3` (tested with a script or metadata-action dry run).
  3. `DOCKERHUB.md` short description ≤ 100 characters (checked by a test or CI step).
  4. `parlarr.xml` is well-formed XML and lists every env var and volume the image uses.
- **Required tests**: actionlint, tag computation check, XML well-formedness, description length check.

---

### PR-28 — docs: README, docs site and community files

- **Issue** #29 · **Branch** `feature/29-docs-site` · **Deps** 23, 26, 27 · **UX review** no
- **Owned paths**: `README.md` (replaces the stub), `mkdocs.yml`, `docs/**` except `docs/design/**`, `docs/milestones/**`, `docs/screenshots/**`, `docs/DOCKERHUB.md`, `docs/maintainers/releasing.md`; `docs/examples/**`; `scripts/{gen_docs_reference,render_examples}.py`; `.github/workflows/docs.yml`; `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, `.github/ISSUE_TEMPLATE/**`, `.github/pull_request_template.md`
- **Scope** (S§13, S§6 player compatibility, S§12 TrueNAS/Portainer notes, S§1 lesson 9)
  - README: hero screenshot, what it does with example rendered frames in both layouts (`scripts/render_examples.py` renders invented cues with the real renderer and ffmpeg+libass into `docs/examples/`), features, quick start (docker run and compose), first-run setup, reverse proxy guide (add the proxy to trusted proxies; the proxy must send `X-Forwarded-For`, without which no client is local (nginx `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`); the proxy must set `X-Forwarded-Host` itself, overwriting any client value, and must never pass the client's value through; nginx `proxy_set_header X-Forwarded-Host $host;`, HAProxy `http-request set-header X-Forwarded-Host %[req.hdr(host)]`, Apache `mod_proxy` appends its own value, which Parlarr reads as the last one; A§12), integration guides (Sonarr/Radarr webhook, Bazarr post-processing command, media-server refresh), transcription on a Mac (whisper.cpp `whisper-server` install, model download, launchd plist, firewall/LAN-only and token advice), translation providers (Anthropic, OpenAI, OpenRouter, Ollama), cost expectations table (from `translate.cost` with the default price table), player compatibility, FAQ, troubleshooting, contributing, licence, acknowledgements (Whisper, *arr community).
  - MkDocs site (MkDocs Material per spec, subject to the D19 check in §6 P5): install (Docker, compose, Unraid, TrueNAS, Portainer), configuration reference generated from `parlarr settings schema --format markdown`, API reference generated from `parlarr openapi`, guides, player compatibility, troubleshooting.
  - `docs.yml`: build the site strictly on PRs (and check that generated references are current); deployment gated on `vars.PUBLISH_ENABLED`.
  - Community files and templates; README and DOCKERHUB screenshot links verified.
- **Provides**: user and contributor documentation.
- **Consumes**: PR-26 screenshots, PR-27 Docker Hub text and release docs, CLI schema/OpenAPI export (PR-03), renderer (PR-05, PR-20).
- **Acceptance**
  1. `docs.yml` builds the site with no warnings; the configuration reference lists every settings field of every section; the API reference lists every endpoint.
  2. Every README and `DOCKERHUB.md` image link resolves to a committed file.
  3. Example frames exist for inline and column modes and are generated from invented cues by the committed script.
  4. README contains every S§13 item (checked against a list in the PR body).
  5. No film-derived text or frames in `docs/` (check_no_media passes; reviewer check).
- **Required tests**: docs build in CI, reference freshness check, link check for local paths.

---

## 4. Traceability

### 4.1 Spec sections and bullets → PRs

| Spec item | PRs |
|---|---|
| /goal: colour-coded source line, aligned gloss, natural line | 05, 08, 10, 20 |
| /goal: optional transliteration line | 22, 23 |
| /goal: Sonarr, Radarr, Bazarr integration | 12, 13 |
| /goal: flag, recommend, queue, monitor | 17, 09, 11, 16 |
| /goal: multi-arch image, CI to Docker Hub + GHCR, Docker Hub listing, Unraid, README with screenshots | 25, 27, 28, 26 |
| S§1 table: port `make_ass.py` → `renderer/inline.py` | 05 |
| S§1 table: port `prep_whisper.py` → `pipeline/segment.py` (+ `_selfcheck`) | 05 |
| S§1 table: port `merge.py` → `pipeline/merge.py` | 05 |
| S§1 table: prototype example outputs as reference only | D18 everywhere |
| S§1 lesson 1 forced/partial tracks | 06, 10, 16, 18 |
| S§1 lesson 2 OCR optional, off by default | 06, 10, 18 |
| S§1 lesson 3 bilingual tracks | 06 |
| S§1 lesson 4 fix transcript typos and record | 08, 10, 18, 19 |
| S§1 lesson 5 Whisper hallucinations, repeats, junk, singing | 05, 07, 18 |
| S§1 lesson 6 word alignment validation | 01, 05, 08, 19, 20 |
| S§1 lesson 7 resumable, verifiable batches, isolated work dirs | 05, 08, 09, 10, 18, 26 |
| S§1 lesson 8 libass in the container | 01, 03, 15, 21, 25 |
| S§1 lesson 9 remote transcription first-class (Mac Metal outside Docker) | 07, 25, 28 |
| S§1 lesson 10 cost estimates and budgets | 08, 09, 10, 17 |
| S§2 Backend: Python (3.14 per D3), FastAPI, Uvicorn, SQLAlchemy 2, Alembic, SQLite default, PostgreSQL optional | 01, 03 |
| S§2 Jobs: DB queue, worker pool, resumable stage/batch, cancel/retry/priority, per-resource limits | 09, 10 |
| S§2 Realtime: WebSocket | 03, 04 |
| S§2 Frontend: React/TS/Vite/Mantine, served by backend, *arr look and feel | 04, 03 (serving), 11, 14, 15, 16, 17 |
| S§2 Media tooling: ffmpeg/ffprobe with libass, pysubs2, fontTools | 01, 06, 20, 25 |
| S§2 Packaging: multi-arch, PUID/PGID/TZ/UMASK, `/config`, same media paths, mappings, healthcheck, non-root | 25, 01 (paths), 10 (mappings) |
| S§2 Code layout | 01 (D4) |
| S§3 stage 1 Probe (+ *arr metadata) | 06, 10, 12 |
| S§3 stage 2 Choose sources | 10, 18 |
| S§3 stage 3 Acquire (text subs, sidecars, Bazarr, OCR, transcribe) | 06, 07, 10, 13 |
| S§3 stage 4 Fuse/correct (Hybrid) with confidence | 18 |
| S§3 stage 5 Segment | 05, 10 |
| S§3 stage 6 Clean | 05, 10 |
| S§3 stage 7 Translate (tokens, translit, lit, natural, notes; schema, retry, resume) | 08, 10, 22 |
| S§3 stage 8 Verify | 05, 10 |
| S§3 stage 9 Render (inline/column, fallback formats) | 05, 10, 20 |
| S§3 stage 10 Write outputs, notify *arr/media servers, record cost/tokens/durations/warnings | 10, 12, 13, 09 |
| S§3 every stage logs, reports progress, retried alone | 09, 10 |
| S§4 orderable list with toggles (Settings → Sources) | 18 |
| S§4 item 1 Hybrid + fallthrough | 18 |
| S§4 item 2 Embedded text subtitle | 06, 10 |
| S§4 item 3 Sidecar | 06, 10 |
| S§4 item 4 Bazarr | 13 |
| S§4 item 5 Whisper only | 07, 10 |
| S§4 item 6 OCR, off by default | 06, 10 |
| S§4 Track-quality gate with reasons | 06, 10, 16, 18 |
| S§4 Language override per title | 12 (column), 10 (hook), 16 (endpoint, lookup, UI) |
| S§4 Per-library and per-title priority overrides | 12 (columns), 10 (hook), 16 (endpoint), 18 (evaluation and UI) |
| S§4 Bilingual track splitting | 06 |
| S§5 Transcription: remote OpenAI-compatible (URL, key, model, hint, timeout, upload, shared path) | 07 |
| S§5 Transcription: local faster-whisper | 07, 25 |
| S§5 Transcription: `:cuda` variant if feasible | 25, 27 |
| S§5 Transcription: chunking with overlap and stitching | 07 |
| S§5 Transcription: hallucination filtering, VAD | 05, 07, 10 |
| S§5 Transcription: privacy notice | 07 (detection), 03/10 (status field), 14, 24 (UI) |
| S§5 Translation: Anthropic SDK + OpenAI-compatible; per-task models, temperature, batch, concurrency, timeout, retries | 08 |
| S§5 Translation: structured output or parse-and-validate | 08 |
| S§5 Translation: editable prompt templates, reference mode | 08, 14 |
| S§5 Translation: cost control (counting, estimate, caps, auto-pause, live cost, recorded tokens) | 08, 09, 10, 11, 17 |
| S§5 Translit: Chinese (Jyutping; Mandarin via `llm.default`, pypinyin fails D19) | 22 |
| S§5 Translit: Japanese (SudachiPy, SudachiDict, in-house romaji writer; kana option) | 22 |
| S§5 Translit: Korean RR by pronunciation | 22 |
| S§5 Translit: Cyrillic schemes, stress marks | 22 |
| S§5 Translit: Arabic and Hebrew vowel restoration + transliteration, RTL | 23, 05, 20 |
| S§5 Translit: Thai/Lao/Khmer/Burmese | 23 |
| S§5 Translit: Indic with schwa handling | 23 |
| S§5 Translit: disagreement flags cue for review | 22, 19 |
| S§5 Translit: toggle per language | 10 (`languages`), 22, 23 |
| S§6 always three lines A/C/D, B when enabled | 05, 20, 22 |
| S§6 Inline mode | 05 |
| S§6 Column mode (`\pos`, widths with fontTools, wrapping, RTL word by word) | 20 |
| S§6 layout global and per title | 05 (section), 10, 12, 16, 19 |
| S§6 Style settings + live preview (palette, fonts per script, bundled Noto, embed fonts, sizes, outline/shadow, backing box, margin, max width) | 05, 20, 21, 25 |
| S§6 Files: default name, pattern, next to video, both modes, SRT fallback, never overwrite / own files only, registry, never touch others | 10, 05 (SRT) |
| S§6 Player compatibility notes in docs | 28 |
| S§7 Languages: native + learning with per-language settings | 10, 14, 24 |
| S§7 Library sync (API v3, multiple instances, mediaInfo, tags, quality, paths, schedule + webhook) | 12 |
| S§7 Flagging and badges | 17 (data), 16 (UI) |
| S§7 Recommendations page with scores, explanations, Generate, bulk | 17 |
| S§7 Auto-generate rules | 17 |
| S§7 Manual search/add | 17 |
| S§8 REST `/api/v1`, OpenAPI at `/api/docs`, API key header/query, regenerate | 03, 14 |
| S§8 Webhooks Sonarr/Radarr | 12, 13 (outputs on rename/delete) |
| S§8 Webhook Bazarr + ready-to-paste curl | 13 |
| S§8 `POST /api/v1/command` | 13 |
| S§8 Security: paths inside roots, auth rate limiting, CORS off | 01, 03, 10, 12, 13 |
| S§8 UI auth forms/basic, disabled for local addresses | 03, 04 |
| S§8 Outbound Sonarr/Radarr (sync, paths, rescan after write) | 12 |
| S§8 Outbound Bazarr | 13 |
| S§8 Outbound media servers refresh | 13 |
| S§8 Outbound transcription/translation backends | 07, 08 |
| S§8 Notifications (webhook, Discord, Telegram, ntfy, Gotify, email, Apprise; four events) | 13 |
| S§8 Each outbound integration with test button | 12, 13, 10 (backend testers), 14, 24 |
| S§8 Secrets server-side, masked, never returned; SSRF guard | 01, 03, 12, 14 |
| S§9 Library page | 16 |
| S§9 Title detail (files, tracks + verdicts, source chain, outputs, cost, history, actions) | 16 |
| S§9 Cue review editor | 19 |
| S§9 Recommendations page | 17 |
| S§9 Activity (Queue with progress and ETA, History, Blocklist/Failed with retry) | 11, 09 |
| S§9 Settings: General, Languages, Media Management, Transcription, Translation, Connect, UI | 14 |
| S§9 Settings: Sources | 14 (generic), 18 |
| S§9 Settings: Output & Style | 14 (generic), 21 |
| S§9 Settings: Transliteration | 14 (generic), 23 |
| S§9 System: Status, Tasks, Logs, Backup/Restore, Updates | 15 |
| S§9 Accessibility (keyboard, focus, contrast-checked palettes, colour-blind default) | 04, 05, 21, every UI PR |
| S§10 Never modify media or files not created | 10, 13 |
| S§10 Idempotent, resumable, crash-safe jobs, work dir policy | 09, 10 |
| S§10 Structured logging with redaction, configurable levels | 01, 03 |
| S§10 Low-power hosts (remote by default, local optional) | 07, 25 |
| S§10 Config via UI in DB; env bootstrap | 03, 14 |
| S§10 i18n-ready frontend | 04, every UI PR |
| S§10 Scheduled DB backups; migrations tested up and down | 15; 03, 09, 10, 12, 17 |
| S§11 Unit tests (segmentation, hallucination, gate, alignment, merge/contamination, renderer goldens inline/column LTR/RTL, transliteration, cost, path security) | 05, 07, 06, 01, 08, 20, 22, 23, 03, 10 |
| S§11 Integration: synthetic ffmpeg fixtures incl. forced, bilingual, PGS | 06 |
| S§11 Integration: mock transcription and LLM servers | 07, 08 |
| S§11 Integration: mock *arr/Bazarr + webhook payloads | 12, 13 |
| S§11 Frontend: Vitest; Playwright e2e on seeded demo | 04 + UI PRs; 26 |
| S§11 No copyrighted media | 01 (check), all |
| S§12 Dockerfile multi-stage, labels, healthcheck, non-root, PUID/PGID | 25 |
| S§12 docker-compose example + Mac transcription example | 25 |
| S§12 On PR: lint, tests (backend, frontend, e2e), Docker build, Trivy | 01, 04, 26, 25 |
| S§12 On tag: buildx, Docker Hub + GHCR tags, SBOM, provenance, release changelog, Docker Hub description | 27 |
| S§12 Required secrets documented; no push without go-ahead | 27, 25 |
| S§12 Docker Hub listing | 27 |
| S§12 Unraid template with icon | 27, 02 |
| S§12 Optional TrueNAS/Portainer notes | 28 |
| S§12 Versioning SemVer, in-app version, update check | 01, 15, 27 |
| S§13 README (all listed items) | 28 |
| S§13 Screenshots by `scripts/screenshots.ts`, re-runnable in CI | 26 |
| S§13 MkDocs site with generated config and API references | 28, 03 (exports) |
| S§13 CONTRIBUTING, SECURITY, CODE_OF_CONDUCT, templates | 28 |
| S§13 Licence AGPL-3.0 | 01 |
| S§14 M1 Skeleton | 01, 03, 04, 25 |
| S§14 M2 Core pipeline (CLI first) | 05, 06, 07, 08, 10 |
| S§14 M3 Jobs + monitoring | 09, 10, 11 |
| S§14 M4 Integrations | 12, 13 |
| S§14 M5 Library UX | 16, 17, 19 |
| S§14 M6 Hybrid + source priority UI | 18 |
| S§14 M7 Column, live preview, fonts, RTL | 20, 21 |
| S§14 M8 Transliteration adapters | 22, 23 |
| S§14 M9 Distribution | 25, 26, 27, 28 |

### 4.2 Definition of done → PRs

| DoD item | PRs | Proven by |
|---|---|---|
| 1 `docker compose up` gives a working UI; wizard sets languages, Sonarr/Radarr, backends, shows API key | 25, 24, 04, 03, 26 | PR-25 acceptance 3, PR-24 acceptance 1, PR-26 e2e |
| 2 Library syncs; non-native titles flagged with badges; recommendations ranked with explanations and cost | 12, 17, 16 | PR-12 acc. 1, PR-17 acc. 1–3, PR-16 acc. 6, PR-26 e2e |
| 3 Generating writes a 3-line (+B) `.ass` next to the video, inline and/or column, with live progress, cost, resume after container restart | 10, 20, 22, 09, 11, 26 | PR-10 acc. 1–3, 6; PR-20; PR-11 acc. 1; PR-26 e2e restart |
| 4 Source priority orderable; Hybrid with fallback; forced/partial/image detected and explained | 18, 06, 10, 16 | PR-18 acc. 1, 6–7; PR-06 acc. 2; PR-16 acc. 4 |
| 5 Remote transcription verified against whisper-server; local CPU; Anthropic and OpenAI-compatible; budgets stop spend | 07, 08, 09, 10 | PR-07 acc. 7 (manual run against whisper-server) and acc. 4 (local CPU: `slow` test with a pre-downloaded model, run locally, not in CI because tests never download models); PR-08 acc. 1; PR-09 acc. 6; PR-10 acc. 9 |
| 6 Inbound API with key + webhooks; outbound test buttons; secrets never exposed | 03, 12, 13, 14 | PR-03 acc. 2, 6; PR-12 acc. 3–4, 7; PR-13 acc. 1, 5; PR-14 acc. 2–3 |
| 7 Unit, integration, e2e pass in CI; amd64 + arm64 images; release workflow ready | 01, 04, 26, 25, 27 | CI on every PR; PR-25 acc. 1; PR-27 acc. 1 |
| 8 README with auto screenshots, Docker Hub description, Unraid template, docs site, contributing/security | 26, 27, 28 | PR-26 acc. 2; PR-27 acc. 3–4; PR-28 acc. 1–4 |
| 9 No copyrighted media or film-derived text | 01, all | `check_no_media.py` in CI; D18 review checklist |

### 4.3 Brief decisions → PRs

| Decision | PRs |
|---|---|
| D1 name constant | 01 (all PRs use `APP_NAME`) |
| D2 repo, branches | all |
| D3 versions | 01, 04, 25 |
| D4 layout, Makefile | 01 |
| D5 backend stack, tests | 01, 03 |
| D6 process model | 03, 09 |
| D7 realtime | 03, 04 |
| D8 frontend stack, serving | 04, 03 |
| D9 settings, secrets, schema-driven UI, env bootstrap | 03, 14, 28 |
| D10 auth | 03, 04, 24 |
| D11 outbound safety | 01, 12, 13 |
| D12 paths, outputs, registry, scratch | 01, 10, 09 |
| D13 palette | 05, 21 |
| D14 transcription defaults, models dir, privacy | 07, 14, 25 |
| D15 translation providers, `string.Template` | 08 |
| D16 Docker | 25 |
| D17 CI/CD | 01, 04, 25, 26, 27, 28 |
| D18 copyright | 01, all |
| D19 dependencies | all (PR bodies) |
| D20 licence | 01 |
| D21 brand | 02, 04, 27, 28 |

---

## 5. Orchestration notes

### 5.1 Launch order

1. Start PR-00, PR-01, PR-02 at once. PR-00 must merge before PR-03..PR-08 start.
2. After 00 + 01: start PR-03, PR-05, PR-06, PR-07, PR-08 (PR-04 also needs 02). With a cap of about 5, prefer PR-03 (critical path), PR-08 and PR-07 (largest wave-2 backends), then PR-05/06, then PR-04.
3. After PR-03: PR-09 first (critical path), then PR-14 (with 04), PR-25 (with 04, 07), PR-20 (after 05).
4. After PR-09: PR-12 and, as soon as 05–08 are merged, PR-10 (largest PR; give it priority). Then PR-11, PR-15.
5. After PR-10 + PR-12: PR-13 (critical path), PR-16, PR-17, PR-22, PR-24 (needs 14); after PR-10 + PR-14 + PR-20: PR-21.
6. Then PR-18 (after 13, 14 and 16), PR-19, PR-23, PR-27.
7. PR-26 when all its deps are merged; PR-28 last.

### 5.2 Merge prep checklist (orchestrator or builder before merge)

- `git merge origin/staging`; resolve add-only conflicts by keeping both sides; regenerate `uv.lock`, pnpm locks and `schema.d.ts` (§1.3).
- Migrations: exactly one new revision; re-point `down_revision` to staging's head if another schema PR merged first; `make check` (migration test asserts a single head).
- CI green on the merge commit; reviewer findings resolved; UX approval for entries marked "UX review: yes".
- The PR body lists Decisions and D19 evidence for new dependencies.

### 5.3 Concurrency hazards and how this plan handles them

| Hazard | Handling |
|---|---|
| PR-10 needs title overrides stored in PR-12 tables | `TitleOverrides` hook in `pipeline.select` (PR-10), implementation and registration by PR-16 (D-A4 kept). |
| PR-12 webhooks must rename/delete outputs (PR-10 code) | PR-12 updates library rows only; PR-13 (deps 10 + 12) adds output handling. |
| PR-10 render stage needs column layout before PR-20 | lazy import of `parlarr.renderer.column`; error `layout_unavailable` until PR-20 merges. |
| PR-18 and PR-22 both add to `STAGES` | add-only file. |
| PR-18 must edit PR-16's title-detail Overrides panel | PR-16 is a dep of PR-18 (P1, accepted). |
| PR-21 validates preview paths with PR-10's `media_management` | PR-10 is a dep of PR-21 (P2, accepted). |
| PR-24's wizard needs PR-10's testers and `media_management` | PR-10 is a dep of PR-24 (P4, accepted). |
| PR-03, PR-07, PR-08 all need `core/health.py` | verbatim content (C§1.4); identical copies merge cleanly. |
| PR-05..PR-08 add settings sections before PR-03's registry | sections import only pydantic, stdlib and `core`; `sections/__init__.py` empty. |
| PR-14, PR-24 build screens for endpoints of PRs they do not depend on | built and tested against the C§13 contracts with mocks; PR-26 verifies the real wiring end to end. |
| PR-16 renders badges whose data PR-17 fills | `flags` declared by PR-12 with empty default (D-A15); PR-16 renders when present. |
| PR-16's "Change layout" needs the re-render endpoint | `POST /cuesets/{id}/render` belongs to PR-16 (P3, accepted); PR-19 uses it. |
| PR-01 and PR-05 merged before the test strategy existed, and PR-05 added an earlier draft of the root test files | `04-testing.md` §5.1: the staging copy wins until PR-03 replaces the aligned files with the verbatim blocks and deletes the ruff exclude; after that the document wins. |
| UI features that call routes of PRs that are not deps | soft dependencies of §2.3: the feature hides itself on 404. |

### 5.4 Environment notes for builders

- Homebrew ffmpeg lacks libass: libass tests (preview, embedded-font render, image checks) skip locally and run in CI and the image.
- Docker tests use random host ports and unique names; macOS has no `timeout` command.
- Never copy anything from the prototype folder into the repo.

### 5.5 Review routing

- Every PR: code review against `05-review-checklists.md` (code, security, D18, D19).
- UX review (yes in the entry): PR-02, 04, 11, 14, 15, 16, 17, 18, 19, 21, 23, 24; reviewers use the screenshot artefacts from `frontend.yml`.
- Security emphasis: PR-01 (`core.http`, `core.paths`, redaction), PR-03 (auth, sessions, CORS, headers), PR-10 (path validation, output ownership), PR-12/13 (webhooks, outbound), PR-15 (restore zip-slip, restart), PR-25 (non-root, Trivy), PR-27 (publishing gates).

---

## 6. Proposed changes to the skeleton

The orchestrator accepted P1–P4 on 2026-11-27; they are applied above (deps in §2.1 and the entries, endpoint owner in C§13.1). P5 is a check that runs before PR-28 starts.

- **P1 — PR-18 deps: add 16.** PR-18 embeds the source-priority editor in PR-16's title-detail Overrides panel and relies on PR-16's override lookup for per-title priority. (Accepted.)
- **P2 — PR-21 deps: add 10.** (Accepted.) `POST /style/preview` validates `video_path` against `media_management.library_roots`, a PR-10 section, and the frame picker uses `GET /filesystem` (PR-10).
- **P3 — Move `POST /api/v1/cuesets/{id}/render` from PR-19 to PR-16** (accepted; C§13.1 updated), so title detail "Change layout" re-renders immediately without waiting for PR-19.
- **P4 — PR-24 deps: add 10.** (Accepted.) The wizard's transcription and translation Test buttons call `POST /settings/{transcription,translation}/test`, whose testers PR-10 registers; without PR-10 they can only be tested against mocks.
- **P5 — Docs tooling check (PR-28).** The spec names MkDocs Material. Before PR-28 starts, confirm MkDocs and Material for MkDocs still meet D19 (release within 12 months, not in maintenance-only or archived state). If not, PR-28 should use the maintained successor recommended by the Material team, keeping `mkdocs.yml` compatibility, and record the decision.
