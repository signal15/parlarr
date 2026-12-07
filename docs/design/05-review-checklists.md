# Parlarr — review checklists

Status: binding for every review. Owner: PR-00 (#1). Precedence: `00-brief.md` > `spec.md` > `01-architecture.md`, `02-contracts.md`, `03-ui.md`, `04-testing.md`, this file > `docs/milestones/build-plan.md`.

A reviewer walks every item below that applies to the diff and marks it **pass**, **fail** or **n/a**. Each item names what proves it: a module, a rule in the docs, a test, or a command. "Proof" means the reviewer can point at it in the diff or run it; "the code looks fine" is not proof. When an item fails, the finding uses the item's default severity unless the reviewer explains why the case is worse or milder.

---

## 1. Severity definitions

| Severity | Meaning | Examples | Merge? |
|---|---|---|---|
| **blocker** | Wrong results, data loss, a security hole, a broken build, or a copyright violation. | Wrong cue timings or token indices in output; overwriting a file Parlarr did not create; a route reachable without the API key; `make check` red; a frame or line of film dialogue in a fixture. | No. Fix before merge. |
| **major** | Missing tests for real logic, a missing scope item, a contract mismatch, or a dependency-policy violation. | A parser with no test; a build-plan item silently left out; an endpoint path or field name that differs from `02-contracts.md`; a new package with no evidence for D19. | No. Fix before merge, or the PR body records a Decision that the orchestrator accepts. |
| **minor** | A clear quality issue worth fixing now. | Duplicated helper that already exists in `core`; a confusing name; a missing loading state; a log line at the wrong level. | Fix in this PR unless the fix is larger than the PR. |
| **nit** | Optional polish. | Wording, ordering, a slightly shorter expression. | Author's choice. |

---

## 2. How to review

1. Read the PR's build-plan entry (`docs/milestones/build-plan.md`): scope, owned paths, acceptance criteria. List every scope item and tick each one against the diff.
2. Read the PR body: `Closes #<issue>`, the "Decisions" list, the new-dependency list with D19 evidence, and the attribution line.
3. Check out the head, run `make check` once (it runs everything CI runs).
4. Walk sections 3 (Code Quality), 4 (Security) and 5 (UX). Skip groups that cannot apply (a docs-only PR has no frontend items), but say which groups you skipped.
5. Walk section 6 (Recurring misses) last; it lists what earlier reviews kept finding.
6. Report findings in this form, most severe first:

```
[blocker] SEC-12 backend/parlarr/api/routes/outputs.py:88: videoPath is used without resolve_within; a request for /etc/passwd is accepted. Fix: resolve with media_management.library_roots and map PathNotAllowedError to 403.
```

End the report with the IDs that failed, the IDs marked n/a with a short reason, and "all other items pass".

---

## 3. Code Quality

### 3.1 Scope, contracts and PR hygiene

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| CQ-01 | Every scope item of the PR's build-plan entry is implemented. Nothing is deferred with "add later" or a TODO. | Build-plan entry ticked item by item against the diff. | major |
| CQ-02 | The diff touches only the PR's owned paths, plus the shared touch points the docs allow (one line in `api/lifespan.py`, two lines in `parlarr/cli.py`, a new file under `settings/sections/`, `api/routes/`, `db/models/`, `tests/mocks/`). | `git diff --stat origin/staging...HEAD` against the build-plan "owned paths" and `01-architecture.md` §1.2. | major |
| CQ-03 | Every module, class, function, field, enum value, event type and endpoint path named in `02-contracts.md` exists with exactly that name and signature. Optional extra parameters and fields are fine. | Diff vs `02-contracts.md`; for endpoints, `parlarr openapi` output vs §13.1. | major |
| CQ-04 | A rename or removal of anything in `02-contracts.md` or `01-architecture.md` updates that file in the same PR and is listed under "Decisions". | Diff includes the doc change; PR body. | major |
| CQ-05 | Brief §2 models and §3 utilities are used by their names and never redefined (no second `Cue`, no local `resolve_within`, no private language table). | `grep -rn "class Cue\b\|def resolve_within\|def get_language" backend/parlarr` finds only `core`. | major |
| CQ-06 | Each ambiguity the PR resolved is recorded under "Decisions" in the PR body, with the option chosen and why. | PR body. | minor |
| CQ-07 | Commits use a conventional prefix and the issue number, and end with the `Co-Authored-By:` trailer. The PR targets `staging`, ends with `Closes #<issue>` and the Claude Code line. | `git log origin/staging..HEAD`; PR metadata. | minor |
| CQ-08 | No speculative code: no interface with one implementation, no factory for one product, no config option the docs do not list, no unused parameter "for later". | Diff read; `ruff` unused-argument and dead-code warnings. | minor |
| CQ-09 | The name is Parlarr everywhere. "Glossarr", "Babelarr", "Lingarr" and "Bazarr" never appear as our product name; display strings use `parlarr.APP_NAME`. | `grep -rni "glossarr\|babelarr\|lingarr" .` outside `docs/design/00-brief.md` and `spec.md` returns nothing. | minor |

### 3.2 Architecture and layering

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| CQ-10 | Imports follow the layer table (`core` < `db` < `settings` < L3 domain packages < `jobs` < `pipeline` < `library` < `api`); same-layer packages never import each other. | `tests/test_import_layers.py` (PR-03) green and not weakened by the diff (no new allowlist entries). | blocker |
| CQ-11 | `sources`, `transcribe`, `translate`, `transliterate` and `renderer` never import `parlarr.db` or `parlarr.settings.service`; they receive config objects and `httpx2.AsyncClient`s as arguments. | Same test; `grep -rn "parlarr.db\|settings.service" backend/parlarr/{sources,transcribe,translate,transliterate,renderer}`. | major |
| CQ-12 | Settings sections live in `settings/sections/<name>.py`, define `NAME`, `TITLE`, `TAB`, `ORDER`, `MODEL`, import only pydantic, stdlib and `parlarr.core`, and match the fields, types and defaults of `01-architecture.md` §6.2. | Section file vs §6.2 table; settings schema test. | major |
| CQ-13 | Settings fields have defaults; models load with `extra="ignore"`; secrets are typed `SecretStr \| None` and nothing else marks a secret. | Section model; a test that loads a stored row with an unknown extra field. | major |
| CQ-14 | New ORM models live in `db/models/<area>.py`, routers in `api/routes/<area>.py` (module-level `router`), handlers and tasks are registered with one line in `api/lifespan.py`. No central list was edited instead. | Diff; `01-architecture.md` §1.2. | major |
| CQ-15 | Upward communication uses the event bus, a lower-layer protocol, or lifespan registration. No lower layer calls an upper one through a late import or a global. | Diff read; `tests/test_import_layers.py` (late imports inside functions are also parsed). | major |
| CQ-16 | Shared helpers are reused: outbound HTTP only through `core.http`, subprocesses only through `core.ffmpeg.run` or an equally safe local wrapper, paths through `core.paths`, languages through `core.languages`, scripts through `core.scripts`, redaction through `core.redact`, errors through `core.errors`. | `grep -rn "httpx2.AsyncClient(\|subprocess\.\|create_subprocess" backend/parlarr` finds only `core/http.py`, `core/ffmpeg.py` and the OCR/tesseract wrapper. | major |
| CQ-17 | Domain exceptions carry `code` and `retryable` class attributes, use codes from `01-architecture.md` §4.8 or `02-contracts.md`, and subclass `core.errors.ParlarrError` once it is on staging. | Exception classes; a test asserting the job ends with the expected `error_code`. | major |

### 3.3 Python

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| CQ-20 | `ruff check`, `ruff format --check` and `mypy --strict` on `backend/parlarr` pass. No new `# type: ignore` or `# noqa` without a reason on the same line. | `make check`; `grep -rn "type: ignore\|noqa" ` in the diff. | blocker (red), minor (unexplained ignore) |
| CQ-21 | No blocking call on the event loop: no `time.sleep`, sync file reads of large files, `requests`, sync DB access, pysubs2/fontTools/transliteration libraries/faster-whisper/zip outside `asyncio.to_thread`; ffmpeg, ffprobe and tesseract run as subprocesses. | Diff read; `grep -rn "time.sleep\|import requests" backend/parlarr`. | major |
| CQ-22 | Pure logic is sync and IO is async (`02-contracts.md` §0). Sync logic modules (`pipeline/segment.py`, `clean.py`, `merge.py`, `verify.py`, renderers) take data and return data, with no file or network access. | Module read. | minor |
| CQ-23 | Times inside the pipeline are integer milliseconds; datetimes are timezone-aware UTC (`datetime.now(UTC)`), stored through `UtcDateTime`. No naive `datetime.now()` or `utcnow()`. | `grep -rn "datetime.now()\|utcnow" backend/parlarr`. | major |
| CQ-24 | Money is integer micro-USD in Python and the DB (`*_microusd`); floats appear only at the API edge (`costUsd`) and in settings (`*_limit_usd`), converted in one place. | Diff read; cost tests with exact integer expectations. | major |
| CQ-25 | Every exception is either handled with a reason or propagates. No bare `except:`, no `except Exception: pass`, no swallowed error that turns a failure into a silent success. | `ruff` (`BLE`, `E722`, `S110` rules); diff read. | major |
| CQ-26 | Files written by Parlarr (work-dir artefacts, outputs, backups, settings snapshot) are written atomically: temp file in the same directory, `fsync` where `01-architecture.md` §5 asks, `os.replace`. | Code read; a test that kills a write midway and checks the old file is intact or absent. | blocker |
| CQ-27 | Logging uses `logging.getLogger(__name__)`, sensible levels (no `info` per cue or per batch item), and `log_context(job_id=..., stage=...)` inside workers. No `print` outside the CLI. | `grep -rn "print(" backend/parlarr` outside `cli.py` files. | minor |
| CQ-28 | No magic numbers that the docs define as settings (batch sizes, limits, timeouts, retry delays); they come from the settings snapshot. Constants the docs fix (stage weights, 500 ms event throttle, 6 s shutdown grace) are named constants. | Diff read vs `01-architecture.md` §4 and §6.2. | minor |

### 3.4 Database and migrations

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| CQ-30 | A schema change comes with exactly one Alembic revision `versions/prNN_<slug>.py`, `revision = "prNN_<slug>"`, `down_revision` = the current head of `origin/staging`, linear history. | `tests/db/test_migrations.py` single-head assertion; file name. | blocker |
| CQ-31 | `downgrade()` reverses `upgrade()` completely and works on SQLite (batch mode) and PostgreSQL. | `tests/db/test_migrations.py` upgrade → downgrade → upgrade, SQLite locally and PostgreSQL in CI. | blocker |
| CQ-32 | ORM models and the revision agree (no drift): autogenerate against head produces no diff. | A test or CI step comparing metadata to the migrated schema; reviewer runs `alembic check` if no such test exists. | major |
| CQ-33 | Tables, columns, types and indexes match `01-architecture.md` §3.3 for the PR's own tables. No PR creates or alters a table it does not own. | Revision vs §3.3 owner column. | major |
| CQ-34 | No dialect-specific SQL outside migrations; JSON columns are read in Python, not queried with JSON operators. | `grep -rn "text(\|->>\|json_extract" backend/parlarr` outside `db/migrations`. | major |
| CQ-35 | Tables link to library rows by `video_path` (the canonical local real path), never by a foreign key into PR-12 tables (D-A4). | Revision read. | major |
| CQ-36 | Write transactions are short: no network call, LLM call or ffmpeg run while a transaction is open; progress writes respect the throttle (DB at most every 2 s). | Code read around `session.begin()`/`commit()`. | major |
| CQ-37 | Events are published after the commit that makes their state visible, so a client that refetches on the event sees the new state. | Code read; a test that reads the DB inside an event handler. | minor |
| CQ-38 | Settings JSON field renames are migrated in the same PR's revision (`01-architecture.md` §3.2). | Revision has a data step. | major |

### 3.5 Jobs and pipeline

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| CQ-40 | Job state changes follow the state machine of `01-architecture.md` §4.2 only; every transition updates `updated_at`, publishes `job.updated` (plus the terminal event) and clears `active_key` on terminal states. | Transition tests per row of the §4.2 table. | blocker |
| CQ-41 | Handlers call `ctx.checkpoint()` between chunks, batches and cue loops (at least every 2 s of work) and before every external call; `core.ffmpeg.run` kills its subprocess on cancellation. | Code read; a cancellation test that asserts the subprocess is gone. | major |
| CQ-42 | Each stage writes exactly the artefacts listed in `01-architecture.md` §4.3 / `02-contracts.md` §6.3 into its own job's work dir, and a completed stage or batch is skipped on resume only if its artefact exists and validates. | Resume test: kill mid-stage and mid-batch, restart, assert completed batches are not re-sent to the LLM mock. | blocker |
| CQ-43 | A batch file is written atomically before its `job_batches` row is marked `completed` (§4.5). | Code order; resume test with a crash between the two steps. | blocker |
| CQ-44 | A resource limiter (`ffmpeg`, `transcription`, `translation`) is held only around the single operation that needs it, never across a whole job. | Code read of `async with limiter` scopes. | major |
| CQ-45 | Source availability is decided once in `select`; a later backend failure fails the stage (with retries) and never switches source silently (D-A9). | Test: the chosen backend fails in `acquire`/`transcribe`, the job fails with the stage's code. | major |
| CQ-46 | Translation cues still invalid after repair attempts and the review model fail the job with `translation_failed` naming the cue indices; no cue is silently dropped or filled with placeholder text (D-A10). The only exception is D-A10's: cues whose only problem is a missing gloss or transliteration line, at most max(5, 2 % of the cues), are kept with that line left out, flagged `needs_gloss`, named in a job warning and counted in `needs_gloss_count`; any other unresolved cue, or more such cues, fails the job. | `translate` tests with a mock that keeps returning a bad cue; `verify` stage tests for the flagged cues and for the limit. | blocker |
| CQ-47 | Every `lit.token` index is validated against `tokens`; `translit`/`vocalized` lengths equal `len(tokens)`; `0 <= start_ms < end_ms`; one-to-many and many-to-one glosses are accepted (spec lesson 6). | `validate_batch` and `Cue` validator tests, including an out-of-range index and a negative index. | blocker |
| CQ-48 | The contamination guard (fuzzy source match per translated cue) runs on every merged batch and flags or fails mismatches as `02-contracts.md` §6.5 says (spec lesson 7). | `pipeline/verify.py` test with a deliberately swapped batch. | blocker |
| CQ-49 | Every LLM call path (translate, fuse, review) calls `ctx.ensure_budget(...)` before the request and records actual usage in `usage_ledger` afterwards. | Code read; budget test that pauses a job with `budget_job` before the request is sent. | blocker |
| CQ-50 | Dedupe keys match §4.9 exactly; enqueueing a duplicate returns the existing job with `created=false`. | Queue tests. | major |
| CQ-51 | The blocklist is honoured by rules, webhooks and recommendations; manual UI/API/CLI requests still run and say so. | Tests for each enqueue path. | major |

### 3.6 Tests

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| CQ-60 | Every branch of new logic (parsers, gates, validators, state transitions, cost maths, path checks, renderers) has a test that fails if the logic breaks. Coverage of new backend code is at least 85 %. | Coverage report in CI; reviewer mutates one condition mentally and finds the test that would catch it. | major |
| CQ-61 | Tests drive the layer users reach: HTTP endpoints through the ASGI app, the CLI through its entry point, jobs through the queue. Helper-only tests do not count for a user-facing feature. | Test files under `tests/api/`, CLI tests. | major |
| CQ-62 | Every new `/api/v1` route has a "no key → 401" test, and every route that takes a path has a "path outside library roots → 403 `path_not_allowed`" test. | Grep the route name in tests. | major |
| CQ-63 | Each spec §1 hard-won lesson the PR touches is a named test (for example forced-track ratio < 0.6, bilingual split, exact back-to-back repeat collapse, credit-junk drop, contamination guard). | Test names reference the lesson. | major |
| CQ-64 | Unit tests fake HTTP with `httpx2.MockTransport`; integration and e2e tests use the ASGI mock servers in `tests/mocks/`. No test calls a real external service. | Diff read; tests pass with networking disabled. | major |
| CQ-65 | No fixed host ports: servers bind port 0; Docker resources use unique names and are removed in a `finally`/fixture teardown. | `grep -rn "port=[0-9]\{4\}" tests e2e`. | major |
| CQ-66 | Tests that need libass skip only when `core.ffmpeg.capabilities().has_libass` is false (they run in CI, which has libass), and the skip gives the reason. No other unconditional skip or `xfail`. | `grep -rn "skip\|xfail" tests`; CI log shows the libass tests ran. | major |
| CQ-67 | Golden files are generated from invented cues, are reviewed as text in the diff, and a snapshot update is a deliberate step (not an automatic overwrite on every run). | Golden test helper; diff of `tests/fixtures/`. | major |
| CQ-68 | Tests are deterministic: no sleeps to wait for async work (use events or polling with a deadline), fixed seeds, frozen or injected clocks for budget windows and ETA. | Diff read; run the new tests three times. | minor |
| CQ-69 | Verbatim test files follow `04-testing.md` §5.1. Before PR-03 merges, only PR-03 edits an aligned file on staging, and other PRs take staging's copy. From PR-03 on, every verbatim file the diff adds or changes is byte-identical to its block in `04-testing.md`, or the PR updates the block in the same diff. | `diff` of the file against the extracted block. | major |

### 3.7 Frontend code

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| CQ-70 | `tsc --noEmit` (strict), ESLint and Vitest pass. No `any` without a comment explaining it; no `@ts-ignore`. | `make check`; grep in the diff. | blocker (red), minor (unexplained `any`) |
| CQ-71 | API types come from the OpenAPI-generated types (`parlarr openapi`); no hand-written duplicates of response models. Regenerated types are committed when the API changed. | Diff of the generated types file; a CI check that regeneration produces no diff. | major |
| CQ-72 | Server state lives in TanStack Query (queries keyed consistently, invalidated on mutation and on WebSocket reconnect); no copy of server data in component state or a global store. | Code read. | minor |
| CQ-73 | Mantine components and theme tokens are used; no new UI library, no ad-hoc colour literals outside the theme (subtitle palette values excepted). | `package.json` diff; grep for hex colours in components. | minor |
| CQ-74 | Components have Vitest + Testing Library tests for their logic (form validation, conditional fields, state rendering); Playwright screenshot specs exist for every new page in dark and light at 1440x900 and 390px. | Test files; screenshot artefacts in CI. | major |

### 3.8 Dependencies, build and CI

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| CQ-80 | No new dependency where the standard library or an existing dependency does the job. | `pyproject.toml`, `uv.lock`, `frontend/package.json`, `pnpm-lock.yaml` diffs. | major |
| CQ-81 | Every new package, Docker image or GitHub Action is listed in the PR body with D19 evidence: maintainer or organisation, adoption, last release date (within 12 months), not archived or deprecated, no unpatched advisories, licence compatible with AGPL-3.0. | PR body; reviewer spot-checks one item per dependency. | major |
| CQ-82 | Heavy optional features live in extras (`postgres`, `local-whisper`, `translit`) and their imports are lazy, so the base install works without them; a missing extra raises a domain error with code `extra_missing`. | Import check in a test without the extra installed. | major |
| CQ-83 | Lock files are updated with the tools (`uv add`/`uv lock`, plain `pnpm`) and are consistent with the manifests. | `uv lock --check`; `pnpm install --frozen-lockfile` in CI. | blocker |
| CQ-84 | Workflows follow D17: one file per area, the `runs-on` expression of `04-testing.md` §13 (`vars.RUNS_ON` only for non-fork events), third-party actions pinned to full commit SHAs with a version comment, publishing only in `release.yml` (to GHCR only, D17), gated on `vars.PUBLISH_ENABLED == 'true'`, in jobs that use the `publish` environment. | Workflow diff. | major (blocker if anything can publish ungated) |
| CQ-85 | `make check` runs every linter, type check and test that CI runs; a new CI step has a matching Makefile target. | Makefile diff vs workflow diff. | minor |

### 3.9 Copyright and repository content (D18)

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| CQ-90 | No video or audio file anywhere; subtitle files only under `tests/fixtures/` and `docs/examples/`. | `scripts/check_no_media.py` green. | blocker |
| CQ-91 | No film-derived text, frames or media: fixtures, golden files, demo data, docs examples and screenshots use invented titles and dialogue or generated patterns. Nothing in the diff comes from the prototype folder. Only exception (brief D18): credited website frames in `website/img/frames/` from works that are verifiably public domain, CC0 or CC BY (CC BY-SA only if the frame is released under it), each with a complete entry in `website/img/frames/CREDITS.md` and a visible credit next to the image. | Reviewer reads every new fixture and golden file; invented-looking dialogue only. Grep the diff for real film or show titles; the credited frames' titles and authors may appear only in their credits, captions, alt text and the rights file. `scripts/check_no_media.py` green. | blocker |
| CQ-92 | Tests never copy the prototype material into the repo or into committed snapshots. | Test code. | blocker |
| CQ-93 | Images (posters, artwork, screenshots, brand) are generated or owned; screenshots show the demo library only. Only exception: the credited website frames in `website/img/frames/` allowed by brief D18 and CQ-91 (rights entry plus visible credit). | Image diff; source noted in the PR body; `scripts/check_no_media.py` green for frames. | blocker |

---

## 4. Security

### 4.1 Threat model

**Assets**

| Asset | Where it lives | Why it matters |
|---|---|---|
| API key, session secret, UI password hash | `app_state`, `users` in the DB | Full control of Parlarr and, through it, of every connected service. |
| Third-party secrets (Sonarr/Radarr/Bazarr keys, media-server tokens, LLM provider keys, transcription key, notification tokens, SMTP passwords) | `settings.data`, `connections.config` | Lets an attacker spend money (LLM), delete media (*arr API), or read the library. |
| Money (LLM spend) | Provider accounts; `usage_ledger` | A flood of generate jobs can run up real bills. |
| Media library and other people's files | Mounted library roots | Parlarr must never modify or delete media or any file it did not create. |
| Generated outputs and cue sets | Next to the videos; `cue_sets` | Integrity of the user's work and of the file registry. |
| `/config` (DB, logs, backups, work dirs, model cache) | Container volume | Contains every secret above; backups are sensitive. |
| Host and network position | The container | Reachable LAN services and cloud metadata endpoints (SSRF target). |

**Actors**

| Actor | Trust |
|---|---|
| Authenticated operator (UI or API key holder) | Trusted to configure Parlarr; still bounded by library roots for file actions. |
| Local-network client without credentials | Untrusted. With `disabledForLocalAddresses` it gets the UI shell, never the API without the key. |
| Internet client (Parlarr behind a reverse proxy or a port forwarder) | Untrusted. May forge `X-Forwarded-For`, brute-force logins, try CSRF from another site; behind an unlisted proxy or an address-hiding forwarder it can look like a local peer. |
| Reverse proxy that passes client headers through (nginx without `proxy_set_header X-Forwarded-Host`, HAProxy without `set-header`) | Trusted by configuration, but the client then controls `X-Forwarded-Host`/`Forwarded` values. Parlarr reads only the last value (the proxy's own when it appends) and the rightmost untrusted `X-Forwarded-For` address; the README guide and the `trusted_proxies` help text require the proxy to overwrite `X-Forwarded-Host` (`01-architecture.md` §12). |
| Any website a LAN user visits | Untrusted. Can send cross-site requests from the user's browser and rebind its own host name to Parlarr's LAN address (DNS rebinding) so the browser treats Parlarr as that site's origin. |
| Sonarr, Radarr, Bazarr (webhook senders, API peers) | Semi-trusted: they hold our API key but send paths and metadata we validate. |
| Media and subtitle authors (whoever produced the downloaded files) | Untrusted: file names, container metadata, subtitle text and image tracks are attacker-controlled. |
| LLM and transcription providers | Semi-trusted: their output is untrusted data (prompt injection through subtitle text can steer it). |
| Upstream release feed (GitHub Releases), *arr poster URLs | Untrusted content. |
| Operator restoring a backup from elsewhere | The zip contents are untrusted until validated. |

**Trust boundaries and entry points**

| Entry point | Boundary crossed | Main controls (doc reference) |
|---|---|---|
| UI (SPA shell, `/login`, `/logout`, `/initialize.json`) | Browser → server | Session cookie with `session_epoch`, CSP and headers, same-origin `returnUrl` (`01-architecture.md` §12) |
| Local bypass and first run (`disabledForLocalAddresses`, `/api/v1/setup/*`) reached through DNS rebinding, cross-site forms or an untrusted proxy | Other website / internet → server | allowlist for the effective host (`Host`, or the forwarded host from a trusted proxy: IP literal, `localhost`, `general.allowed_hosts`), `Sec-Fetch-Site` checks (`Origin` when it is absent) on login and setup posts, `strict_content_type`, proxy headers from untrusted peers make a request non-local (`01-architecture.md` §12) |
| API docs (`/api/openapi.json`, `/api/docs`) | Browser → server; CDN → browser | Session required, pinned `swagger-ui-dist` with SRI, page-specific CSP, no inline script (`01-architecture.md` §12) |
| REST API `/api/v1/*` | Network → server | API key on every route, error shape, input validation, body limits (`02-contracts.md` §13) |
| WebSocket `/api/v1/ws` | Network → event bus | `apikey` query, close 4401/4403, no client commands (`02-contracts.md` §14) |
| Setup endpoints `/api/v1/setup/*` | Unauthenticated, first run only | `setup_required` / `forbidden` after setup (D10) |
| Webhooks (`/api/v1/webhook/{sonarr,radarr,bazarr}`) | *arr → server | API key, 1 MB limit, path mapping + `resolve_within`, idempotency (`02-contracts.md` §15) |
| Command API `POST /api/v1/command` | Scripts → server | API key, path validation (`01-architecture.md` §8) |
| CLI (`parlarr ...`) | Operator shell | Operator-trusted, but output rules of §5 still apply |
| Outbound integrations (Sonarr, Radarr, Bazarr, Jellyfin, Emby, Plex, notifications, LLM, transcription, update check, poster proxy) | Server → network | `core.http` policy, DNS-rebinding-safe connect, timeouts, redaction (D11) |
| Media files (probe, extract, OCR, audio extraction) | Untrusted bytes → subprocesses | Argument lists, timeouts, absolute paths, library roots (D12) |
| Subtitle content (embedded, sidecar, Bazarr) | Untrusted text → parser, LLM prompt, ASS output | Parser error handling, ASS escaping, prompt templating |
| LLM output | Untrusted JSON → pipeline, files, UI | `TRANSLATION_SCHEMA`, `validate_batch`, escaping, text-only rendering |
| Backups (create, download, upload, restore) | `/config` ↔ user; untrusted zip → `/config` | Member allowlist, zip-slip checks, manifest and revision checks, 2 GB limit (`01-architecture.md` §11) |
| Logs (viewer, download) | `/config/logs` → user | Redaction, file-name allowlist |
| Static files | Disk → browser | Served only from `frontend/dist` through `resolve_within` |

### 4.2 Authentication, sessions and the UI

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| SEC-01 | Every route under `/api/v1` requires the API key, except the routes `02-contracts.md` §13.1 marks **none** or **setup**. New routes are added under the authenticated parent router, never in `api/public.py` unless the table says so. | A test that walks `app.routes` and asserts 401 without a key for every `/api/v1` route not on the public list; the route's own "no key → 401" test. | blocker |
| SEC-02 | The API key is compared with `hmac.compare_digest`; it is 32 lowercase hex chars from `secrets`; it is accepted from `X-Api-Key` or `apikey` and nowhere else. | `api/auth.py`; auth tests. | blocker |
| SEC-03 | Session cookie `parlarr_session` is HttpOnly, SameSite=Strict, `Secure` on HTTPS (direct or via trusted proxy), path = URL base, HMAC-SHA256 signed with `session_secret`, carries user id, `session_epoch` and expiry, and an expired or tampered cookie, or one whose epoch is older than `users.session_epoch`, is rejected; a password change increments the epoch. | Cookie tests including a tampered signature, an expired timestamp, and a cookie issued before a password change (rejected afterwards). | blocker |
| SEC-04 | Passwords are hashed with `hashlib.scrypt` with a random per-user salt and parameters stored with the hash; verification is constant-time; no plaintext password is logged or stored. | `api/auth.py`; test that the stored hash is not the password and verifies. | blocker |
| SEC-05 | Before the first credentials exist, everything except `/ping`, static assets, the `/setup` page shells and `/api/v1/setup/*` answers 403 `setup_required` (page paths redirect to `/setup`); without a session only the `/login` and `/setup` page shells and static assets are served (`01-architecture.md` §12); after setup, `POST /api/v1/setup/credentials` answers 403 `forbidden`. | Setup tests for both states. | blocker |
| SEC-06 | `disabledForLocalAddresses` bypasses only the UI session, never the API key; the client address comes from `X-Forwarded-For` only when the direct peer is in `general.trusted_proxies`. A forged header from an untrusted peer does not grant local access, and any of `X-Forwarded-For`, `Forwarded`, `X-Real-IP` from a peer outside `trusted_proxies` makes the request non-local (logged, health warning). | Tests: forged `X-Forwarded-For: 127.0.0.1` from a public peer still needs a session; a proxy header from an untrusted private peer `172.18.0.2` requires a session and produces the health warning; local peer without a key gets 401 on the API. | blocker |
| SEC-07 | Auth failures (login, Basic, invalid API key) are rate-limited per client key (IPv4 address, IPv6 /64 prefix; an IPv4-mapped `::ffff:a.b.c.d` address counts as its IPv4 address for the key and the locality check): 10 failures in 5 minutes → 429 `rate_limited` with `Retry-After: 300`; success does not reset the window; the client address is trusted-proxy aware; the table is capped at 10,000 keys with eviction; a request with a valid API key is never answered 429. | Rate-limit tests: two addresses in one IPv6 /64 share a window; two different IPv4-mapped clients (`::ffff:192.0.2.1`, `::ffff:192.0.2.2`) have separate windows; after 10 failures from an address a request with the valid key from that address still succeeds; inserting 10,001 keys keeps the table at 10,000. | major |
| SEC-08 | `/login` redirects only to a same-origin `returnUrl` (relative path under the URL base); `//evil.example`, `https://evil.example` and backslash tricks fall back to the home page. | Open-redirect tests with those inputs. | major |
| SEC-09 | `/initialize.json` requires the session and sends `Cache-Control: no-store`; nothing else returns the API key except Settings → General by design (D10). | Endpoint test asserting the header and a 401 without a session. | blocker |
| SEC-10 | Security headers from `01-architecture.md` §12 are sent on the SPA (`X-Content-Type-Options`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, the CSP). The built `index.html` has no inline script, so the CSP holds without `'unsafe-inline'` scripts. | Header test; inspect `frontend/dist/index.html`. | major |
| SEC-11 | CORS is off unless `general.cors_allowed_origins` is set; then only exact origins match and credentials are never allowed. | CORS tests with an unlisted origin and a listed one. | major |
| SEC-12 | The SPA keeps the API key in memory (read from `/initialize.json` on load), not in `localStorage`, `sessionStorage` or a non-HttpOnly cookie, and puts it in URLs only where the browser builds the request (WebSocket, images, downloads; `03-ui.md` §1, D-U13). | Frontend API client code. | minor |
| SEC-13 | No `dangerouslySetInnerHTML`, `innerHTML` or Markdown-to-HTML rendering of server, LLM, subtitle, *arr or release-feed text; everything is rendered as React text. If release notes are shown, they are a link or sanitised plain text. | `grep -rn "dangerouslySetInnerHTML\|innerHTML" frontend/src`. | blocker |
| SEC-14 | `parlarr auth reset` and `parlarr apikey --regenerate` work only from the CLI (operator shell); regenerating the key in the UI invalidates the old key immediately, including open WebSocket connections; `parlarr auth reset` increments `session_epoch`, so cookies issued before it are rejected. | CLI tests; API test that the old key is rejected after regeneration; a cookie issued before `auth reset` is rejected. | major |
| SEC-15 | DNS rebinding and cross-site requests: the local bypass and `/api/v1/setup/*` are honoured only for an allowed effective host (IP literal, `localhost`, `general.allowed_hosts`). The effective host is `Host`, or for a trusted proxy the last `X-Forwarded-Host` value or else the `host=` of the last `Forwarded` element, and there is none when a trusted proxy sends neither. The `X-Forwarded-For` client is the rightmost address not in `trusted_proxies`; a trusted proxy that sends no `X-Forwarded-For` leaves the client address unknown (non-local; rate-limit key is the peer), never the peer's own address. `POST /login` and setup posts with a `Sec-Fetch-Site` other than `same-origin`/`none` are refused with 403. Without `Sec-Fetch-Site`, a mismatching `Origin` is refused with 403; FastAPI `strict_content_type` is not turned off (`01-architecture.md` §12). | Tests: `Host: evil.example` from `192.168.1.5` with `disabledForLocalAddresses` does not skip the session (`/initialize.json` → 401); `POST /api/v1/setup/credentials` with `Host: evil.example` → 403; setup and login posts with `Origin: https://evil.example` → 403; from trusted proxy `10.0.0.2`, `Host: 10.0.0.5:9797` with `X-Forwarded-Host: evil.example` and `X-Forwarded-For: 192.168.1.5` does not skip the session, and the same request with no forwarded host does not skip it either; a login through that proxy with `Host: parlarr:9797`, `X-Forwarded-Host: subs.example.com`, `Origin: https://subs.example.com` and `Sec-Fetch-Site: same-origin` succeeds; without `Sec-Fetch-Site`: through that proxy, `Host: parlarr:9797`, `X-Forwarded-Host: subs.example.com` and `Origin: https://subs.example.com` logs in, the same login with no forwarded host → 403, and from a direct peer `Host: subs.example.com:443` with `Origin: https://subs.example.com` logs in while `Origin: http://subs.example.com` → 403; from proxy `10.0.0.2`, `X-Forwarded-Host: 192.168.1.10, evil.example` does not skip the session; `X-Forwarded-For: 192.168.1.5, 203.0.113.9` from that proxy resolves to client `203.0.113.9` (not local); from that proxy, `X-Forwarded-Host: 192.168.1.10` with no `X-Forwarded-For` (and also with only `Forwarded: for=192.168.1.5`) does not skip the session (`/initialize.json` → 401); a JSON route given `Content-Type: text/plain` → 422 or 415. | blocker |
| SEC-16 | `/api/openapi.json`, `/api/docs` and `/api/docs/init.js` require the UI session; the docs page has no inline script, loads `swagger-ui-dist` only from a pinned jsDelivr URL with `integrity` and `crossorigin`, and is served with its own CSP (`01-architecture.md` §12). | Session-route table of `tests/api/test_auth_matrix.py`; docs page test checking the tags and the CSP header. | major |

### 4.3 REST API, WebSocket, webhooks and command API

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| SEC-20 | Every request body and query is a Pydantic model with bounds (string lengths, list sizes, numeric ranges, `pageSize` ≤ 500); unbounded lists are paged. | Route signatures; a validation test per new model. | major |
| SEC-21 | Body size limits hold (`01-architecture.md` §12): backup upload 2 GB, every other request body 1 MB, enforced while streaming (not after reading the whole body into memory); over the limit → 413 `payload_too_large`. | Tests that send limit + 1 bytes. | major |
| SEC-22 | Errors use the shape of `01-architecture.md` §10; 500s return a generic message plus `requestId` and never a traceback, SQL, secret or full path of another user's request. | Error handler test that raises inside a route and inspects the body. | blocker |
| SEC-23 | WebSocket: a wrong key closes with 4401, setup state closes with 4403, client messages other than `ping` are ignored, and no event payload contains a secret or an unredacted `error_message`. | `api/ws.py` tests; event model review. | blocker |
| SEC-24 | Webhooks: API key required; unknown `eventType` answers 200 `accepted=false`; unknown instance answers 422 `unknown_instance`; every path is mapped with `map_to_local` and checked with `resolve_within`; a rejected path answers 422 `path_not_allowed` and logs the file name only. | Webhook tests for each row of `02-contracts.md` §15.1, including a path outside the roots and a `..` path. | blocker |
| SEC-25 | Webhooks and the command API are idempotent: the same payload twice creates one job (dedupe) and deletes nothing twice. | Replay test. | major |
| SEC-26 | The Bazarr command from `/api/v1/integrations/bazarr/command` has the shape of `02-contracts.md` §15.2: every Bazarr placeholder is a standalone argument after a fixed single-quoted `sh -c` script that uses only quoted positional parameters, the script does not end in a double quote, and optional variables come last. Current Bazarr splits the command with `shlex`, replaces a placeholder only when it is a whole argument, drops empty values and runs the list without a shell, so paths with spaces, quotes, `$`, backticks and `$(...)` reach the webhook unchanged. The handler ignores forced subtitles and non-learning languages. | Test that replicates Bazarr's `pp_replace` (shlex split, whole-argument replacement, empty values dropped), runs the resulting argument list with `subprocess.run(shell=False)` and a stub `curl` on `PATH` that records its arguments, with hostile paths (`` it's $(touch pwned) "x" `id`.mkv ``) and an empty `{{provider}}`, and asserts the recorded `video=`/`subtitle=` values equal the paths and no file was created; handler tests. | major |
| SEC-27 | Path parameters that name files (`/system/backups/{name}`, `/system/logs/files/{name}`, `/mediacover/...`) accept only the known name pattern (no separators, no `..`) and resolve inside their own directory. | Tests with `../parlarr.db` and URL-encoded variants. | blocker |
| SEC-28 | Bulk and destructive endpoints (`/jobs/bulk`, `/outputs/delete`, `DELETE` routes, restore, restart) require the key like every other route and validate every id or path in the batch, failing the whole request on an invalid entry or reporting each entry's result. | Endpoint tests with one bad entry in a batch. | major |

### 4.4 Files, paths and subprocesses

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| SEC-30 | Every incoming path from webhooks, the command API, sync data and the UI/API is resolved with `core.paths.resolve_within(..., media_management.library_roots)` (after `map_to_local` for remote paths) before any file operation; empty `library_roots` rejects everything. | Tests: `..` escape, symlink leaving the roots, NUL byte, path under a sibling directory with a shared prefix (`/media/tv2` vs `/media/tv`). | blocker |
| SEC-31 | Output targets are computed from the canonical video path, re-checked with `resolve_within` for API-triggered jobs, and file patterns are validated (start with `{base}`, end with `.ass`, no path separator after substitution, including in `{lang}`/`{native}` values). | `pipeline/outputs.py` tests with a pattern containing `/` and a video name containing `..`. | blocker |
| SEC-32 | Parlarr never overwrites or deletes a file it did not create: writes and deletes check the `generated_files` registry and sha256 exactly as `01-architecture.md` §5 says; a modified or unregistered file is left alone with `output_modified` / `output_exists`. | One test per row of §5 step 2 and step 5. | blocker |
| SEC-33 | Media files are opened read-only; no code path writes, renames or deletes a video, a sidecar or any file outside the registry and `/config`. | `grep -rn "unlink\|rename\|replace\|rmtree\|open(.*['\"]w" backend/parlarr` and check each hit's target. | blocker |
| SEC-34 | Sidecar discovery and the file browser do not follow symlinks out of the roots, and the file browser lists only directory names outside the roots (D-A13); every action on a file still goes through `resolve_within`. | File browser tests with a symlink to `/etc`. | blocker |
| SEC-35 | Subprocesses (ffmpeg, ffprobe, tesseract) are started with argument lists, never a shell, always with a timeout, and file arguments are absolute paths so a file named `-y.mkv` cannot be read as an option. | `grep -rn "shell=True\|os.system\|create_subprocess_shell" backend/parlarr` is empty; a test with a leading-dash file name. | blocker |
| SEC-36 | Each job reads and writes only inside `/config/work/<its job id>/`; the id is an integer from the DB, never user text; `cleanup` never touches a running job's dir. | Work-dir helper; cleanup tests. | blocker |
| SEC-37 | Malformed or hostile media and subtitle files (truncated MKV, invalid UTF-8, huge cue counts, deeply nested ASS overrides, non-JSON ffprobe output) end in a domain error (`unreadable`, `ffmpeg_failed`) and never crash the worker or hang past the timeout; subtitle files above 10 MB or 20,000 cues are rejected as `unreadable` (`01-architecture.md` §12). | Tests with generated malformed fixtures. | major |
| SEC-38 | Static files are served only from `frontend/dist` through `resolve_within`; `/assets/../../parlarr.db` returns 404. | SPA serving test. | blocker |

### 4.5 Outbound requests (SSRF) and secrets

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| SEC-40 | Every outbound HTTP client is built with `core.http.create_client(OutboundPolicy(...))`, including the Anthropic SDK (given that client), Test endpoints, the poster proxy and the update check. | `grep -rn "httpx2.AsyncClient(\|httpx2.Client(\|urllib.request" backend/parlarr` finds only `core/http.py`. | blocker |
| SEC-41 | Link-local, cloud-metadata (`169.254.169.254`, `fd00:ec2::254`), multicast and unspecified destinations are refused unless the connection's `allow_link_local` is on; the transport connects to the vetted IP; redirects are off by default and, when a caller opts in, every hop is validated and pinned, and cross-origin hops drop credentials (`01-architecture.md` §12). | `core/http.py` tests: DNS answer switching between a public and a metadata address; a redirect to `169.254.169.254`. | blocker |
| SEC-42 | Every outbound call has an explicit timeout; retries honour `Retry-After` and use bounded exponential backoff with jitter. | Client code; retry tests with a 429 mock. | major |
| SEC-43 | Secrets are typed `SecretStr`; the read API returns `null` plus `<field>Set`; an omitted or `null` secret keeps the stored value, `""` clears it; Test endpoints merge the same way, but only while the destination origin (scheme, host, port) of the secret's URL field is unchanged; a changed origin with an omitted secret answers 422 (`01-architecture.md` §7). | `settings/secrets.py` tests and a GET/PUT round trip test per new secret field; same for `connections.config`; a PUT and a Test that change `base_url` to another host without the secret answer 422 and send no request to the new host. | blocker |
| SEC-44 | Secrets never reach logs, API errors, job `error_message`, events, connection test messages or notification bodies: values are registered with `core.redact` on load and save, and outbound error text is cut to 200 characters. | A test that triggers an upstream error echoing the key and asserts it is redacted in the log record, the API error and the job row. | blocker |
| SEC-45 | URLs carrying `apikey=` (webhooks, WebSocket, covers) are redacted in uvicorn access logs and in the log viewer. | Log test with a request to `/api/v1/ws?apikey=...`. | blocker |
| SEC-46 | Third-party responses are parsed defensively: unexpected types, missing fields and oversized bodies produce a `CheckResult` with `ok=false` or a domain error, never a 500 with the upstream body. | Mock server tests returning HTML, empty bodies and huge bodies. | major |
| SEC-47 | Proxied posters (`/api/v1/mediacover/...`) are fetched through `core.http`, accepted only with an `image/*` content type and a size cap, cached under `/config/cache/mediacover/` by connection id and title id (never by a remote file name). | Poster proxy tests. | major |
| SEC-48 | Audio that would leave the local network (`leaves_local_network()` true for the transcription URL) triggers the privacy notice (D14) before the first job uses it. | Transcription settings test; UI test (see UX-31). | major |

### 4.6 Subtitle content, LLM output and money

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| SEC-50 | Text from subtitles, Whisper and the LLM is escaped for ASS before it is written (`{`, `}`, `\` and line-break sequences), in inline and column renderers alike, so a cue cannot inject override tags or break the `[Events]` section. | Renderer tests with `{\pos(0,0)}`, `\N`, `\h` and a literal `}` in source, gloss and translation. | blocker |
| SEC-51 | LLM output is treated as untrusted data: it is validated against `TRANSLATION_SCHEMA` / `validate_batch`, never executed, never used as a file name or path, never used to choose which cue it belongs to without the index check, and shown in the UI as text. | `translate` tests with extra keys, wrong types, out-of-range `i` and duplicated `i`. | blocker |
| SEC-52 | Prompt templates are filled with `string.Template` from data only; user-editable templates are validated for unknown placeholders; subtitle text goes inside `$cues_json` as JSON, never concatenated into instructions. | `translate/prompts.py` tests. | major |
| SEC-53 | Budget caps cannot be bypassed by any enqueue path (webhooks, rules, command API, CLI, retries): every LLM request passes `ensure_budget`, `overrideBudget` needs an explicit user action, and unknown prices pause the job when `budgets.pause_on_unknown_price` is on. | Budget tests per enqueue path. | blocker |
| SEC-54 | Automatic enqueue paths (webhooks, rules, recommendations) cannot cause unbounded job creation: dedupe keys, the blocklist and rule budget guards apply. | Test that replays 100 identical webhooks and gets one job. | major |

### 4.7 Backups, logs, updates and deployment

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| SEC-60 | Restore accepts only the listed member names, rejects absolute paths, `..`, symlinks and duplicate names, checks `manifest.json` (`appName`, `dbRevision` ≤ current head), stages to `/config/restore/` and applies only at the next start; declared uncompressed sizes are summed against the 8 GB cap and free space before extraction, written bytes are counted during it, and the staged DB passes `PRAGMA integrity_check` and has `alembic_version`, `app_state` and `users` (`01-architecture.md` §11). | Backup tests with a zip-slip archive, a symlink member, a newer `dbRevision`, a zip bomb (small archive whose declared or actual size exceeds the cap), a member whose real size exceeds its declared size, and a non-SQLite or table-less `parlarr.db`. | blocker |
| SEC-61 | Backups are labelled sensitive in the UI, are downloadable only with the API key, and are never written outside `/config/backups/`. | Endpoint test; UI text. | major |
| SEC-62 | The log viewer and download serve only `parlarr.log` and `parlarr.log.1..5`, already redacted. | Log endpoint tests with other names. | blocker |
| SEC-63 | The update check only reads GitHub Releases through `core.http` and never downloads or runs code. | `jobs/maintenance/updates.py` read. | blocker |
| SEC-64 | The Docker image runs as non-root (`setpriv` to `PUID`/`PGID`), holds no secrets or build tokens in any layer, and exposes only 9797; the healthcheck uses `/ping`. | `docker/Dockerfile` and entrypoint; `docker history` on the built image. | blocker |
| SEC-65 | Workflows declare minimal `permissions:`, do not use `pull_request_target` with a checkout of PR code, pin actions to SHAs, and never echo secrets. `runs-on` keeps the fork fallback expression of `04-testing.md` §13; while the repository is public, use only GitHub-hosted runners, because a fork pull request can rewrite `runs-on` and reach any runner registered for the repository. Images go only to GHCR with the job's `GITHUB_TOKEN` (`packages: write` only on the push job; no registry secrets, brief D17); only the gated publish jobs of `release.yml` use the GitHub environment `publish`, whose deployment branches and tags are limited to `main` and `v*`, and a repository tag ruleset on `v*` restricts tag creation, update and deletion to the Maintain and Admin roles. Publishing fails closed: where the plan offers no environment deployment policy or tag ruleset (GitHub Free, private repository), `PUBLISH_ENABLED` stays unset; required reviewers are optional hardening (all stated in `docs/maintainers/releasing.md`); `docker.yml` never pushes. No document claims these gates protect the package: GitHub cannot limit `packages: write` to a branch, so the docs state that the image's integrity rests on who has write access to the repository ("Who can publish" in `releasing.md`). Trivy (PR-25) fails the build on HIGH or CRITICAL findings with a fix available (`ignore-unfixed: true`). | Workflow diff. | blocker |

---

## 5. UX

`03-ui.md` holds the page-by-page design; these items check that a diff follows it and the *arr conventions (D8).

### 5.1 Layout, navigation and consistency

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| UX-01 | The page sits in the shell (left sidebar, top search) at the route `03-ui.md` gives, highlights its sidebar entry, and works under a URL base (`PARLARR_URL_BASE=/parlarr`): links, assets, API and WebSocket URLs are all relative to it. | Playwright spec run with a URL base; screenshot. | major |
| UX-02 | Browser back/forward and deep links work: filters, sort, view mode (poster/table/overview) and the selected tab are in the URL or restored from persisted UI settings. | Playwright: reload a filtered view and get the same view. | minor |
| UX-03 | Pages follow the *arr look without copying their code or assets: toolbar actions at the top, tables with sortable headers, status badges, dark default and a working light theme. | Screenshots dark and light at 1440x900 and 390px. | minor |
| UX-04 | Dates and times use the `ui` section formats (`short_date_format`, `long_date_format`, `time_format`, `show_relative_dates`) through one shared formatter, never `toLocaleString()` scattered in components. | Grep for date formatting in the diff. | minor |
| UX-05 | Money shows as USD with two decimals (more for sub-cent per-cue costs), durations as `h:mm:ss` or the shared formatter, sizes with units. | Component tests with sample values. | minor |

### 5.2 States and feedback

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| UX-10 | Every data view has loading, empty, and error states; the empty state says what to do next (for example "Add a Sonarr connection" with a link). | Vitest per state; screenshots of the empty state. | major |
| UX-11 | API errors show the `message` of the error shape and the `requestId` (copyable) for 5xx; validation errors (`details[].loc`) appear next to the right form field. | Component test feeding a 422 response. | major |
| UX-12 | Every mutation shows progress (disabled button with a loader) and a result (notification or inline status); double-clicking does not submit twice. | Component tests. | minor |
| UX-13 | Live data (queue progress, job status, costs) updates from the WebSocket without a page reload; after a reconnect or a `resync` message the page refetches; a visible indicator shows when the connection is lost. | Vitest for the WebSocket hook; Playwright with the server stopped and restarted. | major |
| UX-14 | Job rows show the current stage name, a per-stage progress bar, overall progress, ETA (or "estimating" while null) and, for paused jobs, a readable `pause_reason` (budget day/month/job, unknown price) with the action that resumes it. | Activity page tests with each pause reason. | major |
| UX-15 | Failed jobs show a readable message for each `error_code` (`source_unavailable` lists every source kind's reason), with Retry and "Retry from scratch". | Component test per code family. | major |
| UX-16 | Test buttons (connections, backends) show the `CheckResult` message and details, succeed or fail visibly, and test the unsaved form values. | Settings and Connect tests. | major |

### 5.3 Forms, settings and safety

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| UX-20 | Settings forms render from `/api/v1/settings/schema`; custom widgets only for the `x-widget` values listed in `01-architecture.md` §6.1; `x-advanced` fields hide behind "Show advanced"; `x-show-if` hides dependent fields; `x-unit` shows units; `x-restart` fields show a "restart needed" notice after save. | Settings form tests driven by a sample schema containing each hint. | major |
| UX-21 | Secret fields show "set" / "not set" from `<field>Set`, never a value; clearing a secret is an explicit action (sends `""`); leaving the field untouched keeps the stored secret. | Component test of the secret input. | blocker (if a save wipes a secret) |
| UX-22 | Leaving a page with unsaved changes asks for confirmation (PR-14 guard), including in-app navigation and tab close. | Playwright. | major |
| UX-23 | Destructive or costly actions confirm first and say what will happen: delete outputs, regenerate (overwrites own files), restore backup (restart), regenerate API key (breaks existing integrations), bulk generate (count and estimated cost), "override budget". | Component tests that the action is not sent without confirming. | major |
| UX-24 | Before a generate that uses a paid backend, the UI shows the cost and time estimate (`translate.cost`, `/api/v1/estimate`) and the remaining daily/monthly budget (spec lesson 10). | Title detail and Recommendations tests. | major |
| UX-25 | Manual generate on a blocklisted item runs and says it bypassed the blocklist (§4.8). | Component test. | minor |
| UX-26 | Paths are picked with the file browser where the spec needs a path (library roots, path mappings) and long paths are truncated in the middle with the full path on hover and copy. | Media Management tests. | minor |

### 5.4 Accessibility, i18n and responsiveness

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| UX-30 | Every visible string goes through i18next with a key in the English locale; no literal user-facing text in JSX, notifications or `aria-label`s. Settings labels use `settings.<section>.<field>.label` / `.help` with the schema fallback. | Grep the diff for JSX text nodes; locale file diff. | major |
| UX-31 | The transcription privacy notice (D14) appears whenever the configured backend `leaves_local_network`, in Settings → Transcription and in the setup wizard. | Component test with a public URL. | major |
| UX-32 | Keyboard: every action is reachable by Tab, has a visible focus ring, dialogs trap focus and close with Escape, drag-and-drop lists (source priority) have keyboard move buttons. | Playwright keyboard-only walk of the page. | major |
| UX-33 | Icon-only buttons have an accessible name; form inputs have labels; status is not shown by colour alone (badges carry text or an icon). | Testing Library `getByRole(..., {name})` queries; screenshot. | major |
| UX-34 | Text and badge colours meet WCAG AA contrast (4.5:1 body text, 3:1 large text and UI parts) in dark and light themes; `color_impaired_mode` changes status colours as `03-ui.md` says. | Contrast check on the screenshots or a test over theme tokens. | minor |
| UX-35 | At 390 px wide the page is usable: no horizontal page scroll (tables scroll inside their container), the sidebar collapses, touch targets are at least 40 px. | 390 px screenshots. | minor |

### 5.5 Generated subtitles (the product's own UX)

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| UX-40 | Every learning cue has exactly three lines A (source, per-word colours), C (literal gloss, smaller, italic, colours matching A) and D (natural, white), plus B (transliteration) between A and C only when enabled for that script. | Golden `.ass` snapshots from invented cues, inline and column. | blocker |
| UX-41 | Gloss colours match the source token each gloss points at; one-to-many and many-to-one alignments keep consistent colours; adjacent words never share a colour. | Renderer tests built from `lit` pairs. | blocker |
| UX-42 | The default palette passes every D13 check (neighbours in normal vision and under protanopia, deuteranopia and tritanopia, contrast with the outline, chroma, distance from bright backgrounds, all pairs) and stays readable on dark and bright video with the configured outline; the prototype palette is not shipped, not even as a preset. | `tests/renderer/test_palette.py`. | major |
| UX-43 | Column layout keeps each gloss (and transliteration) under its word, wraps long cues into rows inside the max width, and lays RTL text out right to left word by word without relying on player bidi. | Column golden snapshots LTR and RTL; preview frame where libass is present. | blocker |
| UX-44 | Output files are written next to the video with the configured pattern, ASS as `utf-8-sig`, SRT as `utf-8` with three uncoloured lines. | `pipeline/outputs.py` tests. | major |

### 5.6 CLI

| ID | Check (passes when) | Proof | Sev |
|---|---|---|---|
| UX-50 | Commands, options and exit codes match `02-contracts.md` §16 (`generate`: 0 done, 1 failed, 2 usage, 3 paused, 130 interrupted). | CLI tests per exit code. | major |
| UX-51 | `--json` writes one parseable JSON document to stdout and nothing else (progress and logs go to stderr); `--dry-run` prints the plan and cost estimate and changes nothing; without `--yes` an estimate above $1 asks for confirmation. | CLI tests that parse stdout. | major |
| UX-52 | `--help` text exists for every command and option, and error messages say what to fix (for example "use --language; the file has audio in fr and de"). | CLI tests on `--help` and on `language_unresolved`. | minor |

---

## 6. Recurring misses

Walk this list on every PR; these are the items builders most often get wrong.

1. A new route without its "no key → 401" test, or added outside the authenticated router (SEC-01, CQ-62).
2. A migration whose `downgrade()` is empty or untested, or whose `down_revision` points at a stale head after `git merge origin/staging` (CQ-30, CQ-31).
3. `httpx2.AsyncClient(...)` created directly instead of through `core.http.create_client` (SEC-40).
4. A secret field typed `str` instead of `SecretStr`, or a secret echoed in an exception message that lands in `error_message` (SEC-43, SEC-44).
5. A path from a webhook or the API used before `map_to_local` and `resolve_within` (SEC-30).
6. A non-atomic write of a batch file or output, or the batch row marked `completed` before its file exists (CQ-26, CQ-43).
7. A loop over cues or chunks without `ctx.checkpoint()`, so cancel and shutdown wait for the grace timeout (CQ-41).
8. Blocking work on the event loop: pysubs2, fontTools, transliteration libraries or zip without `asyncio.to_thread` (CQ-21).
9. Fixtures or golden files that contain film dialogue or titles, or a test that copies the prototype material into the repo (CQ-91, CQ-92).
10. A libass test that skips in CI too, so the render path is never exercised (CQ-66).
11. Fixed ports in tests or Docker resources left behind (CQ-65).
12. A visible string without an i18n key, or a new page without dark/light/390 px screenshots (UX-30, CQ-74).
13. API changed but the generated TypeScript types were not regenerated (CQ-71).
14. ISO code confusion: `{lang}` must be ISO 639-1 when it exists, else 639-3; `{lang3}` is 639-2/B; Sonarr/Radarr language names go through `get_language` (CQ-05, UX-44).
15. Naive datetimes, float money, or seconds where the pipeline expects integer milliseconds (CQ-23, CQ-24).
16. A silent fallback: switching source after `select`, dropping a cue that failed validation, or catching an exception and returning an empty result (CQ-25, CQ-45, CQ-46).
17. A settings section whose fields or defaults differ from `01-architecture.md` §6.2, or that lacks one of `NAME`/`TITLE`/`TAB`/`ORDER`/`MODEL` (CQ-12).
18. A handler or scheduled task written but never registered in `api/lifespan.py` (CQ-14).
19. Unescaped `{`, `}` or `\` from subtitle or LLM text in ASS output (SEC-50).
20. A PR body without the "Decisions" list, the new-dependency evidence (D19) or `Closes #<issue>` (CQ-06, CQ-07, CQ-81).
21. A scope item left out with "can be added later" (CQ-01).
