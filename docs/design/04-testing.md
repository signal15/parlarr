# Parlarr — test strategy

Status: binding (precedence: `00-brief.md` > `spec.md` > `01-architecture.md`, `02-contracts.md`, this file > `docs/milestones/build-plan.md`).
Owner: PR-00 (#1). PR numbers are build-plan ids (`PR-NN`, issue `#NN+1`). Names of modules, classes, endpoints and settings come from `01-architecture.md` and `02-contracts.md`; this file adds only test-side names.

This file says what is tested, where the tests live, which shared test infrastructure exists, who builds it and how CI runs it. Files marked **verbatim** below must be created byte-for-byte from this document by whichever PR needs them first, so parallel PRs add identical files and merge cleanly (the same trick as `core/health.py`, `02-contracts.md` §1.4). Changing a verbatim file later requires updating this document in the same PR. §5.1 says which copy wins for the files that reached staging before this document did.

---

## 0. Rules every test follows

1. **Test at the layer users reach** (brief §4). Drive HTTP endpoints, the WebSocket and the CLI; helpers get unit tests in addition, not instead.
2. **No network.** An autouse guard (§5.1) fails any connection to a non-loopback address and answers every real DNS lookup with `socket.gaierror(EAI_NONAME)`, exactly like a name that does not exist, so code under test takes its normal "cannot resolve" path. Remote services are always mocks on `127.0.0.1`.
3. **No copyrighted material** (brief D18). Media is generated at test time (§6), dialogue comes from the invented corpus (§7), artwork is generated (§12.1). Nothing from the prototype folder (§10) is ever written into the repo, golden files, logs pasted into PRs, or screenshots.
4. **Never bind a fixed port.** Servers bind port 0 (or a free port found by binding port 0) on `127.0.0.1`. Docker resources get unique names (`parlarr-test-<purpose>-<pid>-<random>`) and are removed in a `finally`/`trap`.
5. **Deterministic.** No sleeping to synchronise (poll with a deadline: `tests.helpers.wait_for`, `anyio.fail_after`), no dependence on wall-clock time or random order, fixed seeds, unique temp dirs (`tmp_path`).
6. **Every test cleans up**: temp dirs via `tmp_path`, servers via context managers, subprocesses killed in `finally`, `httpx2` clients closed (unclosed resources are errors, §4).
7. **Every hard-won lesson of spec §1 is a named test** (§2.2). Every API route has an auth test (§5.3).
8. **CI never skips silently**: tools that CI guarantees are listed in `PARLARR_REQUIRE`, which turns their skips into failures (§3).

---

## 1. Layers and locations

| Layer | Tool | Location | Marker | Runs in | Owner of the infrastructure |
|---|---|---|---|---|---|
| Backend unit | pytest + anyio | `tests/<package>/test_<module>.py` (mirrors `backend/parlarr/<package>/`) | none | `backend.yml` | PR-01 |
| Backend API | pytest, `httpx2.AsyncClient` over `httpx2.ASGITransport` with the app lifespan | `tests/api/` | none | `backend.yml` | PR-03 |
| Backend integration | pytest, real ASGI mock servers on sockets, synthetic media, subprocesses | `tests/integration/` and next to the unit tests when area-local | `integration` | `backend.yml` | PR-06 (media), PR-07/08/12/13 (mocks) |
| Database | pytest against SQLite and PostgreSQL | `tests/db/` and any test using the `engine` fixture | `postgres` (PostgreSQL parameter only) | `backend.yml` (`test-postgres` job) | PR-03 |
| CLI | pytest, `subprocess` (`uv run parlarr ...`) or `parlarr.cli.main(argv)` in-process | `tests/cli/` | none / `integration` | `backend.yml` | PR-01, PR-10 |
| Backend e2e | pytest, `parlarr demo` subprocess | `tests/e2e/` | `e2e` | `e2e.yml` | PR-26 |
| Frontend unit | Vitest + Testing Library (jsdom) | `frontend/src/**/*.test.ts(x)` (co-located) | — | `frontend.yml` | PR-04 |
| Frontend screenshot specs | Playwright (Chromium) against `vite preview` with `page.route` API mocks (`03-ui.md` §13) | `e2e/screens/<area>.spec.ts`, mocks `e2e/mocks/` (config `e2e/playwright.config.ts`) | — | `frontend.yml` | PR-04 |
| Full-stack e2e | Playwright against `parlarr demo` | `e2e/flows/*.spec.ts` (config `e2e/flows.config.ts`; `e2e/` is one pnpm package with its own `package.json` and `pnpm-lock.yaml`, created by PR-04) | — | `e2e.yml` | PR-26 |
| Docker smoke | `scripts/docker_smoke.sh` | — | — | `docker.yml`, `release.yml` | PR-25 |

Directory layout of `tests/`:

```
tests/
├── __init__.py               empty (tests is a package; imports are "from tests.x import y")
├── conftest.py               verbatim §5.1 (aligned by PR-03)
├── helpers.py                verbatim §5.1 (aligned by PR-03)
├── corpus.py                 verbatim §7.2
├── plugins/                  area fixtures, auto-loaded (§5.2); __init__.py empty
├── mocks/                    ASGI mock servers (§8); __init__.py empty; __main__.py runner (PR-26)
├── synth/                    synthetic media (§6): timeline.py (verbatim), media.py, pgs.py, vobsub.py, font8x8.py, png.py
├── demo/                     demo seed used by `parlarr demo` (PR-26, §12.1)
├── fixtures/
│   ├── corpus/<lang>.json    verbatim Appendix A
│   ├── golden/<area>/        golden files (§9)
│   ├── subtitles/            small hand-written invented edge-case files (§6.5)
│   ├── transcripts/          invented Whisper verbose_json documents (§8.2)
│   └── webhooks/{sonarr,radarr,bazarr}/   invented webhook payloads (§8.6)
├── test_corpus.py            verbatim §7.1
├── test_import_layers.py     PR-03 (01 §1.1)
├── core/ db/ settings/ api/ cli/ sources/ transcribe/ translate/ transliterate/ renderer/
├── integrations/ jobs/ pipeline/ library/
├── integration/              cross-package flows
└── e2e/                      PR-26
```

Every test directory has an empty `__init__.py` (so equal module names in different packages do not clash).

---

## 2. Naming

### 2.1 General

- Files: `test_<module>.py` for the module under test (`tests/sources/test_gate.py` tests `parlarr/sources/gate.py`); cross-module flows `tests/integration/test_<flow>.py`.
- Functions: `test_<subject>_<expected behaviour>[_<condition>]`, written as a sentence: `test_gate_rejects_track_marked_forced`, `test_generate_resumes_at_first_missing_batch_after_kill`. No numbered tests (`test_1`), no classes unless they share a fixture setup.
- Parametrised cases get readable ids (`pytest.param(..., id="pgs-sidecar")`).
- Fixtures: nouns (`synth_media`, `whisper_mock`, `api_client`); factories end in `_factory` only when they take arguments.
- Golden files: `<area>/<case>.<ext>` in snake_case (`inline/fr_acd.ass`), §9.
- Mock modules: `tests/mocks/<service>.py` exposing `create_app(...) -> MockServer` (§8).
- Frontend: `<Component>.test.tsx` next to the component; Playwright specs `e2e/flows/NN-<flow>.spec.ts` (full-stack flows) and `e2e/screens/<area>.spec.ts` (screen specs, `03-ui.md` §13).

### 2.2 Lesson tests (spec §1, brief §4)

Lesson tests are named `test_lessonN_<slug>` (N = lesson number, no zero padding). The build plan's "Required tests" name them per PR; this table repeats those names so reviewers can check them in one place. UI lesson checks (`lesson1: title detail shows why a track was rejected`, `lesson4: editor shows original and fixed source text`, `lesson7: resume after restart mid-job`, `lesson8: status page warns when libass is missing`) are Vitest or Playwright tests with the same wording in their title.

| Lesson | Tests (owner PR) |
|---|---|
| 1 Subtitle tracks lie | `test_lesson1_forced_disposition_rejected`, `test_lesson1_forced_title_rejected`, `test_lesson1_partial_track_rejected_by_cue_ratio` (6/28 = 0.21 < 0.6 on the synthetic file), `test_lesson1_mostly_other_language_rejected` (06); `test_lesson1_select_skips_forced_track` (10); `test_lesson1_hybrid_reference_never_forced_track` (18) |
| 2 Image subtitles need OCR | `test_lesson2_image_track_needs_ocr` (PGS and VobSub, embedded and sidecar), `test_lesson2_ocr_off_by_default` (06); `test_lesson2_ocr_used_only_when_enabled` (10) |
| 3 Bilingual tracks | `test_lesson3_bilingual_track_split` (06) |
| 4 Transcripts have typos | `test_lesson4_source_fix_recorded_in_notes` (mock answer for corpus line `fr-006`) (08); `test_lesson4_source_fixed_flag_and_original_text_persisted` (10); `test_lesson4_fusion_takes_names_from_subtitles` (18) |
| 5 Whisper | `test_lesson5_compression_ratio_does_not_drop_dialogue`, `test_lesson5_exact_repeats_collapsed`, `test_lesson5_letterless_and_credit_junk_dropped` (05); `test_lesson5_hallucination_hook_applied` (07); `test_lesson5_hybrid_keeps_cues_whisper_skipped` (18) |
| 6 Word alignment | `test_lesson6_cue_rejects_gloss_index_out_of_range`, `test_lesson6_one_to_many_and_many_to_one_lit_pairs_valid` (01); `test_lesson6_verify_flags_bad_token_index` (05); `test_lesson6_invalid_gloss_index_rejected_or_repaired` (08); `test_lesson6_cue_update_rejects_bad_token_index` (19); `test_lesson6_column_gloss_under_its_token` (20) |
| 7 Resumable and verifiable batches | `test_lesson7_contamination_guard_flags_swapped_batch` (05); `test_lesson7_resume_from_first_missing_cue` (08); `test_lesson7_completed_batches_survive_restart` (09); `test_lesson7_resume_after_kill` (R3, §11), `test_lesson7_work_dirs_isolated_per_job` (R8) (10) |
| 8 libass | `test_lesson8_capabilities_reports_libass` (01); `test_lesson8_system_status_reports_libass` (03); `test_lesson8_preview_requires_libass` (21); `test_lesson8_image_ffmpeg_has_libass` (25, also asserted by `scripts/docker_smoke.sh`) |
| 9 Remote transcription is first-class | `test_lesson9_remote_backend_is_default` (07); `test_lesson9_compose_example_points_transcription_at_remote_host` (25) |
| 10 Cost reality | `test_lesson10_estimate_uses_price_table` (08; includes the 1,400-cue film estimate with a Sonnet-class price entry); `test_lesson10_budget_cap_pauses_job`, `test_lesson10_unknown_price_pauses_when_configured` (09); `test_lesson10_dry_run_prints_estimate` (10); `test_lesson10_recommendation_includes_cost_estimate` (17) |

---

## 3. Markers and selection

| Marker | Meaning | Skips unless | Selected by default locally | CI |
|---|---|---|---|---|
| `libass` | Needs ffmpeg with libass (`subtitles` filter): preview frames, rendered example frames | ffmpeg has the `subtitles` filter | yes (skips on the Homebrew ffmpeg) | runs; `PARLARR_REQUIRE` contains `libass` |
| `slow` | Takes more than ~5 s (process kill tests, long synthetic runs) | — | yes; `make test-unit` deselects it | runs |
| `postgres` | Runs against PostgreSQL | `PARLARR_TEST_POSTGRES_URL` is set | no (deselected by `addopts`) | `test-postgres` job |
| `integration` | Real sockets (mock servers), subprocesses, synthetic media or several packages end to end | — | yes; `make test-unit` deselects it | runs |
| `e2e` | Starts the full app (`parlarr demo`) as a subprocess | — | no (deselected by `addopts`) | `e2e.yml` |

Tool fixtures that skip (not markers): `ffmpeg` (ffmpeg and ffprobe on PATH), `tesseract` (tesseract CLI with `eng` and `fra` traineddata; PR-06 adds it to `tests/plugins/synth.py`). Every skip goes through `tests.helpers.require(name, available, reason)`.

`PARLARR_REQUIRE` is a comma-separated list of `ffmpeg`, `libass`, `tesseract`, `postgres`. When a listed requirement is missing the test **fails** instead of skipping. CI sets `ffmpeg,libass,tesseract` in the SQLite job and `postgres` in the PostgreSQL job.

`-m` on the command line replaces the default selection (`uv run pytest -m postgres`, `uv run pytest -m e2e`).

---

## 4. pytest and coverage configuration (verbatim in `pyproject.toml`, PR-01)

```toml
[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["."]
addopts = ["-ra", "--strict-markers", "--strict-config", "-m", "not postgres and not e2e"]
xfail_strict = true
faulthandler_timeout = 300
filterwarnings = ["error"]
markers = [
  "libass: needs an ffmpeg built with libass",
  "slow: takes more than 5 s",
  "postgres: runs against PARLARR_TEST_POSTGRES_URL",
  "integration: real sockets, subprocesses or synthetic media",
  "e2e: starts the full app",
]

[tool.coverage.run]
branch = true
source = ["parlarr"]
concurrency = ["thread", "greenlet"]

[tool.coverage.report]
fail_under = 85
show_missing = true
skip_covered = true
exclude_also = ["if TYPE_CHECKING:", "raise NotImplementedError", "^\\s*\\.\\.\\.$", "if __name__ == .__main__.:"]
```

- `filterwarnings = ["error"]` makes unclosed sockets/clients, un-awaited coroutines and deprecations fail. A third-party warning that cannot be fixed gets a narrow `"ignore:<message>:<Category>:<module>"` entry with a comment naming the upstream issue.
- `concurrency = ["thread", "greenlet"]` is required: SQLAlchemy's async engine runs ORM code in greenlets, which coverage otherwise misses.
- Every test gets 120 s for its setup, call and teardown (`tests/plugins/timeout.py`, issue #82; ini option `test_timeout`, `-o test_timeout=0` turns it off). A test that takes longer prints its node id, the stack of every thread and every task of the event loop the main thread runs, and ends the run with exit status 1, so a hang fails the job within minutes instead of using up `timeout-minutes` (pytest-timeout's `thread` method with the standard library). `faulthandler_timeout` still dumps all stacks after 300 s, for a hang that holds the GIL; CI jobs also have `timeout-minutes`. No `pytest-timeout` dependency.
- Async tests use `@pytest.mark.anyio`; the backend is asyncio only (`anyio_backend` fixture, §5.1).
- Dev dependencies (dependency group `dev`, PR-01): `pytest`, `pytest-cov`, `anyio` (its pytest plugin), plus what the app already uses (`httpx2`, `uvicorn`, `starlette` via FastAPI, `python-multipart`). No `pytest-asyncio`, `pytest-socket`, `freezegun`, `respx`, `pytest-timeout` or `asgi-lifespan`: §5 covers their jobs with the standard library.

---

## 5. Shared fixtures and helpers

### 5.1 Root files (verbatim, aligned by PR-03)

**Current state and which copy wins.** PR-01 (#31) and PR-05 (#35) merged before this document. Staging already has `tests/__init__.py`, an `__init__.py` in every test directory, `tests/plugins/__init__.py` and the `pyproject.toml` blocks of §4 (identical to §4). It also has `tests/conftest.py`, `tests/helpers.py`, `tests/corpus.py`, `tests/test_corpus.py` and `tests/synth/timeline.py`, but with an earlier draft of the blocks in this document: one-line docstrings, a DNS guard that raises `RuntimeError` instead of `socket.gaierror(EAI_NONAME)`, and lines longer than 100 characters. For that reason these five files are listed in `extend-exclude` under `[tool.ruff]`. The open wave-2 PRs (PR-06 #39, PR-07 #36, PR-08 #37) carry the same earlier draft plus their own earlier versions of `tests/mocks/base.py` and `tests/mocks/server.py`. The seven files (the five above plus the two mock files) are the *aligned files*, and these rules apply to them:

1. **Until PR-03 merges, the staging copy wins.** No PR other than PR-03 edits an aligned file that is on staging. When a PR merges `origin/staging` and gets a conflict in an aligned file, it takes staging's version. A PR that needs `tests/mocks/base.py` or `tests/mocks/server.py` before either file is on staging keeps its own copy. The first copy to merge becomes the staging copy, and later PRs take it.
2. **PR-03 aligns.** In its last merge of `origin/staging` before review, PR-03 replaces every aligned file then on staging with the byte-identical block from this document. It adds `tests/mocks/__init__.py` (empty) if the mock files are present without it, and deletes the `extend-exclude` list and its comment from `[tool.ruff]`. It then runs `make check`. The blocks pass `ruff check` and `ruff format --check` with the repository's settings, and the staging suite passes with them; this was checked against staging at `ddb7538`. If a test on staging depends on the earlier behaviour, for example on the guard raising `RuntimeError`, PR-03 adapts that test and leaves the block unchanged.
3. **After PR-03 merges, this document wins.** A PR that adds an aligned file which is not yet on staging copies the block from this document. An open PR that carries an earlier copy replaces it with the block when it merges `origin/staging`. Every aligned file on staging must equal its block, and reviewers check this (05 §2).

Until PR-03 merges, §0 rule 2 and D-T3 describe the target behaviour. The staging guard already blocks non-loopback connections and real DNS lookups, but a lookup raises `RuntimeError`. PR-03 also adds `scripts/check_coverage.py` (§14), the Makefile targets `test-unit` and `golden` (§16) and the coverage step of `backend.yml` (§13). Until then a PR checks coverage with `uv run pytest --cov`.

`tests/helpers.py`:

```python
"""Test helpers shared by every test package (docs/design/04-testing.md section 5.1)."""

from __future__ import annotations

import difflib
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from functools import cache
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).parent
GOLDEN_DIR = TESTS_DIR / "fixtures" / "golden"
REQUIRED = {
    name.strip() for name in os.environ.get("PARLARR_REQUIRE", "").split(",") if name.strip()
}


def require(name: str, available: bool, reason: str) -> None:
    """Skip when a tool is missing, or fail when PARLARR_REQUIRE lists it.

    CI must not skip silently.
    """
    if not available:
        if name in REQUIRED:
            pytest.fail(f"{reason} (required by PARLARR_REQUIRE)")
        pytest.skip(reason)


@cache
def has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


@cache
def has_libass() -> bool:
    if not has_ffmpeg():
        return False
    out = subprocess.run(
        ["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True, check=False
    ).stdout
    return any(line.split()[1:2] == ["subtitles"] for line in out.splitlines() if line.strip())


class Golden:
    def __init__(self, request: pytest.FixtureRequest) -> None:
        self.update = bool(request.config.getoption("--update-golden"))

    def check(self, actual: str | bytes, name: str) -> None:
        """Compare with tests/fixtures/golden/<name>, e.g. name="inline/fr_acd.ass"."""
        data = actual.encode() if isinstance(actual, str) else actual
        path = GOLDEN_DIR / name
        if self.update:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            return
        if not path.exists():
            pytest.fail(f"golden file {path.relative_to(TESTS_DIR)} is missing; run: make golden")
        expected = path.read_bytes()
        if data != expected:
            diff = difflib.unified_diff(
                expected.decode(errors="replace").splitlines(),
                data.decode(errors="replace").splitlines(),
                "golden",
                "actual",
                lineterm="",
            )
            pytest.fail(f"{path.relative_to(TESTS_DIR)} differs:\n" + "\n".join(list(diff)[:80]))


def wait_for(
    predicate: Callable[[], object], *, timeout: float = 10, interval: float = 0.05
) -> object:
    """Poll until predicate() is truthy.

    This is the only allowed way to wait for another thread or process.
    """
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() > deadline:
            pytest.fail(f"condition not met within {timeout} s")
        time.sleep(interval)
```

`tests/conftest.py`:

```python
"""Root test configuration (docs/design/04-testing.md section 5.1).

Area fixtures live in tests/plugins/*.py.
"""

from __future__ import annotations

import ipaddress
import os
import pkgutil
import socket
from collections.abc import Callable

import pytest

from tests.helpers import TESTS_DIR, Golden, has_ffmpeg, has_libass, require

pytest_plugins = [
    f"tests.plugins.{m.name}" for m in pkgutil.iter_modules([str(TESTS_DIR / "plugins")])
]


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--update-golden", action="store_true", help="rewrite golden files from the current output"
    )


def pytest_configure(config: pytest.Config) -> None:
    if config.getoption("--update-golden") and os.environ.get("CI"):
        raise pytest.UsageError("--update-golden is refused when CI is set")


def pytest_runtest_setup(item: pytest.Item) -> None:
    if item.get_closest_marker("libass"):
        require("libass", has_libass(), "ffmpeg without libass")
    if item.get_closest_marker("postgres"):
        require(
            "postgres",
            bool(os.environ.get("PARLARR_TEST_POSTGRES_URL")),
            "PARLARR_TEST_POSTGRES_URL is not set",
        )


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def ffmpeg() -> None:
    require("ffmpeg", has_ffmpeg(), "ffmpeg/ffprobe not installed")


class NetworkBlockedError(OSError):
    """An OSError, so socket.create_connection closes the socket before re-raising."""


def _ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return None


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never leave the machine: only loopback connections and no real DNS lookups."""
    real_connect = socket.socket.connect
    real_getaddrinfo = socket.getaddrinfo

    def connect(self: socket.socket, address: object) -> None:
        if self.family in (socket.AF_INET, socket.AF_INET6):
            ip = _ip(str(address[0]))  # type: ignore[index]
            if ip is None or not ip.is_loopback:
                raise NetworkBlockedError(f"network access to {address!r} in a test")
        real_connect(self, address)  # type: ignore[arg-type]

    def getaddrinfo(host: object, *args: object, **kwargs: object) -> object:
        name = host.decode() if isinstance(host, bytes) else host
        if isinstance(name, str) and name != "localhost" and _ip(name) is None:
            # gaierror, as for a name that does not exist, so code under test takes its normal
            # "cannot resolve" path; tests that need an answer use the fake_dns fixture.
            raise socket.gaierror(socket.EAI_NONAME, f"DNS lookup of {name!r} in a test")
        return real_getaddrinfo(host, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


@pytest.fixture
def fake_dns(monkeypatch: pytest.MonkeyPatch) -> Callable[[dict[str, list[str]]], None]:
    """fake_dns({"nas.example": ["192.168.1.10"]}) makes getaddrinfo answer from the mapping."""

    def install(mapping: dict[str, list[str]]) -> None:
        def getaddrinfo(host: str, port: object, *args: object, **kwargs: object) -> list[tuple]:  # type: ignore[type-arg]
            if host not in mapping:
                raise socket.gaierror(socket.EAI_NONAME, f"fake_dns has no entry for {host}")
            result = []
            for addr in mapping[host]:
                family = socket.AF_INET6 if ":" in addr else socket.AF_INET
                sockaddr = (
                    (addr, port or 0, 0, 0) if family == socket.AF_INET6 else (addr, port or 0)
                )
                result.append((family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr))
            return result

        monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)

    return install


@pytest.fixture
def golden(request: pytest.FixtureRequest) -> Golden:
    return Golden(request)
```

Area fixtures go in `tests/plugins/<area>.py`, never in `tests/conftest.py`, so parallel PRs do not edit the same file. Tests import helpers as `from tests.helpers import wait_for`.

### 5.2 Plugins (area fixtures)

| Plugin | Owner | Fixtures |
|---|---|---|
| `tests/plugins/app.py` | PR-03 | `config_dir` (tmp `PARLARR_CONFIG_DIR` with the bootstrap env vars set via `monkeypatch.setenv`), `db_url` (parametrised: `sqlite` always, `postgres` as `pytest.param(..., marks=pytest.mark.postgres)` from `PARLARR_TEST_POSTGRES_URL`, each test gets its own database/schema), `engine`, `app` (`create_app()` run inside `app.router.lifespan_context(app)`), `api_client` (`httpx2.AsyncClient(transport=httpx2.ASGITransport(app, client=("127.0.0.1", 50000)), base_url="http://parlarr.test")` with `X-Api-Key`), `anon_client` (no key), `remote_client` (client address `203.0.113.7`, for local-address bypass and rate-limit tests), `setup_done` (credentials created through `/api/v1/setup/*`, returns user, password, API key), `ws_connect` (WebSocket via `starlette.testclient.TestClient` in a thread) |
| `tests/plugins/synth.py` | PR-06 | `synth_media` (session; §6.4), `synth_media_factory`, `tesseract` |
| `tests/plugins/whisper.py` | PR-07 | `whisper_mock` (MockServer), `whisper_url` (served on a socket) |
| `tests/plugins/llm.py` | PR-08 | `anthropic_mock`, `anthropic_url`, `openai_mock`, `openai_url`, `translation_settings` (TranslationSettings pointing at the mocks, `retries` and backoff near zero) |
| `tests/plugins/jobs.py` | PR-09 | `job_runner` (starts lanes against the test DB, stops them), `clock` (§5.4) |
| `tests/plugins/pipeline.py` | PR-10 | `generate` (enqueue + wait helper), `reference_output` (session: bytes of an uninterrupted run, §11), `crash_snapshot` (§11) |
| `tests/plugins/arr.py` | PR-12 | `arr_library` (invented library on top of `synth_media`), `sonarr_mock`, `radarr_mock`, `webhook_payload(kind, event)` |
| `tests/plugins/integrations.py` | PR-13 | `bazarr_mock`, `jellyfin_mock`, `emby_mock`, `plex_mock`, `notify_mock`, `smtp_sink` |
| `tests/plugins/timeout.py` | HANG-FIX (#82) | none: the per-test timeout of §4 |
| `tests/plugins/usage.py` | USAGE-APP (#97) | none: an autouse fixture that points `PARLARR_USAGE_URL` at a closed local port and clears `PARLARR_ANONYMOUS_USAGE` and `PARLARR_CONTAINER` (brief D22) |

A plugin may use fixtures of plugins owned by PRs it depends on.

### 5.3 API tests

- `tests/api/test_auth_matrix.py` (PR-03) walks `app.routes`: every route under `/api/v1/` that is not in the public allowlist (`/api/v1/setup/status`; the setup routes behave as `01-architecture.md` §12 says) is called without a key (expects 401 with the error shape of `02-contracts.md`, or 403 `setup_required` before setup), with a wrong key (401) and with a valid `?apikey=` (accepted on every key route, brief D10; expects success or the route's own validation error, never 401). Path parameters are filled with `1`, bodies with `{}`. New routes from later PRs are covered automatically; a route that needs another expectation is added to an explicit table in that file with a comment. A second table lists the session routes outside `/api/v1/` (`/initialize.json`, `/logout`, `/api/openapi.json`, `/api/docs`, `/api/docs/init.js`): each answers 401 (or redirects to `/login` for pages) without a session, even with a valid API key, and succeeds with one.
- The WebSocket gets its own tests: wrong key closes with 4401, setup state with 4403, `hello` first, `ping`/`pong`, `resync` after overflow (PR-03).
- Error responses are compared against the error shape and code table (`02-contracts.md`), and every error body is checked for secrets (a `secrets` list of every configured secret value, asserted absent from body and logs via `caplog`).

### 5.4 HTTP fakes, time and randomness

- **Unit tests** of a client fake HTTP with `httpx2.MockTransport(handler)`, or reuse a mock app in-process with `httpx2.ASGITransport(app=mock)`. Outbound clients are built by `parlarr.core.http.create_client`; production modules call it as a module attribute (`from parlarr.core import http` … `http.create_client(...)`), so one fixture can `monkeypatch.setattr(parlarr.core.http, "create_client", fake)` and return a client on the fake transport. Classes that already accept an injected `httpx2.AsyncClient` (the Anthropic SDK's `http_client`) get it injected directly.
- **Integration tests** serve the mock on `127.0.0.1:0` (`tests.mocks.server.serve`) and give the real base URL to the real client, so `core.http`'s validation and vetted-IP connection run for real (loopback is allowed by `OutboundPolicy`).
- **SSRF tests** of `core.http` use `fake_dns` to map invented names to private, link-local, metadata (`169.254.169.254`), multicast and unspecified addresses, and a rebinding case (first lookup public, second private).
- **Time**: code whose behaviour depends on time (budget windows, rate limits, scheduler, retention, ETA) reads it through a module-level `now()`/`monotonic()` function or a parameter; tests monkeypatch it through the `clock` fixture (PR-09). Retry backoff delays come from settings or a module constant that tests set near zero; no test spends more than 1 s in retries.
- **Randomness**: anything random (jitter, API keys) is either asserted by property (format, range) or seeded.
- **Concurrency**: assert ordering only where the code guarantees it; wait with `wait_for` or events, never `sleep`.

---

## 6. Synthetic media generator (PR-06)

Built at test time from ffmpeg `lavfi` sources and the invented corpus; cached for the test session in `tmp_path_factory`. Nothing generated is committed (brief D18; `check_no_media.py` would fail anyway).

### 6.1 Timeline (verbatim `tests/synth/timeline.py`)

Shared by the media generator (PR-06), the whisper mock (PR-07) and the demo (PR-26), so it is verbatim:

```python
"""Synthetic timeline shared by the media generator and the mock servers.

See docs/design/04-testing.md section 6.1.

Copied verbatim from the doc, so every PR that adds it adds the identical file.
"""

from __future__ import annotations

from typing import Any

from tests.corpus import UNSPACED, lines

DURATION_MS = 60_000
CUE_COUNT = 28
FORCED = frozenset(k for k in range(CUE_COUNT) if k % 5 == 2)  # 6 cues: ratio 6/28 = 0.21 < 0.6


def cue_span(k: int) -> tuple[int, int]:
    """Cue k (0-based) of every synthetic track: 1.6 s long, one every 2 s, starting at 1 s."""
    start = 1_000 + 2_000 * k
    return start, start + 1_600


def script(language: str, count: int = CUE_COUNT) -> list[tuple[int, int, dict[str, Any]]]:
    """(start_ms, end_ms, corpus line) for cues 0..count-1.

    Cycles through the language's corpus lines.
    """
    corpus_lines = lines(language)
    return [(*cue_span(k), corpus_lines[k % len(corpus_lines)]) for k in range(count)]


def words(
    language: str, start_ms: int, end_ms: int, line: dict[str, Any]
) -> list[tuple[int, int, str]]:
    """Word timings for the mock whisper server.

    Whitespace words (tokens for unspaced scripts), spread evenly over the cue.
    """
    parts = list(line["tokens"]) if language in UNSPACED else line["text"].split()
    step = (end_ms - start_ms) // len(parts)
    return [(start_ms + i * step, start_ms + (i + 1) * step, part) for i, part in enumerate(parts)]
```

### 6.2 The synthetic file and its sidecars

Base name **`Parlarr Test Pattern (2024)`**; 60 s; container Matroska.

| Stream | Codec | Tags / disposition | Content | Gate expectation (French) |
|---|---|---|---|---|
| 0 | `mpeg4` video 320x180, 10 fps | — | `testsrc2` pattern | — |
| 1 | `aac` mono 16 kHz, 32 kb/s | `language=fre` | 440 Hz tone (`audio="tone"`, default) or silence (`audio="silent"`) | — |
| 2 | `subrip` | `language=fre`, `title=Français` | 28 cues: `script("fr")` texts | accepted, `usable_as="text"` |
| 3 | `subrip` | `language=fre`, `title=Forced`, disposition `forced` | the 6 cues of `FORCED` | rejected: `forced_flag`, `title_keyword`, `low_cue_ratio` (6 vs 28) |
| 4 | `subrip` | `language=eng`, `title=English`, disposition `default` | 28 cues: `natural` of the same French lines | reference track (28 cues) |
| 5 | `ass` | `language=chi`, `title=Simplified Chinese & French` | 28 cues: text of the zh line of cue k, then `\N`, then text of the fr line of cue k | accepted after split (`bilingual_split`) |
| 6 | `hdmv_pgs_subtitle` | `language=fre`, `title=PGS`, no disposition | 3 bitmap cues (k = 0, 1, 2): `BONJOUR MARGAUX`, `ON Y VA`, `IL FAIT FROID` | `image_needs_ocr` (and `ocr_unavailable` without tesseract) |
| 7 | `dvd_subtitle` | `language=fre`, `title=VobSub`, no disposition | same 3 bitmaps, transcoded from stream 6 | `image_needs_ocr` |

Sidecars written next to the video (sidecar discovery, readers, gate):

| File | Content | Expectation |
|---|---|---|
| `<base>.fr.srt` | full French, 28 cues | accepted sidecar |
| `<base>.fr.forced.srt` | the 6 forced cues | `forced=True` from the name; rejected |
| `<base>.en.sdh.srt` | English with SDH: every 4th cue prefixed `MARGAUX:` / `YANIS:`, every 7th replaced by `[door slams]`, cue 9 `♪ invented humming ♪` | `hearing_impaired=True`; `strip_sdh`/`is_music` cases |
| `<base>.es.srt` | the English lines (tagged Spanish, content English) | rejected: `wrong_language` |
| `<base>.de.vtt` | WebVTT, `script("de")` | reader test (VTT) |
| `<base>.ja.ass` | ASS, `script("ja")` | reader test (ASS, unspaced script) |
| `<base>.fr.sup` | copy of the generated `.sup` | image sidecar |
| `<base>.fr.idx` + `<base>.fr.sub` | VobSub pair built as in §6.3 step 5 | image sidecar (VobSub) |

Variants (`synth_media_factory(variant=...)`, used by PR-10, PR-12 and the demo): `full` (everything above), `audio_only` (streams 0–1 only; Whisper path), `sidecar_only` (streams 0–1 + `<base>.<lang>.srt` for a chosen language), `image_only` (streams 0–1 + stream 6), `untagged` (stream 2 without a language tag: `language_untagged`), `language="es"` etc. (audio tag and text tracks from that language's corpus, cycling as in `script()`).

### 6.3 Recipe

1. **Text tracks.** Write SRT (`HH:MM:SS,mmm`, blank-line separated, UTF-8 without BOM), WebVTT (`WEBVTT` header, `HH:MM:SS.mmm`) and ASS files from `script()`. The ASS header is:

   ```
   [Script Info]
   ScriptType: v4.00+
   PlayResX: 320
   PlayResY: 180

   [V4+ Styles]
   Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
   Style: Default,Arial,16,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,1,0,2,10,10,10,1

   [Events]
   Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
   ```

   followed by `Dialogue: 0,H:MM:SS.cc,H:MM:SS.cc,Default,,0,0,0,,<text>` lines.

2. **Bitmap text.** `tests/synth/font8x8.py` holds the public-domain 8x8 ASCII bitmap font (`font8x8_basic`, 95 glyphs × 8 bytes). Text is rendered upper-case, each pixel scaled ×4, with a 1-pixel dilation, white (palette index 1) on transparent (index 0), giving bitmaps tesseract reads reliably. (Homebrew's ffmpeg has no `drawtext`, so ffmpeg cannot draw text here.)

3. **PGS (`.sup`).** `tests/synth/pgs.py` writes one display set per cue and one clearing set at the cue end. Every segment is `b"PG" + struct.pack(">IIBH", pts_90khz, 0, type, len(payload)) + payload`. A display set is PCS (0x16), WDS (0x17), PDS (0x14), ODS (0x15), END (0x80); the clearing set is PCS with no objects, WDS, END. Reference implementation (validated with ffmpeg 9.1 during PR-00):

   ```python
   def display_set(start_ms, end_ms, rows, vw=320, vh=180, comp=0):
       w, h = len(rows[0]), len(rows)
       x, y = (vw - w) // 2, vh - h - 10
       pts, pte = start_ms * 90, end_ms * 90
       pcs = struct.pack(">HHBHBBBB", vw, vh, 0x10, comp, 0x80, 0, 0, 1) + struct.pack(
           ">HBBHH", 0, 0, 0, x, y
       )
       wds = struct.pack(">B", 1) + struct.pack(">BHHHH", 0, x, y, w, h)
       pds = struct.pack(">BB", 0, 0) + bytes([1, 235, 128, 128, 255]) + bytes([0, 16, 128, 128, 0])
       # PGS RLE: literal byte for colours != 0 with runs < 3,
       # 00 + flags/length (+ colour) otherwise, 00 00 per line end
       data = rle(rows)
       ods = (
           struct.pack(">HBB", 0, 0, 0xC0)
           + (len(data) + 4).to_bytes(3, "big")
           + struct.pack(">HH", w, h)
           + data
       )
       out = (
           seg(0x16, pts, pcs)
           + seg(0x17, pts, wds)
           + seg(0x14, pts, pds)
           + seg(0x15, pts, ods)
           + seg(0x80, pts, b"")
       )
       clear = struct.pack(">HHBHBBBB", vw, vh, 0x10, comp + 1, 0x00, 0, 0, 0)
       return out + seg(0x16, pte, clear) + seg(0x17, pte, wds) + seg(0x80, pte, b"")
   ```

4. **Mux** (one ffmpeg call; `-copyts` keeps the `.sup` timestamps, `-fix_sub_duration` gives the transcoded VobSub packets real durations):

   ```
   ffmpeg -hide_banner -loglevel error -y
     -f lavfi -i testsrc2=size=320x180:rate=10:duration=60
     -f lavfi -i sine=frequency=440:sample_rate=16000:duration=60
     -i fr.srt -i fr_forced.srt -i en.srt -i zhfr.ass
     -fix_sub_duration -i fr.sup
     -map 0:v -map 1:a -map 2 -map 3 -map 4 -map 5 -map 6 -map 6
     -copyts -c:v mpeg4 -q:v 10 -c:a aac -b:a 32k
     -c:s copy -c:s:5 dvdsub
     -metadata:s:a:0 language=fre
     -metadata:s:s:0 language=fre -metadata:s:s:0 title=Français
     -metadata:s:s:1 language=fre -metadata:s:s:1 title=Forced -disposition:s:1 forced
     -metadata:s:s:2 language=eng -metadata:s:s:2 title=English -disposition:s:2 default
     -metadata:s:s:3 language=chi "-metadata:s:s:3" "title=Simplified Chinese & French"
     -metadata:s:s:4 language=fre -metadata:s:s:4 title=PGS -disposition:s:4 0
     -metadata:s:s:5 language=fre -metadata:s:s:5 title=VobSub -disposition:s:5 0
     "Parlarr Test Pattern (2024).mkv"
   ```

   Silent audio replaces the second input with `-f lavfi -i anullsrc=channel_layout=mono:sample_rate=16000:duration=60`. Only native encoders are used (`mpeg4`, `aac`, `dvdsub`), so the recipe works on Debian's and Homebrew's ffmpeg. The file is about 1.8 MB and builds in well under a second.

5. **VobSub sidecar.** ffmpeg has no `.idx`/`.sub` muxer, so `tests/synth/vobsub.py` builds the pair from the `dvd_subtitle` stream of the muxed file: read the packets with `ffprobe -select_streams s:5 -show_packets -show_data -of json` and the stream extradata with `-show_streams -show_data`; write each packet as one 2048-byte MPEG-PS pack (`00 00 01 BA` pack header, `00 00 01 BD` PES with a PTS, substream id `0x20`, then the SPU bytes; pad with a `00 00 01 BE` padding packet); write `<base>.fr.idx` as `# VobSub index file, v7 (do not modify this line!)`, the extradata lines (`size:` and `palette:`; copying the palette matters, a wrong palette renders the text black), a blank line, `id: fr, index: 0`, then one `timestamp: HH:MM:SS:mmm, filepos: <9 hex digits>` line per packet.

6. **Expectations** are returned with the paths (§6.4), so tests never hard-code cue counts or stream indices.

### 6.4 API and caching

```python
@dataclass(frozen=True)
class SynthMedia:
    video: Path  # absolute path of the .mkv
    sidecars: dict[
        str, Path
    ]  # "fr.srt", "fr.forced.srt", "en.sdh.srt", "es.srt", "de.vtt", "ja.ass", "fr.sup", "fr.idx", "fr.sub"
    streams: dict[
        str, int
    ]  # "video", "audio", "fr", "fr_forced", "en", "zh_fr", "pgs", "vobsub" -> ffprobe index
    cue_counts: dict[
        str, int
    ]  # "fr": 28, "fr_forced": 6, "en": 28, "zh_fr": 28, "pgs": 3, "vobsub": 3
    ocr_texts: tuple[str, ...]  # ("BONJOUR MARGAUX", "ON Y VA", "IL FAIT FROID")
    duration_ms: int  # 60_000


def build_media(
    out_dir: Path, *, variant: str = "full", language: str = "fr", audio: str = "tone"
) -> SynthMedia: ...
```

`synth_media` (session scope) builds the `full` French variant once into `tmp_path_factory.mktemp("synth")`; tests that write next to the video (outputs, sidecars, renames) take `synth_media_factory`, which copies the cached files into the test's own `tmp_path` (never mutate the session copy). OCR assertions compare with `difflib.SequenceMatcher(None, expected, got.upper()).ratio() >= 0.8`.

### 6.5 Other generated and hand-written inputs

- PR-07 tests audio extraction and chunking with its own one-line `lavfi` clips (it runs in parallel with PR-06): `sine` 60 s for chunk planning, a two-audio-stream file (`-map` two `sine` inputs, tags `fre`/`eng`) for stream selection.
- `tests/fixtures/subtitles/` (committed; invented text only, each file < 2 KB): `cp1252.srt` (Windows-1252 accents, reader fallback), `bom.srt` (UTF-8 BOM), `overlap.srt` (overlapping and unsorted cues), `override_tags.ass` (`{\i1}`, `{\pos(…)}`, `\N`, `\h`), `empty_cues.srt`, `microdvd.sub` (text `.sub` without `.idx`), `junk.srt` (credit lines `Sous-titrage : Société Imaginaire`, `Merci d'avoir regardé !` and a subtitling community's credit line).
- `tests/fixtures/transcripts/` (committed, invented): `hallucinations.json` (verbose_json with a no-letter segment `...`, the credit lines above, five back-to-back repeats of `On y va.`, a `compression_ratio` 2.8 window of real invented heated dialogue that must be kept, a `no_speech_prob` 0.9 / `avg_logprob` −1.5 segment), `openai_top_level_words.json`, `nested_words.json`.
- A truncated file (`head -c 4096` of the synthetic `.mkv`) and a zero-byte `.mkv` for `unreadable`/`ffmpeg_failed` paths, generated at test time.

---

## 7. Invented dialogue corpus

### 7.1 Format and rules

`tests/fixtures/corpus/<lang>.json` for `fr, es, de, ja, zh, ru, ar, he, ko, th, hi` (verbatim, Appendix A). Each file: `language`, `native` (`en`), `translit_scheme` (the default scheme id of `02-contracts.md` §5, or null), `lines`. Each line:

| Field | Meaning |
|---|---|
| `id` | `<lang>-NNN`, stable |
| `text` | the source cue exactly as a subtitle would carry it (may contain a typo when `notes` is non-empty) |
| `tokens` | the corrected line split as `DEFAULT_SYSTEM` asks: words with attached punctuation, elisions kept as one token; a free-standing French `?`/`!` is its own token with no gloss; unspaced scripts (`ja`, `zh`, `th`) are segmented into words |
| `translit` | one entry per token in `translit_scheme`, or null (the mock LLM's answer; library goldens are separate, §9) |
| `vocalized` | one entry per token with vowel points (ar, he), else null |
| `lit` | `[gloss, token]` pairs in source token order; one-to-many (several glosses, one token) and many-to-one (one gloss for `ne … pas`, separable verbs) both occur; tokens without meaning have no gloss |
| `natural` | idiomatic English |
| `notes` | `"original → fixed (reason)"` entries (only `fr-006`) |
| `tags` | `elision`, `one_to_many`, `many_to_one`, `no_gloss`, `punct_token`, `question`, `slang`, `source_fix`, `unspaced`, `rtl`, `liaison`, `palatalization`, `nasalization`, `schwa` |

Invariants, checked by `tests/test_corpus.py` (verbatim, added together with the corpus): unique ids; tokens non-empty; `" ".join(tokens)` (`"".join` for unspaced scripts) equals `text` unless `notes` is non-empty; every `lit` index is in range and the list is in token order; `translit`/`vocalized` are null or have `len(tokens)` items; `translit` is non-null exactly when the file has a `translit_scheme`.

```python
"""Invariants of the invented dialogue corpus (docs/design/04-testing.md section 7.1).

Copied verbatim from the doc.
"""

import unicodedata

import pytest

from tests.corpus import LANGUAGES, UNSPACED, corpus


@pytest.mark.parametrize("language", LANGUAGES)
def test_corpus_lines_are_consistent(language: str) -> None:
    data = corpus(language)
    assert data["language"] == language
    ids = [line["id"] for line in data["lines"]]
    assert len(ids) == len(set(ids))
    for line in data["lines"]:
        tokens = line["tokens"]
        assert tokens and all(tokens), line["id"]
        if not line["notes"]:
            joined = ("" if language in UNSPACED else " ").join(tokens)
            assert unicodedata.normalize("NFC", joined) == unicodedata.normalize(
                "NFC", line["text"]
            ), line["id"]
        indices = [index for _, index in line["lit"]]
        assert indices == sorted(indices), line["id"]
        assert all(gloss and 0 <= index < len(tokens) for gloss, index in line["lit"]), line["id"]
        for key in ("translit", "vocalized"):
            assert line[key] is None or len(line[key]) == len(tokens), (line["id"], key)
        assert (line["translit"] is None) == (data["translit_scheme"] is None), line["id"]
        assert line["natural"], line["id"]
```

The lines, names (Margaux, Yanis, Inès, Lucía, Jimin, Dani, Sara) and titles are invented for Parlarr. New lines may be added only by a PR that also updates Appendix A; existing lines never change meaning (goldens depend on them).

### 7.2 Loader (verbatim `tests/corpus.py`)

```python
"""Invented dialogue corpus (docs/design/04-testing.md section 7 and Appendix A).

Copied verbatim from the doc.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any

CORPUS_DIR = Path(__file__).parent / "fixtures" / "corpus"
LANGUAGES = ("fr", "es", "de", "ja", "zh", "ru", "ar", "he", "ko", "th", "hi")
UNSPACED = frozenset({"ja", "zh", "th"})


@cache
def corpus(language: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((CORPUS_DIR / f"{language}.json").read_text(encoding="utf-8"))
    return data


def lines(language: str) -> list[dict[str, Any]]:
    return list(corpus(language)["lines"])


def by_text(language: str) -> dict[str, dict[str, Any]]:
    return {line["text"]: line for line in corpus(language)["lines"]}


def tagged(language: str, tag: str) -> list[dict[str, Any]]:
    return [line for line in corpus(language)["lines"] if tag in line["tags"]]
```

### 7.3 Where the corpus is used

- Renderer goldens (PR-05, PR-20): cues built from `fr` (inline A/C/D, with and without B), `ar`/`he` (RTL column layout), `ja`/`zh`/`ru`/`ko`/`hi` (line B).
- Translation: the mock LLM answers from the corpus (§8.5), so pipeline outputs are deterministic and their goldens readable.
- Transliteration (PR-22, PR-23): each adapter's library output for every corpus line of its languages is a JSON golden (`tests/fixtures/golden/transliterate/<lang>.json`); `choose_line_b` tests compare it with the corpus `translit` (the LLM side) to exercise authority and `translit_mismatch`.
- Language detection and bilingual split (PR-06): `language_share` per corpus language; `split_bilingual` on the zh+fr track.
- Segmentation (PR-05): `timeline.words()` turns corpus lines into Whisper words.
- Demo and e2e (PR-26): every demo title's tracks and transcripts come from the corpus.

---

## 8. Mock servers

All mocks are Starlette apps (Starlette ships with FastAPI, no new dependency) wrapped in `MockServer`. Unit tests use them in-process (`httpx2.ASGITransport(app=mock)`); integration tests, the demo and e2e serve them on `127.0.0.1:0`. Each mock module exposes `create_app(**options) -> MockServer` and keeps per-instance knobs as attributes. Request validation in a mock is strict (wrong method, missing auth, missing required field → the service's own error status and body), so a client bug fails a test instead of passing silently.

### 8.1 Common machinery (verbatim `tests/mocks/base.py` and `tests/mocks/server.py`)

Failure injection (`mock.fail(match, kind=..., ...)` or `POST /__mock/faults` with the same fields as JSON):

| `kind` | Effect | Typical use |
|---|---|---|
| `status` | answers `status` with `body` (default: the service's native error body) and `headers` | 401, 403, 404, 413, 429 (+ `retry-after`), 500, 502, 503, 529 |
| `malformed` | 200 with `{"truncated": [` as `application/json` | JSON parse errors |
| `empty` | 200 with an empty body | empty-response handling |
| `timeout` | sleeps `delay_s` (default 5) before answering normally; tests set the client timeout to ~0.5 s | timeouts, retry of timeouts |
| `hold` | blocks until `mock.release()` / `POST /__mock/release` (max 60 s) | freezing a job mid-stage (§11), cancel/pause checkpoints |

`times` (default 1) limits how many matching requests are affected; `None` affects all until `reset()`. `match` is `"METHOD /path-glob"`; `*` matches any method. Service-specific failures (an LLM answer with a bad `lit` index, a truncated batch, an unsupported structured-output mode) are knobs on the individual mocks.

Call recording: `mock.calls` (all), `mock.calls_to("POST", "/v1/messages")`; each `RecordedCall` has `method`, `path`, `query`, lower-cased `headers`, raw `body` and `json()`. Tests assert on what the client sent (auth header present, no secret in the URL, model ids, multipart fields, idempotent request counts). Control routes for the e2e suite (unauthenticated, loopback only): `GET /__mock/calls`, `POST /__mock/faults`, `POST /__mock/latency` (`{"seconds": 0.3}`), `POST /__mock/release`, `POST /__mock/reset`. The two LLM mocks add `GET /__mock/gate` and `POST /__mock/gate` (`{"answer": n}` or `{"answer": null}`; both answer `{"answer", "held"}`), the translation gate of §8.5.

`tests/mocks/base.py`:

```python
"""Shared machinery for the ASGI mock servers (docs/design/04-testing.md section 8).

Copied verbatim from the design doc by the first PR that needs it, so parallel PRs add
identical files.
"""

from __future__ import annotations

import asyncio
import base64
import fnmatch
import json
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import parse_qs

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

FAULT_KINDS = ("status", "malformed", "empty", "timeout", "hold")


@dataclass
class RecordedCall:
    method: str
    path: str
    query: dict[str, list[str]]
    headers: dict[str, str]  # lower-case names
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body)

    def to_dict(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "path": self.path,
            "query": self.query,
            "headers": self.headers,
            "bodySize": len(self.body),
            "bodyBase64": base64.b64encode(self.body[:65536]).decode(),
        }


@dataclass
class Fault:
    match: str  # "METHOD /path-glob", e.g. "POST /v1/messages" or "* /api/v3/*"
    kind: str = "status"  # one of FAULT_KINDS
    status: int = 500
    body: Any = None  # JSON body for kind="status"; None = the mock's native error body
    headers: dict[str, str] = field(default_factory=dict)
    delay_s: float = 5.0  # kind="timeout": sleep before answering normally
    times: int | None = 1  # None = every matching request until reset()

    def matches(self, method: str, path: str) -> bool:
        want_method, _, want_path = self.match.partition(" ")
        return want_method in ("*", method) and fnmatch.fnmatchcase(path, want_path)


class MockServer:
    """ASGI wrapper around a mock app.

    Records every call, applies injected faults and serves the /__mock/* control routes.
    """

    def __init__(self, app: ASGIApp, *, error_body: Callable[[int, str], Any]) -> None:
        self.app = app
        self.error_body = error_body
        self.latency_s = 0.0
        self._calls: list[RecordedCall] = []
        self._faults: list[Fault] = []
        self._lock = threading.Lock()
        self._released = threading.Event()

    # Python API (in-process tests)
    @property
    def calls(self) -> list[RecordedCall]:
        with self._lock:
            return list(self._calls)

    def calls_to(self, method: str, path_glob: str) -> list[RecordedCall]:
        return [
            c for c in self.calls if c.method == method and fnmatch.fnmatchcase(c.path, path_glob)
        ]

    def fail(self, match: str, **kwargs: Any) -> Fault:
        fault = Fault(match, **kwargs)
        if fault.kind not in FAULT_KINDS:
            raise ValueError(f"unknown fault kind {fault.kind!r}")
        with self._lock:
            self._faults.append(fault)
        return fault

    def release(self) -> None:
        self._released.set()

    def reset(self) -> None:
        with self._lock:
            self._calls.clear()
            self._faults.clear()
        self.latency_s = 0.0
        self._released.clear()

    def _take_fault(self, method: str, path: str) -> Fault | None:
        with self._lock:
            for fault in self._faults:
                if fault.matches(method, path):
                    if fault.times is not None:
                        fault.times -= 1
                        if fault.times <= 0:
                            self._faults.remove(fault)
                    return fault
        return None

    # ASGI
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope, receive)
        body = await request.body()
        method, path = scope["method"], scope["path"]
        if path.startswith("/__mock/"):
            await self._control(method, path, body)(scope, receive, send)
            return
        call = RecordedCall(
            method=method,
            path=path,
            query=parse_qs(scope.get("query_string", b"").decode()),
            headers={k.decode().lower(): v.decode() for k, v in scope["headers"]},
            body=body,
        )
        with self._lock:
            self._calls.append(call)
        if self.latency_s:
            await asyncio.sleep(self.latency_s)
        fault = self._take_fault(method, path)
        if fault is not None:
            if fault.kind == "status":
                payload = (
                    fault.body
                    if fault.body is not None
                    else self.error_body(fault.status, "injected fault")
                )
                await JSONResponse(payload, fault.status, headers=fault.headers)(
                    scope, receive, send
                )
                return
            if fault.kind == "malformed":
                await Response(b'{"truncated": [', 200, media_type="application/json")(
                    scope, receive, send
                )
                return
            if fault.kind == "empty":
                await Response(b"", 200, media_type="application/json")(scope, receive, send)
                return
            if fault.kind == "timeout":
                await asyncio.sleep(fault.delay_s)
            elif fault.kind == "hold":
                await asyncio.to_thread(self._released.wait, 60)

        sent = False

        async def replay() -> Message:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)

    def _control(self, method: str, path: str, body: bytes) -> Response:
        if method == "GET" and path == "/__mock/calls":
            return JSONResponse([c.to_dict() for c in self.calls])
        if method == "POST" and path == "/__mock/faults":
            data = json.loads(body)
            return JSONResponse(asdict(self.fail(data.pop("match"), **data)))
        if method == "POST" and path == "/__mock/latency":
            self.latency_s = float(json.loads(body)["seconds"])
            return JSONResponse({"latencyS": self.latency_s})
        if method == "POST" and path == "/__mock/release":
            self.release()
            return JSONResponse({})
        if method == "POST" and path == "/__mock/reset":
            self.reset()
            return JSONResponse({})
        return JSONResponse({"error": "unknown control route"}, 404)
```

`tests/mocks/server.py`:

```python
"""Serve ASGI apps on 127.0.0.1 with a free port in a background thread.

See docs/design/04-testing.md section 8.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

import uvicorn
from starlette.types import ASGIApp


@contextmanager
def serve(app: ASGIApp, *, port: int = 0) -> Iterator[str]:
    """Yield the base URL ("http://127.0.0.1:<port>"); port 0 lets the OS pick a free port."""
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off")
    )
    thread = threading.Thread(target=server.run, name="mock-server", daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError("mock server did not start")
        time.sleep(0.01)
    bound = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{bound}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
```

`tests/mocks/__main__.py` (PR-26) starts any set of mocks for manual use: `uv run python -m tests.mocks --all --state-file /tmp/x/mocks.json` writes `{"<name>": {"url": ..., "apiKey": ...}}` and serves until interrupted.

### 8.2 Whisper: OpenAI-compatible transcription (`tests/mocks/whisper.py`, PR-07)

`create_app(*, api_key=None, flavor="whispercpp", language="fr", path="/v1/audio/transcriptions")`.

| Endpoint | Behaviour |
|---|---|
| `POST {path}` (also `/inference`, whisper.cpp's native path) | multipart; requires `model`, `response_format=verbose_json` (else 400), exactly one of `file` (upload) or `file_path` (shared-path mode); records `language`, `prompt`, `temperature`, `timestamp_granularities[]`. Auth `Authorization: Bearer <api_key>` when `api_key` is set, else 401 `{"error": {"message": "Invalid API key", "type": "invalid_request_error", "code": "invalid_api_key"}}` |
| `GET /health` | `{"status": "ok"}` (whisper.cpp) |
| `GET /v1/models` | `{"object": "list", "data": [{"id": "whisper-1", "object": "model"}]}` |

Response: verbose_json built from `timeline.script(language)` and `timeline.words()`, cut to the uploaded audio's duration (read from the FLAC `STREAMINFO` block or the last Ogg granule position at 48 kHz; shared-path mode uses `DURATION_MS`), times relative to the upload, in seconds. Segment fields: `id`, `seek`, `start`, `end`, `text` (leading space), `tokens: []`, `temperature: 0.0`, `avg_logprob: -0.25`, `compression_ratio: 1.3`, `no_speech_prob: 0.02`. Flavors (PR-07 confirms them against real servers with its verification script and corrects mock and table together):

| `flavor` | `language` field | Words |
|---|---|---|
| `whispercpp` | English name (`"french"`) | nested in segments, leading space, `probability` |
| `speaches` | ISO code (`"fr"`) | nested in segments |
| `openai` | English name | top-level `words` without leading space; segments have no `words` |

This table is a best-effort reading of each server's documentation. PR-07 confirms it against real servers (`scripts/verify_whisper_server.py` for whisper.cpp; speaches and OpenAI from their published examples) and corrects the mock and this table in the same PR.

Knobs: `overrides: dict[int, str]` (replace cue k's text: hybrid disagreement, misheard names), `drop: set[int]` (skip cues: "Whisper skipped the singing"), `extra_segments: list[dict]` (raw segments appended, e.g. from `hallucinations.json`), `responder: Callable[[RecordedCall], dict] | None` (full override, used by chunk-stitching tests that need different answers per chunk). Fault `status=413` exercises the size-limit path.

### 8.3 OpenAI-compatible chat (`tests/mocks/llm_openai.py`, PR-08)

`create_app(*, api_key="sk-test-openai", supported_modes=("json_schema", "tools", "prompt"))`; the client's `base_url` is `{url}/v1`.

| Endpoint | Behaviour |
|---|---|
| `POST /v1/chat/completions` | Mode: `response_format.type == "json_schema"` → `json_schema`; `tools` present → `tools`; otherwise `prompt`. An unsupported mode answers 400 `{"error": {"message": "<mode> is not supported", "type": "invalid_request_error", "param": "response_format", "code": null}}` (mode fallback test). Answer from the responder (§8.5): `json_schema` → `message.content` is the JSON string, `finish_reason: "stop"`; `tools` → `message.tool_calls[0].function.arguments` is the JSON string, `finish_reason: "tool_calls"`; `prompt` → content `"Here you go:\n```json\n{...}\n```"`. Usage `prompt_tokens = len(request body) // 4`, `completion_tokens = len(answer) // 4`, `prompt_tokens_details.cached_tokens = 0`. Truncation knob → `finish_reason: "length"` with only a prefix of the cues |
| `GET /v1/models` | `{"object": "list", "data": [{"id": "test-chat-model", "object": "model"}]}` |

Auth: `Authorization: Bearer <api_key>`, else 401 with the OpenAI error body. Native 429 body: `{"error": {"message": "Rate limit reached", "type": "rate_limit_error"}}` with `retry-after`.

### 8.4 Anthropic Messages (`tests/mocks/llm_anthropic.py`, PR-08)

`create_app(*, api_key="sk-ant-test")`; the SDK's `base_url` is the served URL.

| Endpoint | Behaviour |
|---|---|
| `POST /v1/messages` | Requires `x-api-key` (401 `{"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}`) and `anthropic-version` (400 `invalid_request_error`). Tool mode (one tool, `tool_choice` naming it): `content: [{"type": "tool_use", "id": "toolu_mock_<n>", "name": <schema_name>, "input": {...}}]`, `stop_reason: "tool_use"`. If PR-08 chooses the SDK's native structured-output option, the mock answers `content: [{"type": "text", "text": "<json>"}]`, `stop_reason: "end_turn"`, and PR-08 records the request shape here. Usage: `input_tokens`, `output_tokens`, `cache_creation_input_tokens` (system prompt size on the first call with `cache_control`), `cache_read_input_tokens` (same size on later calls with an identical system prompt). Truncation knob → `stop_reason: "max_tokens"` with a cue prefix |
| `POST /v1/messages/count_tokens` | `{"input_tokens": len(request body) // 4}` |
| `GET /v1/models` | `{"data": [{"type": "model", "id": "claude-test-model", "display_name": "Claude Test Model", "created_at": "2026-01-01T00:00:00Z"}, {"type": "model", "id": "claude-test-review", "display_name": "Claude Test Review", "created_at": "2026-01-01T00:00:00Z"}], "has_more": false, "first_id": "claude-test-model", "last_id": "claude-test-review"}`: both invented models the tests configure, so the daily model check finds neither missing |

Native error bodies: 429 `rate_limit_error` (+ `retry-after`), 500 `api_error`, 529 `overloaded_error`. Tests use invented model ids (`claude-test-model`, `claude-test-review`) and price-table entries for them; `test_lesson_10_*` uses a Sonnet-class price entry with a pattern id.

### 8.5 Shared LLM responder (`tests/mocks/llm_responder.py`, PR-08)

Both LLM mocks delegate to `answer(schema_name: str, system: str, user: str) -> dict`:

- Finds the request's cues by scanning the user message for lines that parse as JSON objects with `i` and `text` (the `$cues_json` format of `02-contracts.md` §4.5; the repair template lists cues the same way).
- `parlarr_translation_batch`: for each cue, the corpus line whose `text` matches (any language) gives `tokens`, `translit` (only when the system/user prompt asks for it: the phrase "Fill `translit`"), `vocalized` (when asked), `lit` (converted to the object form `{gloss, token}`), `natural`, `notes`. Unknown text gets a deterministic fallback: whitespace tokens (characters for unspaced scripts), one gloss per token (`token.lower()`), `natural = "[" + text + "]"`.
- `parlarr_fusion_batch` (PR-18): returns the subtitle text as the fused text unless a whisper override differs, in which case it returns the whisper text for cues listed in `prefer_whisper`.
- Knobs (per mock instance, keyed by cue `i`, counting attempts per cue): `bad_lit` (first answer has a `lit.token` out of range → repair), `missing` (first answer omits the cue → resume from the first missing cue), `always_invalid` (every answer invalid → review model → `translation_failed`), `swap_natural` (answer carries another cue's text → verify `low_similarity` → `contamination_suspect`), `truncate_after: int | None`.
- Translation gate (issue #157), off by default: `set_gate(n)` (or `POST /__mock/gate` with `{"answer": n}`) answers the next `n` translation-batch requests and holds every later one until the gate is raised again or opened with `set_gate(None)` (`{"answer": null}`, `/__mock/reset`). `held` is the number of requests waiting (`GET /__mock/gate` answers `{"answer", "held"}`). A held request whose client disconnects is not answered and does not use up the gate. Fusion requests are never gated. `persist_gate(path)` keeps the gate in a file and starts with the one saved there: the demo (§12.1) wires each LLM mock to `<demo dir>/<mock name>-gate.json`, so a job that resumes after a kill or `POST /system/restart` meets the gate the test set before it.
- Records the `model` of each request, so per-task model selection (translate / review / fusion) is asserted from `mock.calls`.

### 8.6 Sonarr v3 and Radarr v3 (`tests/mocks/arr.py`, PR-12)

`create_app(kind: Literal["sonarr", "radarr"], library: ArrLibrary, *, api_key="0123456789abcdef0123456789abcdef")`. `tests/mocks/arr_library.py` (PR-12) builds the invented library on top of synthetic media in a given media root:

| Kind | Title | Original language | Files (synthetic variant) | Purpose |
|---|---|---|---|---|
| series | Les Escargots de Minuit (2023) | French | S01E01 `full`, S01E02 `audio_only` | text source, Whisper source |
| series | Tokyo Bento Club (2022) | Japanese | S01E01 `image_only` (Japanese PGS) | OCR off → Whisper |
| movie | Le Dernier Croissant (2022) | French | `full` | primary e2e title |
| movie | El Faro de Papel (2021) | Spanish | `audio_only` (Spanish) | Whisper, Bazarr search |
| movie | Der Kleine Uhrmacher (2019) | German | `sidecar_only` (`.de.srt`) | sidecar source |
| movie | Belaya Lodka (2018) | Russian | `sidecar_only` (`.ru.srt`) | Cyrillic line B |
| movie | The Quiet Lighthouse (2020) | English | `audio_only` (English) | native: never flagged |

| Endpoint (header `X-Api-Key` or query `apikey`; 401 otherwise) | Answer |
|---|---|
| `GET /api/v3/system/status` | `{"appName": "Sonarr"/"Radarr", "instanceName": ..., "version": "4.0.0.0"/"5.0.0.0", ...}` |
| `GET /api/v3/rootfolder`, `/tag`, `/qualityprofile` | from the library (root folders `<media root>/tv`, `<media root>/movies`; tags `learn`, `kids`; profiles `HD-1080p`, `Any`) |
| Sonarr `GET /api/v3/series`, `/series/{id}`, `/episode?seriesId=`, `/episodefile?seriesId=` | resources with exactly the fields of `02-contracts.md` §11.2; `mediaInfo.audioLanguages` alternates between `"fre/eng"` and `"French / English"` forms |
| Radarr `GET /api/v3/movie`, `/movie/{id}` | movies with nested `movieFile` |
| `POST /api/v3/command` | 201 `{"id": n, "name": ..., "status": "queued"}`; recorded (rescan assertions) |
| `GET /MediaCover/{id}/{poster,fanart}.jpg` | generated PNG (§12.1), `content-type: image/png` |

Knobs: `library.add_episode_file(...)`, `library.move(...)`, `library.remove(...)` for incremental sync; `remote_root` to serve paths under `/data/...` so path-mapping tests have to map them.

Webhook payloads: `tests/fixtures/webhooks/sonarr/{Test,Download,Download_upgrade,Rename,EpisodeFileDelete,SeriesDelete,Grab,Health}.json` and `tests/fixtures/webhooks/radarr/{Test,Download,Download_upgrade,Rename,MovieFileDelete,MovieDelete,Grab,Health}.json` (PR-12), invented, using only the fields of `02-contracts.md` §15.1, with `$media_root` placeholders filled by `string.Template` in the `webhook_payload` fixture. `tests/fixtures/webhooks/bazarr/postprocess.json` (PR-13) holds the `BazarrPostProcess` fields; tests post it both as form data and as JSON.

### 8.7 Bazarr (`tests/mocks/bazarr.py`, PR-13)

`create_app(*, api_key="bazarr-test-key", library: ArrLibrary)`; header `X-API-KEY`, 401 otherwise.

| Endpoint | Answer |
|---|---|
| `GET /api/system/status` | `{"data": {"bazarr_version": "1.5.0"}}` |
| `GET /api/episodes?episodeid[]=N` | `{"data": [{"sonarrEpisodeId": N, "sonarrSeriesId": S, "subtitles": [{"name": "French", "code2": "fr", "code3": "fre", "path": "...", "forced": false, "hi": false}], "missing_subtitles": [...]}]}` |
| `GET /api/movies?radarrid[]=N` | same shape with `radarrId` |
| `PATCH /api/episodes/subtitles`, `PATCH /api/movies/subtitles` | 204; if `search_results` has an entry for (kind, id, language), writes `<base>.<lang>.srt` (from `timeline.script(lang)`) next to the video and lists it in later GETs |

PR-13 checks these shapes against the current Bazarr OpenAPI document (`02-contracts.md` §11.3) and corrects client, mock and this table in one PR.

### 8.8 Media servers (`tests/mocks/mediaservers.py`, PR-13)

`create_app(flavor: Literal["jellyfin", "emby", "plex"], *, token="mediaserver-test-token", sections=None)`.

| Flavor | Auth | Endpoints |
|---|---|---|
| jellyfin | `Authorization: MediaBrowser Token="<token>"` | `GET /System/Info` → `{"ServerName": "Mock Jellyfin", "Version": "10.10.0", "Id": "mock"}`; `POST /Library/Media/Updated` → 204 (body recorded: `{"Updates": [{"Path", "UpdateType"}]}`) |
| emby | `X-Emby-Token: <token>` | same endpoints |
| plex | `X-Plex-Token` header or query | `GET /identity` → `{"MediaContainer": {"machineIdentifier": "mock", "version": "1.41.0"}}`; `GET /library/sections` (`Accept: application/json`) → `{"MediaContainer": {"Directory": [{"key": "1", "type": "movie", "title": "Movies", "Location": [{"id": 1, "path": "/data/movies"}]}, {"key": "2", "type": "show", "title": "TV", "Location": [{"id": 2, "path": "/data/tv"}]}]}}`; `GET /library/sections/{key}/refresh?path=` → 200 |

Tests assert the server-side path after `path_mappings` and that the refresh happens once per `output.written`.

### 8.9 Notification sinks (`tests/mocks/notify.py` and `tests/mocks/smtp.py`, PR-13)

One app records every notification kind:

| Kind | Endpoint | Answer / failure body |
|---|---|---|
| webhook | `POST`/`PUT /hook/{name}` | 200 `{}` |
| apprise (Apprise API server, `02-contracts.md` §11.1) | `POST /notify/` with JSON `{"urls", "title", "body", "type"}` | 200 `{}`; missing `urls` 400 |
| discord | `POST /api/webhooks/{id}/{token}` (requires `content` or `embeds`) | 204; 429 body `{"message": "You are being rate limited.", "retry_after": 0.1, "global": false}` |
| telegram | `POST /bot{token}/sendMessage` | `{"ok": true, "result": {"message_id": 1}}`; bad token 401 `{"ok": false, "error_code": 401, "description": "Unauthorized"}` |
| ntfy | `POST /{topic}` (headers `Title`, `Priority`, `Tags`, `Authorization: Bearer`) or `POST /` with JSON `{"topic", ...}` | `{"id": "mock1", "event": "message", "topic": ..., "message": ...}` |
| gotify | `POST /message` (`X-Gotify-Key` header or `?token=`) | `{"id": 1, "appid": 1, "message": ..., "title": ..., "priority": 5}`; 401 `{"error": "Unauthorized", "errorCode": 401, "errorDescription": "you need to provide a valid access token or user credentials to access this api"}` |

Telegram's API base must be pointable at the mock: `TelegramConfig` gets the optional field `api_base_url: str = "https://api.telegram.org"` (D-T9). The email notifier is tested against `tests/mocks/smtp.py`: a stdlib asyncio SMTP sink on `127.0.0.1:0` (`serve_smtp(require_auth=("user", "pass"), fail={"RCPT": 550})` context manager yielding host, port and the list of received `email.message.EmailMessage`s) speaking EHLO/HELO, AUTH PLAIN/LOGIN, MAIL, RCPT, DATA, RSET, NOOP, QUIT, without TLS; the `starttls` and `ssl` branches are unit-tested with a monkeypatched `smtplib.SMTP`/`SMTP_SSL`. Every notification test asserts that no configured secret appears in any recorded body, URL or non-auth header, and that media paths appear only as file names.

---

## 9. Golden files

- **Location**: `tests/fixtures/golden/<area>/<case>.<ext>`, where `<area>` is a short folder named in the build plan (`inline`, `column`, `srt`, `segment`, `prompts`, `transliterate`, `settings`); the test passes the relative name: `golden.check(text, "inline/fr_acd.ass")`. They live under `tests/fixtures/` because `scripts/check_no_media.py` allows subtitle files only there and in `docs/examples/`.
- **Fixture**: `golden.check(actual, "<area>/<case>.<ext>")` compares bytes; a mismatch fails with the first 80 lines of a unified diff; a missing file fails with the update hint.
- **Update command**: `make golden` (= `uv run pytest --update-golden -m "not postgres and not e2e"`, then `git status --short tests/fixtures/golden`), or `uv run pytest --update-golden tests/renderer` for one area. `--update-golden` is refused when `CI` is set. Never hand-edit a golden file.
- **Content rules**: only invented corpus text and synthetic data; deterministic bytes. Code that would embed a version, time, absolute path or random id takes it as a parameter and the test passes a fixed value (`version="0.0.0-test"`); the fixture does no regex normalisation. ASS goldens keep the `utf-8-sig` BOM the writer produces. Each golden is under 50 KB.
- **What has goldens**: inline renderer (A/C/D, A/C, with line B, the default palette, ASS override-character escaping) and SRT fallback (PR-05); segmentation output for the invented transcripts (PR-05); rendered default prompt templates with sample values (PR-08, so prompt changes are reviewable); column layout LTR and RTL with a fixed test font (PR-20); transliteration library output per corpus language (PR-22, PR-23); the settings Markdown reference (`parlarr settings schema --format markdown`, PR-03; docs drift check in PR-28).
- **Review**: a PR that changes a golden says why under "Decisions" in its body; reviewers read the golden diff, not only the code.

---

## 10. Reference material

The prototype folder next to the checkout (`<prototype folder>`) is reference material only. It holds the prototype scripts (`make_ass.py`, `prep_whisper.py`, `merge.py`) and their example outputs: cue JSON (`cues.json`: `start`/`end` SRT times, `fr`, `lit` pairs, `en`) with the inline `.ass` files made from it (`*.fr.learn.ass` with A/C/D, `*.fr.learn-ac.ass` with A/C) for two sources, an SRT transcript with typos (spec lesson 4) and a Whisper transcript (`audio.json` with the translation `batches/` and `src.json`); a French SRT track flagged forced with 254 cues next to an English track with 563 (lesson 1); a bilingual ASS track whose cues hold a Simplified Chinese line and a French line (`zh\Nfr`, lesson 3); and a column-layout mock-up image. Nothing from it goes into the repo, fixtures, golden files, docs, screenshots or logs pasted into PRs (brief D18). The committed tests cover the same behaviour with synthetic media (§6), the invented corpus (§7) and the ported `_selfcheck()` cases of `prep_whisper.py`.

---

## 11. Resumability tests

Owner PR-10 unless noted. All use the synthetic media, the whisper mock and the Anthropic mock, `translation.batch_size = 4` (28 cues → 7 batches) and compare the final `.ass` bytes with `reference_output` (an uninterrupted run of the same job in the same session). Byte equality requires that generated files carry no wall-clock data (D-T7).

| Id | Scenario | How | Asserts |
|---|---|---|---|
| R1 | Crash recovery bookkeeping (PR-09) | Rows in `running` → `jobs.queue.recover()` | jobs `running` → `queued` with attempt and priority unchanged; stages and batches `running` → `pending`; return value = jobs requeued |
| R2 | In-process crash at a stage | `crash_snapshot`: the mock (or a monkeypatched stage function) holds at the chosen point (`hold` fault on the 3rd translate batch; inside `transcribe` chunk 2; inside `verify`; before `os.replace` in `write`); the test copies the SQLite DB with `sqlite3.Connection.backup` and the work dir with `shutil.copytree`; then stops the app without graceful shutdown, restores the copies into the same config dir and starts a fresh app (lifespan → `recover()`) | job completes; mock call log shows completed batches and chunks not requested again (each cue index sent once across both runs, except the held batch); completed stages keep their `finished_at`; output bytes == reference; no `.parlarr-tmp` file left; work dir removed; `generated_files` has one row per target with the right sha256 |
| R3 | Process kill (`integration`, `slow`) | `parlarr serve` subprocess on a free port with a temp `PARLARR_CONFIG_DIR`, mocks in the test process with 200 ms latency; `POST /api/v1/generate`; poll `GET /api/v1/jobs/{id}` until `batches["translate"].completed >= 2`; `SIGKILL`; start again; poll until `completed` (60 s) | as R2, plus `attempt` unchanged and the whisper mock received each chunk once |
| R4 | Graceful stop (`integration`, `slow`) | as R3 but `SIGTERM` | process exits within 8 s; the job row is `queued` with stage/batch state intact (read with stdlib `sqlite3`); after restart it completes without repeating completed batches |
| R5 | Damaged artefacts | after a R2 snapshot: delete `translate/batch_002.json`; corrupt `transcript.json`; delete the whole work dir | only batch 2 is re-requested; transcribe and every later stage re-run; everything re-runs |
| R6 | Retry semantics (PR-09, PR-10) | failed job → `POST /api/v1/jobs/{id}/retry` with and without `fromScratch` | resume vs full re-run (mock call counts); `fromScratch` deletes work dir, stage and batch rows and snapshot |
| R7 | Budget pause and resume (PR-09, PR-10) | per-job cap below the estimate of the remaining batches | job `paused` (`budget_job`) before the next batch; `budget.cap_reached` published; `resume` with `overrideBudget=true` continues at the next batch |
| R8 | Isolation (lesson 7) | two jobs on two copies of the media run concurrently | each writes only inside its own work dir (directory listing before/after), outputs equal their references |
| R9 | Restart endpoint (PR-15, `integration`, `slow`) | R3 setup, then `POST /api/v1/system/restart` instead of a kill | process re-executes (`os.execv`), same PID, job resumes and completes |
| R10 | Full stack (PR-26) | Playwright `06-resume.spec.ts` (§12.2) | the UI shows the job continuing after a kill and after a restart |

---

## 12. End-to-end

### 12.1 Demo seed: `parlarr demo` (PR-26)

`parlarr demo [--port 0] [--seed-only]` (`02-contracts.md` §16). It runs from a source checkout (`uv run parlarr demo`): the subcommand adds the repository root (`Path(parlarr.__file__).parents[2]`) to `sys.path` and imports `tests.demo`; when `tests/demo/` is not there (installed wheel, Docker image) it exits with code 2 and "parlarr demo needs a source checkout" (D-T8).

1. Config dir: `PARLARR_CONFIG_DIR` if set, else a new temp dir (printed). Seed data goes to `<config>/demo/`.
2. Media: `<config>/demo/media/movies/<Title (Year)>/<Title (Year)>.mkv` and `<config>/demo/media/tv/<Series (Year)>/Season 01/<Series (Year)> - S01E0N - <invented episode title>.mkv`, built with `build_media` variants (library table in §8.6).
3. Artwork: `tests/synth/png.py` writes 500x750 posters and 1280x720 fanart as PNG with the stdlib (`zlib`, `struct`): a two-colour gradient derived from a hash of the title, a simple fish-like shape, and the title in `font8x8` capitals. No real posters, ever.
4. Mocks (Sonarr, Radarr, Bazarr, whisper, Anthropic, OpenAI-compatible, Jellyfin, notification sink) start on `127.0.0.1` free ports in the same process, with the latency `PARLARR_DEMO_LATENCY_MS` (default 300) on LLM and transcription calls, so progress bars visibly move.
5. Unless `--seed-only`, the app starts on `--port` (0 = free port) and prints one line `PARLARR_DEMO_URL=http://127.0.0.1:<port><urlBase>`. The app starts in first-run state (the setup wizard is part of the e2e flows); demo pre-writes only what a Docker deployment gets from its environment (config dir, and the media root as a library root if `media_management` has such a setting).
6. `<config>/demo/demo.json`: `{"seedVersion": 1, "appUrl", "port", "pid", "mediaRoot", "mocks": {"sonarr": {"url", "apiKey"}, "radarr": {...}, "bazarr": {...}, "whisper": {"url"}, "anthropic": {"url", "apiKey"}, "openai": {"url", "apiKey"}, "jellyfin": {"url", "apiKey"}, "notify": {"url"}}}`.
7. Idempotent: if `demo.json` with the same `seedVersion` exists, the media is reused and the app and every mock bind the **same ports** again, so a killed or `execv`-restarted demo keeps working with the connections saved in its DB (D-T16).
8. Deterministic: fixed seeds, fixed invented data; the only variable is the temp path.

`tests/e2e/test_demo.py` (marker `e2e`): `--seed-only` writes a consistent `demo.json` and probe-able media; a full start answers `/ping`, rejects the API without a key, and serves every mock URL in `demo.json`; a second start with the same config dir reuses the seed and ports.

### 12.2 Playwright suite (`e2e/`, PR-26)

- `e2e/flows.config.ts` (separate from the screen-spec config `e2e/playwright.config.ts`, `03-ui.md` §13.1): `testDir: "flows"`, Chromium only; `workers: 1`, `fullyParallel: false` (one shared demo instance); `retries: process.env.CI ? 1 : 0` with `failOnFlakyTests: !!process.env.CI` (a retry captures a trace, but a flaky pass still fails the job, §15); `use: { trace: "retain-on-failure", screenshot: "only-on-failure", video: "off", colorScheme: "dark", viewport: { width: 1440, height: 900 } }`; `timeout: 60_000`, `expect.timeout: 10_000`; reporters `list` and `html` (`open: "never"`).
- `e2e/support/demo.ts`: `startDemo()` creates a temp config dir, spawns `uv run parlarr demo --port 0` from the repo root with `PARLARR_CONFIG_DIR` and `PARLARR_DEMO_LATENCY_MS=300`, waits for the `PARLARR_DEMO_URL=` line (120 s, includes media generation) and returns `demo.json`; `killDemo()` sends `SIGKILL` to the PID in `demo.json`; `restartDemo()` runs `parlarr demo --port <same port>` on the same config dir.
- `globalSetup` calls `startDemo()` and exports `PARLARR_E2E_BASE_URL` and `PARLARR_E2E_CONFIG_DIR` (workers inherit them; a fixture override sets `baseURL`); `globalTeardown` kills the PID in `demo.json` and removes the dir unless `PARLARR_E2E_KEEP=1`.
- Mock control from specs: `request.newContext({ baseURL: demo.mocks.anthropic.url })` → `/__mock/faults`, `/__mock/calls`, `/__mock/latency`, `/__mock/gate`, `/__mock/reset`.
- Projects: `setup` (runs `01-setup.spec.ts`, saves `storageState`), `flows` (depends on `setup`; specs 02–11), `mobile` (depends on `setup`; 390x844, `12-mobile.spec.ts`), `screenshots` (only when `PARLARR_SCREENSHOTS=1`; depends on `flows`; §12.4).

| Spec | Flow | Key assertions |
|---|---|---|
| `01-setup.spec.ts` | Fresh instance → wizard: username/password, native English, learning French + Spanish, Sonarr + Radarr (URLs/keys from `demo.json`, Test buttons), transcription remote (whisper mock, Test, LAN notice), translation Anthropic (mock, Test) → shows the API key | everything else redirects to setup before completion; key shown equals `parlarr apikey` output; login works afterwards |
| `02-auth.spec.ts` | Logout/login, wrong password, API calls without key | login error shown; `/api/v1/system/status` without key → 401; secrets fields show "set", never the value |
| `03-library.spec.ts` | Library → Sync → Movies and Series | invented titles appear with posters; non-native titles flagged with source badges; The Quiet Lighthouse not flagged; search, filters, poster/table/overview views |
| `04-generate.spec.ts` | Recommendations → top item (Le Dernier Croissant) shows explanation and cost estimate → Generate → Activity Queue | live per-stage progress (WebSocket) and ETA; History shows completed; title detail lists the output and cost; output download is an ASS file whose Dialogue lines have three `\N`-separated lines with `\c` colour tags; Radarr mock received `RescanMovie`, Jellyfin mock a refresh |
| `05-review.spec.ts` | Hybrid generation of Les Escargots de Minuit S01E01 with whisper overrides on two cues → Review editor | the two cues are flagged low confidence and show source, Whisper and final text side by side; editing one and re-rendering changes the output's sha256 in `/api/v1/outputs` |
| `06-resume.spec.ts` | Generate El Faro de Papel (Whisper + 3 translate batches of 5 cues, concurrency 1) with the Anthropic gate at 1: batch 1 answered, batch 2 held; `killDemo()` + `restartDemo()` while batch 2 is held; reload; the resumed job asks for batch 2 again and meets the kept gate; raise the gate to hold batch 3, then `POST /api/v1/system/restart` while batch 3 is held; open the gate | the job continues to `completed`; `transcribe` keeps its original finish time; translate batch count never goes backwards; output written once |
| `07-budget.spec.ts` | Per-job cap below the estimate → generate | job pauses with the budget reason; notification sink received a `budget_cap` message; resume with override completes |
| `08-webhooks.spec.ts` | Post Sonarr `Download` and Radarr `Download` payloads (from `tests/fixtures/webhooks`, paths rewritten to the demo media root) and the Bazarr post-process request built from the command shown in Settings → Connect | jobs appear in the Queue with low priority; `Test` events answered; ignored events do nothing |
| `09-settings.spec.ts` | Output & Style: layout, palette preset, live preview; Languages; Transcription/Translation Test buttons | preview image loads (libass is present in CI); changes persist after reload; unsaved-change guard |
| `10-system.spec.ts` | Status, Tasks (run now), Logs, Backup | ffmpeg and libass shown; a task run appears in History; log viewer contains no configured secret; backup can be created and downloaded |
| `11-failures.spec.ts` | Anthropic mock fault `status=500, times=null` → generate → Failed tab → clear fault → Retry | error code and message shown; retry completes |
| `12-mobile.spec.ts` | 390x844: navigation drawer, Queue, title detail | no horizontal overflow; main actions reachable |

### 12.3 Frontend tests (PR-04, extended by every UI PR)

- **Vitest** (jsdom): `frontend/src/**/*.test.tsx`; setup file `frontend/src/test/setup.ts` registers `@testing-library/jest-dom` matchers, initialises i18n with English and provides `mockApi(routes)` (stubs `fetch` with typed responses) and a fake `WebSocket` class for the WebSocket hook. Query by role and label; no DOM snapshot tests. Components with logic, hooks (`renderHook`), the API client (key header, error shape) and the WebSocket reconnect/backoff all have tests.
- **Screen specs**: `e2e/screens/<area>.spec.ts` with the `page.route` mocks of `e2e/mocks/` (handlers and typed fixture factories, `03-ui.md` §13.1; typed against the generated API types, so `tsc` catches fixture drift). `globalSetup` builds nothing; CI builds first, then starts `vite preview` on a free port (found by listening on port 0) and exports the URL. Each page is captured at 1440x900 and 390x844, dark and light, and asserts no console errors and no horizontal overflow at 390 px. Images are uploaded as CI artifacts for review; there are no pixel-diff baselines (font rendering differs between runners). Every UI PR adds specs for its pages.
- Dev dependencies (PR-04, D19 evidence in its PR body): `frontend/package.json`: `vitest`, `@vitest/coverage-v8`, `jsdom`, `@testing-library/react`, `@testing-library/user-event`, `@testing-library/jest-dom`; `e2e/package.json`: `@playwright/test`, `@axe-core/playwright`, `typescript`.

### 12.4 Screenshots (`scripts/screenshots.ts`, PR-26)

`node scripts/screenshots.ts` (Node 24 runs TypeScript directly; the script imports only `node:` modules) runs `pnpm --dir e2e exec playwright test -c flows.config.ts --project=screenshots` with `PARLARR_SCREENSHOTS=1`. The `screenshots` project uses dark theme, 1440x900, `deviceScaleFactor: 2`, `reducedMotion: "reduce"`, `page.clock.setFixedTime("2026-01-15T12:00:00Z")`, waits for `document.fonts.ready` and idle network, and writes `docs/screenshots/<page>.png` for the pages named in `03-ui.md`. In CI it runs on pushes to `staging` and on manual dispatch and uploads `docs/screenshots/` as an artifact; committing new screenshots is a normal PR.

---

## 13. CI job matrix (brief D17)

Common to every workflow: `runs-on: ${{ (github.event_name != 'pull_request' || github.event.pull_request.head.repo.full_name == github.repository) && fromJSON(vars.RUNS_ON || '"ubuntu-latest"') || 'ubuntu-latest' }}` (while the repository is public, use only GitHub-hosted runners: a fork pull request can rewrite `runs-on` and reach any runner registered for the repository); third-party actions pinned to full commit SHAs with a version comment; `permissions: contents: read` unless a job needs more; `concurrency: { group: "${{ github.workflow }}-${{ github.ref }}", cancel-in-progress: true }`; `timeout-minutes` on every job; triggers `pull_request` (to `staging` and `main`), `push` to `staging` and `main`, `workflow_dispatch`. No `paths` filters on workflows that carry required checks (a path-skipped required check blocks merging). Python 3.14 via `astral-sh/setup-uv` + `uv python install`; Node from `.node-version` via `actions/setup-node`; pnpm via `pnpm/action-setup`. Runners selected through `RUNS_ON` must be Linux with Docker (service containers, image builds). Jobs that use `docker/setup-qemu-action` set `image` to `docker.io/tonistiigi/binfmt:<tag>@sha256:<digest>` and `cache-image: false`; jobs that use `docker/setup-buildx-action` set `driver-opts: image=moby/buildkit:<tag>@sha256:<digest>` (multi-platform index digests). Publishing is gated as in D17, and only `release.yml` publishes: its push and release jobs run in the GitHub environment `publish`. The image goes only to GHCR, pushed with the job's `GITHUB_TOKEN`, so the environment holds no secrets (Docker Hub was dropped on 2026-12-01, brief D17). The environment's deployment protection limits it to the branch `main` and tags matching `v*` ("Selected branches and tags"), so a workflow on any other branch or tag that declares `environment: publish` is refused before it runs. GitHub checks only the ref name against that policy, not whether a tagged commit is on `main`, so anyone who can push a branch could push a `v*` tag pointing at a commit whose `release.yml` was modified. A repository tag ruleset on `v*` therefore restricts tag creation, update and deletion to maintainers and admins (Settings → Rules → Rulesets → New tag ruleset; target `v*`; rules "Restrict creations", "Restrict updates", "Restrict deletions"; bypass list: the Maintain and Admin roles). Publishing fails closed: it is enabled only when both the `publish` environment (with that deployment branch and tag policy) and the `v*` tag ruleset exist. GitHub offers environments with deployment policies and tag rulesets only on public repositories or on private repositories under a Pro, Team or Enterprise plan; on GitHub Free with a private repository neither exists, so the maintainer leaves `PUBLISH_ENABLED` unset until the repository is public or the plan allows both. Required reviewers on `publish` are optional extra hardening, never a substitute for the ruleset. No other job references that environment, and only the push job has `packages: write`. These gates bind only `release.yml`: GitHub cannot limit a `GITHUB_TOKEN` with `packages: write` to a branch, and GHCR grants Actions access per repository, so a workflow on any branch of the repository (including a pull request from a branch of the repository rather than a fork) could push the image. The image's integrity therefore rests on who has write access to the repository: the Write role goes only to trusted publishers, and where GitHub offers push rulesets, one restricts `.github/workflows/**` to the Maintain and Admin roles (`docs/maintainers/releasing.md`, "Who can publish").

| Workflow (owner) | Job | Steps | Env / services | Timeout |
|---|---|---|---|---|
| `backend.yml` (PR-01; PR-03 adds `test-postgres` and the coverage step; PR-06 adds tesseract packages) | `lint` | `uv sync --locked --all-extras`; `ruff check`; `ruff format --check`; `mypy` (strict, `backend/parlarr`) | — | 15 min |
| | `test` | `apt-get install ffmpeg tesseract-ocr tesseract-ocr-fra`; `uv sync --locked --all-extras`; `uv run pytest --cov --cov-report=xml --cov-report=json`; `uv run python scripts/check_coverage.py` (§14); upload `coverage.xml` | `PARLARR_REQUIRE=ffmpeg,libass,tesseract`, `CI=true`; checkout with `fetch-depth: 0` (coverage diff) | 50 min |
| | `test-postgres` | `uv sync --locked --all-extras`; `uv run pytest -m postgres` | service `postgres` (official image, newest stable major, pinned by digest; PR-03 picks it) with health check; `PARLARR_TEST_POSTGRES_URL=postgresql+asyncpg://parlarr:parlarr@localhost:5432/parlarr_test`, `PARLARR_REQUIRE=postgres` | 20 min |
| | `media-check` | `uv run --no-project python scripts/check_no_media.py` (job name as merged by PR-01) | — | 5 min |
| `frontend.yml` (PR-04) | `frontend-lint` | `pnpm --dir frontend install --frozen-lockfile`; `eslint`; `tsc --noEmit`; once PR-03's `parlarr openapi` exists, the first frontend PR that generates API types adds a drift check (generate from `uv run parlarr openapi`, `git diff --exit-code`) | — | 15 min |
| | `unit` | `pnpm --dir frontend exec vitest run --coverage` (thresholds §14) | — | 15 min |
| | `screenshot-shard 1/4` … `4/4` (matrix) | `pnpm --dir frontend build`; `pnpm --dir e2e install --frozen-lockfile`; `pnpm --dir e2e exec playwright install --with-deps chromium`; `pnpm --dir e2e exec playwright test -c playwright.config.ts --shard=i/4`; upload `e2e/output/screenshots/` as `screenshots-shard-i` and `test-results/` as `test-results-shard-i` (14 days) | — | 30 min each |
| | `screenshots` (required check; needs every shard, fails if one failed or was cancelled) | merge `screenshots-shard-*` into one artifact `screenshots` | — | 10 min |
| `e2e.yml` (PR-26) | `e2e` | apt `ffmpeg tesseract-ocr tesseract-ocr-fra`; `uv sync --locked --all-extras`; `pnpm install` in `frontend/` and `e2e/`; `pnpm --dir frontend build`; `pnpm --dir e2e exec playwright install --with-deps chromium`; `pnpm --dir e2e exec playwright test -c flows.config.ts`; upload `playwright-report/` and traces on failure | `CI=true` | 40 min |
| | `python-e2e` | `uv run pytest -m e2e` | — | 20 min |
| | `docs-screenshots` (push to `staging`, `workflow_dispatch` only; not named `screenshots`, which is the required check of `frontend.yml`: GitHub matches required checks by name) | as `e2e`, then `node scripts/screenshots.ts`; upload `docs/screenshots/` | — | 40 min |
| `docker.yml` (PR-25; #99 adds the real transcription checks) | `build` | `docker buildx build --platform linux/amd64 --load` (no push); `scripts/docker_smoke.sh <image>`; real local transcription: `scripts/fetch_model.py faster-whisper-tiny` (cached with `actions/cache`, SHA-256 verified), apt `espeak-ng`, speak `SPEECH_TEXT` to a WAV, then `scripts/verify_whisper_server.py --local-model` inside the built image through the entrypoint with `--network none` (`docs/maintainers/ci.md`) | `SPEECH_TEXT`, `SPEECH_EXPECT` (workflow `env`) | 45 min |
| | `trivy` | `aquasecurity/trivy-action` on the built image: severities CRITICAL and HIGH, `ignore-unfixed: true`, exit code 1 | — | 15 min |
| | `whisper-server` | `scripts/fetch_model.py ggml-tiny` (cached, SHA-256 verified); start the official whisper.cpp image (release v1.9.6, pinned by digest) with a unique container name and `-p 127.0.0.1::8080`; apt `ffmpeg espeak-ng`; `uv sync --locked`; speak `SPEECH_TEXT`, wait for `/health`, then `uv run python scripts/verify_whisper_server.py --url`; always print the server log and remove the container | `WHISPER_IMAGE`, `SPEECH_TEXT`, `SPEECH_EXPECT` | 15 min |
| | `multiarch` (push to `staging`/`main`) | buildx `linux/amd64,linux/arm64` with QEMU; never pushes (publishing belongs to `release.yml`, PR-27) | — | 90 min |
| `release.yml` (PR-27) | `release` | build multi-arch; `scripts/docker_smoke.sh` on the amd64 image before any push; SBOM/provenance; push and GitHub Release only when gated | — | 90 min |
| `docs.yml` (PR-28) | `docs` | `mkdocs build --strict`; regenerate the configuration reference (`uv run parlarr settings schema --format markdown`) and API reference (`uv run parlarr openapi`) and fail on `git diff` | — | 15 min |

`scripts/docker_smoke.sh <image>` (PR-25): runs the container with a unique name (`parlarr-smoke-<run id>-<random>`), `-p 127.0.0.1::9797` (random host port, read back with `docker port`), `-e PUID=1234 -e PGID=1234` and a temp `/config` volume; waits up to 60 s for `/ping` and for the health status `healthy`; checks `parlarr --version`, `ffmpeg -hide_banner -filters` contains `subtitles` (lesson 8), `tesseract --version`, `python -c "import faster_whisper"`, that the app process does not run as root and that files in `/config` belong to 1234:1234; always removes the container and volume (`trap`).

Suggested required checks for `staging`: `backend / lint`, `backend / test`, `backend / test-postgres`, `backend / media-check`, `frontend / frontend-lint`, `frontend / unit`, `frontend / screenshots`, `e2e / e2e`, `e2e / python-e2e`, `docker / build`, `docker / trivy`, `docker / whisper-server` (each becomes required once the PR that creates it has merged).

---

## 14. Coverage thresholds

| Scope | Threshold | Enforced by |
|---|---|---|
| Backend total, line + branch (`backend/parlarr`) | ≥ 85 % | `fail_under = 85` (§4), `backend.yml` `test` job |
| Backend files added or changed by the PR | ≥ 85 % each (files under 10 statements exempt) | `scripts/check_coverage.py` (PR-03, stdlib): reads `coverage.json` and `git diff --name-only --diff-filter=AM $(git merge-base origin/staging HEAD) -- backend/parlarr` |
| Frontend `frontend/src` (excluding generated API types, `main.tsx`, locale JSON, test files) | lines, statements, functions ≥ 80 %; branches ≥ 70 % | Vitest `coverage.thresholds` (PR-04) |
| API routes | 100 % have the auth test | `tests/api/test_auth_matrix.py` (§5.3) |
| UI pages | every page of `03-ui.md` has a screenshot spec and is visited by at least one e2e flow | checklist in PR-26's body; reviewers |

Code run only in subprocesses (`parlarr serve` in R3/R4, `parlarr demo`) is not measured; the in-process tests must cover the same code. Coverage is gathered on the SQLite job only.

---

## 15. Flake policy

- A flaky test is a bug. No `pytest-rerunfailures`; Playwright retries once in CI only to capture a trace, and `failOnFlakyTests` fails the job anyway.
- When a test flakes on `staging`: open an issue labelled `flaky` with the failing run link within the same day; either fix it in the next PR touching that area or quarantine it with `@pytest.mark.skip(reason="flaky: #<issue>")` / `test.fixme()` referencing the issue. Quarantine may last at most two weeks or until the next PR in that area, whichever is first; a quarantined lesson test (§2.2) blocks the next release.
- Common causes are banned by §0 and §5.4: fixed ports, sleeps, wall-clock time, shared temp files, network, unordered collections compared as lists, unbounded waits. Every wait has a deadline and fails with a message naming the condition.
- CI jobs never retry whole workflows automatically.

---

## 16. Running everything locally

Prerequisites (macOS): `uv`, `fnm` with Node 24.14.1 (`.node-version`), `pnpm`, Homebrew `ffmpeg` (no libass: `libass` tests skip), `tesseract` (add `fra` traineddata for the OCR tests, otherwise they skip), Docker Desktop for PostgreSQL and Docker smoke tests.

| Command | What it runs |
|---|---|
| `make sync` | `uv sync --all-extras`; `pnpm --dir frontend install`; `pnpm --dir e2e install` (once `e2e/` exists) |
| `make lint` | ruff check, ruff format --check, mypy, eslint, tsc |
| `make test` | `uv run pytest` (everything except `postgres` and `e2e`; `libass` tests skip unless it is available) |
| `make test-unit` | `uv run pytest -m "not slow and not integration and not postgres and not e2e" -x -q` (fast loop) |
| `make test-postgres` | starts `docker run -d --name parlarr-test-pg-<pid>-<random> -p 127.0.0.1::5432 -e POSTGRES_PASSWORD=... postgres:<pinned>`, waits for readiness, runs `PARLARR_TEST_POSTGRES_URL=... uv run pytest -m postgres`, removes the container (`trap`) |
| `make golden` | §9 |
| `make frontend-test` | `pnpm --dir frontend exec vitest run --coverage` |
| `make frontend-screenshots` | `pnpm --dir frontend build` + `pnpm --dir e2e exec playwright test -c playwright.config.ts` |
| `make e2e` | `pnpm --dir e2e exec playwright test -c flows.config.ts` (+ `uv run pytest -m e2e`) |
| `make screenshots` | `node scripts/screenshots.ts` |
| `make docker-smoke` | `docker build -t parlarr:smoke-<random> .` + `scripts/docker_smoke.sh` + image removal |
| `make check` | everything `backend.yml`, `frontend.yml` and `e2e.yml` run: `lint`, `test` + coverage check, `test-postgres` (needs Docker; fails with a clear message when Docker is not running), `media-check`, `frontend-test`, `frontend-screenshots`, `e2e` (each target exists once its owner PR has merged) |

`make check` deliberately excludes `docker-smoke` (a full image build); PRs that touch `docker/` or the Dockerfile run it too (D-T11). Useful environment variables: `PARLARR_REQUIRE`, `PARLARR_TEST_POSTGRES_URL`, `PARLARR_DEMO_LATENCY_MS`, `PARLARR_E2E_KEEP=1` (keep the e2e demo dir), `PARLARR_SCREENSHOTS=1`.

Real transcription checks (not part of `make check`): `scripts/verify_whisper_server.py` runs in both modes in `docker.yml` on every pull request and push, `--local-model` in `build` and `--url` against a real whisper.cpp `whisper-server` in `whisper-server` (§13, `docs/maintainers/ci.md`; `make verify-transcription` runs the same checks on a developer machine, outside Docker, with `WHISPER_URL` set for the remote mode). Locally there is also a faster-whisper run with a pre-downloaded model directory, `tests/transcribe/test_local_real.py` (marker `slow`, skips unless `PARLARR_TEST_WHISPER_MODEL_DIR` is set; tests never download models).

---

## 17. Ownership summary

| Item | PR |
|---|---|
| `tests/conftest.py`, pytest/coverage config, Makefile `test`/`lint`/`check`, `backend.yml` (`lint`, `test`, `media-check`) | 01 (merged); 05 (merged, earlier draft of the root files); PR-03 aligns them with §5.1 |
| `scripts/check_coverage.py`, Makefile `test-unit`/`golden`, coverage step of `backend.yml` | 03 |
| `tests/plugins/app.py`, auth matrix, WebSocket tests, `tests/test_import_layers.py`, `tests/db/test_migrations.py`, `test-postgres` job and Make target | 03 |
| Frontend Vitest setup, the `e2e/` package with the screen-spec harness (`playwright.config.ts`, `mocks/`, `screens/`), `frontend.yml` | 04 |
| Renderer/segmentation/merge goldens, ported `_selfcheck` | 05 |
| Synthetic media (`tests/synth/*` except `png.py`), `tests/fixtures/subtitles/`, `tests/plugins/synth.py`, OCR tests | 06 |
| `tests/mocks/whisper.py`, `tests/fixtures/transcripts/`, `tests/plugins/whisper.py`, `scripts/verify_whisper_server.py` | 07 |
| `tests/mocks/llm_openai.py`, `llm_anthropic.py`, `llm_responder.py`, `tests/plugins/llm.py`, prompt goldens | 08 |
| `tests/plugins/jobs.py` (`clock`, `job_runner`), R1, R6–R7 parts | 09 |
| `tests/plugins/pipeline.py`, R2–R8 | 10 |
| `tests/mocks/arr.py`, `arr_library.py`, Sonarr/Radarr webhook fixtures, `tests/plugins/arr.py` | 12 |
| `tests/mocks/bazarr.py`, `mediaservers.py`, `notify.py`, `smtp.py`, Bazarr fixture, `tests/plugins/integrations.py` | 13 |
| R9 | 15 |
| Column/RTL goldens | 20 |
| Preview tests (`libass`) | 21 |
| Transliteration goldens | 22, 23 |
| `docker.yml`, `scripts/docker_smoke.sh`, `make docker-smoke` | 25 |
| `parlarr demo` (`backend/parlarr/demo.py`), `tests/demo/`, `tests/synth/png.py`, `tests/mocks/__main__.py`, `tests/e2e/`, `e2e/flows/`, `e2e/flows.config.ts`, `e2e/support/`, `scripts/screenshots.ts`, `e2e.yml` | 26 |
| `release.yml` smoke step | 27 |
| `docs.yml` drift checks | 28 |
| Verbatim shared files that are not aligned files (`tests/fixtures/corpus/*.json` from Appendix A, empty `tests/mocks/__init__.py`) | the first PR that needs each (05, 06, 07 or 08), byte-for-byte from this document |
| Aligned files (`tests/conftest.py`, `tests/helpers.py`, `tests/corpus.py`, `tests/test_corpus.py`, `tests/synth/timeline.py`, `tests/mocks/base.py`, `tests/mocks/server.py`) | the rules of §5.1: staging's copy wins until PR-03 aligns them |

---

## 18. Decisions recorded in this document

- D-T1: `tests` is a package (`tests/__init__.py`, `pythonpath = ["."]`); area fixtures are auto-loaded from `tests/plugins/*.py`, so no PR edits a shared conftest.
- D-T2: Shared test files are given verbatim here (helpers, conftest, corpus loader and data, timeline, mock base and server) so parallel PRs add identical files.
- D-T3: An autouse guard blocks non-loopback connections and real DNS in every test (a real lookup raises `socket.gaierror(EAI_NONAME)`, so the merged `test_unresolvable_host_is_a_connect_error` of PR-01 keeps passing unchanged); `fake_dns` provides controlled lookups. Until PR-03 aligns the root files (§5.1), the staging guard raises `RuntimeError` on a real lookup instead.
- D-T4: `PARLARR_REQUIRE` turns tool-related skips into failures in CI.
- D-T5: Golden files live under `tests/fixtures/golden/`, the only test location where `check_no_media.py` allows subtitle files.
- D-T6: No pixel-diff screenshot baselines; screenshots are reviewed as artifacts.
- D-T7: Generated ASS/SRT files contain no wall-clock time, version or random data unless passed in, so resumed and uninterrupted runs produce identical bytes.
- D-T8: `parlarr demo` works only from a source checkout; it imports `tests.demo` and `tests.mocks` after adding the repository root to `sys.path`, and exits 2 elsewhere.
- D-T9: `TelegramConfig` gains `api_base_url: str = "https://api.telegram.org"` (optional field; also serves self-hosted Bot API servers) so the notifier can be tested against a mock.
- D-T10: Production code calls `parlarr.core.http.create_client` through the module attribute; unit tests replace that one seam.
- D-T11: `make check` covers the test and lint jobs of `backend.yml`, `frontend.yml` and `e2e.yml`; the Docker smoke test is `make docker-smoke`.
- D-T12: Coverage of new backend code (brief §4) is enforced per changed file by `scripts/check_coverage.py`, plus the 85 % total.
- D-T13: Bitmap text for OCR fixtures and demo artwork uses the public-domain `font8x8_basic` font and stdlib PNG writing (no Pillow, no `drawtext`).
- D-T14: Playwright uses `failOnFlakyTests` in CI; one retry exists only to capture traces.
- D-T15: Mocks expose unauthenticated `/__mock/*` control routes so the Playwright suite can inject faults and read call logs.
- D-T16: The demo stores its ports in `demo.json` and reuses them on restart, so kill/restart and `os.execv` restarts keep their saved connections working.
- D-T17: Playwright lives in the `e2e/` pnpm package; screen specs (`e2e/playwright.config.ts`, PR-04) and demo flows (`e2e/flows.config.ts`, PR-26) use separate configs (`03-ui.md` D-U12).
- D-T18: PR-01 and PR-05 merged before this document, and PR-05 added an earlier draft of the root test files, which are excluded from ruff. Until PR-03 merges, the staging copy of each aligned file wins. PR-03 replaces those files with the blocks here and removes the ruff exclude, and after that this document wins (§5.1). PR-03 also adds the coverage script and the remaining Makefile targets.

---

## Appendix A: corpus files (verbatim)

Each block is the exact content of `tests/fixtures/corpus/<lang>.json` (UTF-8, LF, trailing newline).

### `tests/fixtures/corpus/fr.json`

```json
{"language": "fr", "native": "en", "translit_scheme": null, "lines": [
{"id": "fr-001", "text": "Salut Margaux, t'as vu mon vélo ?", "tokens": ["Salut", "Margaux,", "t'as", "vu", "mon", "vélo", "?"], "translit": null, "vocalized": null, "lit": [["hi", 0], ["Margaux", 1], ["you", 2], ["have", 2], ["seen", 3], ["my", 4], ["bike", 5]], "natural": "Hi Margaux, have you seen my bike?", "notes": [], "tags": ["elision", "one_to_many", "punct_token", "question"]},
{"id": "fr-002", "text": "Non, j'sais pas où il est.", "tokens": ["Non,", "j'sais", "pas", "où", "il", "est."], "translit": null, "vocalized": null, "lit": [["no", 0], ["I", 1], ["know", 1], ["not", 2], ["where", 3], ["it", 4], ["is", 5]], "natural": "No, I don't know where it is.", "notes": [], "tags": ["elision", "one_to_many", "slang"]},
{"id": "fr-003", "text": "Je ne crois pas que ce soit une bonne idée.", "tokens": ["Je", "ne", "crois", "pas", "que", "ce", "soit", "une", "bonne", "idée."], "translit": null, "vocalized": null, "lit": [["I", 0], ["not", 1], ["believe", 2], ["that", 4], ["it", 5], ["be", 6], ["a", 7], ["good", 8], ["idea", 9]], "natural": "I don't think it's a good idea.", "notes": [], "tags": ["many_to_one", "no_gloss"]},
{"id": "fr-004", "text": "C'est ouf, on a raté le dernier métro !", "tokens": ["C'est", "ouf,", "on", "a", "raté", "le", "dernier", "métro", "!"], "translit": null, "vocalized": null, "lit": [["it", 0], ["is", 0], ["crazy", 1], ["we", 2], ["have", 3], ["missed", 4], ["the", 5], ["last", 6], ["metro", 7]], "natural": "That's insane, we missed the last train!", "notes": [], "tags": ["elision", "one_to_many", "slang", "punct_token"]},
{"id": "fr-005", "text": "Yanis, arrête de crier, les voisins dorment.", "tokens": ["Yanis,", "arrête", "de", "crier,", "les", "voisins", "dorment."], "translit": null, "vocalized": null, "lit": [["Yanis", 0], ["stop", 1], ["of", 2], ["shouting", 3], ["the", 4], ["neighbors", 5], ["sleep", 6]], "natural": "Yanis, stop shouting, the neighbors are asleep.", "notes": [], "tags": []},
{"id": "fr-006", "text": "Il fait trop froid dans cet apartement.", "tokens": ["Il", "fait", "trop", "froid", "dans", "cet", "appartement."], "translit": null, "vocalized": null, "lit": [["it", 0], ["makes", 1], ["too", 2], ["cold", 3], ["in", 4], ["this", 5], ["apartment", 6]], "natural": "It's way too cold in this apartment.", "notes": ["apartement → appartement (typo)"], "tags": ["source_fix"]},
{"id": "fr-007", "text": "On se retrouve à huit heures devant la boulangerie ?", "tokens": ["On", "se", "retrouve", "à", "huit", "heures", "devant", "la", "boulangerie", "?"], "translit": null, "vocalized": null, "lit": [["we", 0], ["meet", 2], ["at", 3], ["eight", 4], ["o'clock", 5], ["in", 6], ["front", 6], ["of", 6], ["the", 7], ["bakery", 8]], "natural": "Shall we meet at eight in front of the bakery?", "notes": [], "tags": ["one_to_many", "no_gloss", "punct_token", "question"]},
{"id": "fr-008", "text": "Inès m'a dit que t'étais malade.", "tokens": ["Inès", "m'a", "dit", "que", "t'étais", "malade."], "translit": null, "vocalized": null, "lit": [["Inès", 0], ["me", 1], ["has", 1], ["told", 2], ["that", 3], ["you", 4], ["were", 4], ["sick", 5]], "natural": "Inès told me you were sick.", "notes": [], "tags": ["elision", "one_to_many"]},
{"id": "fr-009", "text": "Bah ouais, grave, j'te jure.", "tokens": ["Bah", "ouais,", "grave,", "j'te", "jure."], "translit": null, "vocalized": null, "lit": [["well", 0], ["yeah", 1], ["totally", 2], ["I", 3], ["you", 3], ["swear", 4]], "natural": "Well yeah, totally, I swear.", "notes": [], "tags": ["elision", "slang", "one_to_many"]},
{"id": "fr-010", "text": "Tu veux un café ou un thé ?", "tokens": ["Tu", "veux", "un", "café", "ou", "un", "thé", "?"], "translit": null, "vocalized": null, "lit": [["you", 0], ["want", 1], ["a", 2], ["coffee", 3], ["or", 4], ["a", 5], ["tea", 6]], "natural": "Do you want coffee or tea?", "notes": [], "tags": ["punct_token", "question"]},
{"id": "fr-011", "text": "Ça fait trois jours qu'il pleut sans arrêt.", "tokens": ["Ça", "fait", "trois", "jours", "qu'il", "pleut", "sans", "arrêt."], "translit": null, "vocalized": null, "lit": [["that", 0], ["makes", 1], ["three", 2], ["days", 3], ["that", 4], ["it", 4], ["rains", 5], ["without", 6], ["stop", 7]], "natural": "It's been raining nonstop for three days.", "notes": [], "tags": ["elision", "one_to_many"]},
{"id": "fr-012", "text": "Allez, on y va, on est en retard !", "tokens": ["Allez,", "on", "y", "va,", "on", "est", "en", "retard", "!"], "translit": null, "vocalized": null, "lit": [["come", 0], ["on", 0], ["we", 1], ["there", 2], ["go", 3], ["we", 4], ["are", 5], ["late", 7]], "natural": "Come on, let's go, we're late!", "notes": [], "tags": ["one_to_many", "no_gloss", "punct_token"]}
]}
```

### `tests/fixtures/corpus/es.json`

```json
{"language": "es", "native": "en", "translit_scheme": null, "lines": [
{"id": "es-001", "text": "¿Has visto mis llaves?", "tokens": ["¿Has", "visto", "mis", "llaves?"], "translit": null, "vocalized": null, "lit": [["have", 0], ["you", 0], ["seen", 1], ["my", 2], ["keys", 3]], "natural": "Have you seen my keys?", "notes": [], "tags": ["one_to_many", "question"]},
{"id": "es-002", "text": "No sé, mira en la cocina.", "tokens": ["No", "sé,", "mira", "en", "la", "cocina."], "translit": null, "vocalized": null, "lit": [["not", 0], ["I", 1], ["know", 1], ["look", 2], ["in", 3], ["the", 4], ["kitchen", 5]], "natural": "I don't know, look in the kitchen.", "notes": [], "tags": ["one_to_many"]},
{"id": "es-003", "text": "Mañana vamos a la playa con Lucía.", "tokens": ["Mañana", "vamos", "a", "la", "playa", "con", "Lucía."], "translit": null, "vocalized": null, "lit": [["tomorrow", 0], ["we", 1], ["go", 1], ["to", 2], ["the", 3], ["beach", 4], ["with", 5], ["Lucía", 6]], "natural": "Tomorrow we're going to the beach with Lucía.", "notes": [], "tags": ["one_to_many"]},
{"id": "es-004", "text": "¡Qué calor hace hoy!", "tokens": ["¡Qué", "calor", "hace", "hoy!"], "translit": null, "vocalized": null, "lit": [["what", 0], ["heat", 1], ["makes", 2], ["today", 3]], "natural": "It's so hot today!", "notes": [], "tags": []},
{"id": "es-005", "text": "Me encanta este barrio.", "tokens": ["Me", "encanta", "este", "barrio."], "translit": null, "vocalized": null, "lit": [["me", 0], ["delights", 1], ["this", 2], ["neighborhood", 3]], "natural": "I love this neighborhood.", "notes": [], "tags": []},
{"id": "es-006", "text": "Te llamo cuando llegue.", "tokens": ["Te", "llamo", "cuando", "llegue."], "translit": null, "vocalized": null, "lit": [["you", 0], ["I", 1], ["call", 1], ["when", 2], ["I", 3], ["arrive", 3]], "natural": "I'll call you when I get there.", "notes": [], "tags": ["one_to_many"]}
]}
```

### `tests/fixtures/corpus/de.json`

```json
{"language": "de", "native": "en", "translit_scheme": null, "lines": [
{"id": "de-001", "text": "Hast du heute Abend Zeit?", "tokens": ["Hast", "du", "heute", "Abend", "Zeit?"], "translit": null, "vocalized": null, "lit": [["have", 0], ["you", 1], ["today", 2], ["evening", 3], ["time", 4]], "natural": "Are you free tonight?", "notes": [], "tags": ["question"]},
{"id": "de-002", "text": "Ich habe den Zug verpasst.", "tokens": ["Ich", "habe", "den", "Zug", "verpasst."], "translit": null, "vocalized": null, "lit": [["I", 0], ["have", 1], ["the", 2], ["train", 3], ["missed", 4]], "natural": "I missed the train.", "notes": [], "tags": []},
{"id": "de-003", "text": "Ruf mich an, wenn du angekommen bist.", "tokens": ["Ruf", "mich", "an,", "wenn", "du", "angekommen", "bist."], "translit": null, "vocalized": null, "lit": [["call", 0], ["me", 1], ["when", 3], ["you", 4], ["arrived", 5], ["are", 6]], "natural": "Call me when you've arrived.", "notes": [], "tags": ["many_to_one", "no_gloss"]},
{"id": "de-004", "text": "Das Wetter ist heute wunderschön.", "tokens": ["Das", "Wetter", "ist", "heute", "wunderschön."], "translit": null, "vocalized": null, "lit": [["the", 0], ["weather", 1], ["is", 2], ["today", 3], ["beautiful", 4]], "natural": "The weather is beautiful today.", "notes": [], "tags": []}
]}
```

### `tests/fixtures/corpus/ja.json`

```json
{"language": "ja", "native": "en", "translit_scheme": "ja.hepburn", "lines": [
{"id": "ja-001", "text": "今日は雨が降っています。", "tokens": ["今日", "は", "雨", "が", "降って", "います", "。"], "translit": ["kyō", "wa", "ame", "ga", "futte", "imasu", "."], "vocalized": null, "lit": [["today", 0], ["rain", 2], ["falling", 4], ["is", 5]], "natural": "It's raining today.", "notes": [], "tags": ["unspaced", "no_gloss", "punct_token"]},
{"id": "ja-002", "text": "駅はどこですか？", "tokens": ["駅", "は", "どこ", "です", "か", "？"], "translit": ["eki", "wa", "doko", "desu", "ka", "?"], "vocalized": null, "lit": [["station", 0], ["where", 2], ["is", 3]], "natural": "Where is the station?", "notes": [], "tags": ["unspaced", "no_gloss", "punct_token", "question"]},
{"id": "ja-003", "text": "ちょっと待ってください。", "tokens": ["ちょっと", "待って", "ください", "。"], "translit": ["chotto", "matte", "kudasai", "."], "vocalized": null, "lit": [["just", 0], ["wait", 1], ["please", 2]], "natural": "Please wait a moment.", "notes": [], "tags": ["unspaced", "punct_token"]},
{"id": "ja-004", "text": "明日、一緒に映画を見ませんか？", "tokens": ["明日", "、", "一緒", "に", "映画", "を", "見ません", "か", "？"], "translit": ["ashita", ",", "issho", "ni", "eiga", "o", "mimasen", "ka", "?"], "vocalized": null, "lit": [["tomorrow", 0], ["together", 2], ["movie", 4], ["won't", 6], ["we", 6], ["watch", 6]], "natural": "Why don't we watch a movie together tomorrow?", "notes": [], "tags": ["unspaced", "one_to_many", "no_gloss", "punct_token", "question"]}
]}
```

### `tests/fixtures/corpus/zh.json`

```json
{"language": "zh", "native": "en", "translit_scheme": "zh.pinyin_marks", "lines": [
{"id": "zh-001", "text": "你今天晚上有空吗？", "tokens": ["你", "今天", "晚上", "有空", "吗", "？"], "translit": ["nǐ", "jīntiān", "wǎnshang", "yǒukòng", "ma", "?"], "vocalized": null, "lit": [["you", 0], ["today", 1], ["evening", 2], ["have", 3], ["free", 3]], "natural": "Are you free tonight?", "notes": [], "tags": ["unspaced", "one_to_many", "no_gloss", "punct_token", "question"]},
{"id": "zh-002", "text": "我找不到我的钥匙了。", "tokens": ["我", "找不到", "我", "的", "钥匙", "了", "。"], "translit": ["wǒ", "zhǎobudào", "wǒ", "de", "yàoshi", "le", "."], "vocalized": null, "lit": [["I", 0], ["can't", 1], ["find", 1], ["my", 2], ["keys", 4]], "natural": "I can't find my keys.", "notes": [], "tags": ["unspaced", "one_to_many", "no_gloss", "punct_token"]},
{"id": "zh-003", "text": "我们明天去海边吧。", "tokens": ["我们", "明天", "去", "海边", "吧", "。"], "translit": ["wǒmen", "míngtiān", "qù", "hǎibiān", "ba", "."], "vocalized": null, "lit": [["we", 0], ["tomorrow", 1], ["go", 2], ["beach", 3]], "natural": "Let's go to the beach tomorrow.", "notes": [], "tags": ["unspaced", "no_gloss", "punct_token"]},
{"id": "zh-004", "text": "这家面馆的面特别好吃。", "tokens": ["这", "家", "面馆", "的", "面", "特别", "好吃", "。"], "translit": ["zhè", "jiā", "miànguǎn", "de", "miàn", "tèbié", "hǎochī", "."], "vocalized": null, "lit": [["this", 0], ["noodle", 2], ["shop", 2], ["'s", 3], ["noodles", 4], ["especially", 5], ["tasty", 6]], "natural": "The noodles at this noodle shop are really good.", "notes": [], "tags": ["unspaced", "one_to_many", "no_gloss", "punct_token"]}
]}
```

### `tests/fixtures/corpus/ru.json`

```json
{"language": "ru", "native": "en", "translit_scheme": "cyrillic.bgn_pcgn", "lines": [
{"id": "ru-001", "text": "Привет, как дела?", "tokens": ["Привет,", "как", "дела?"], "translit": ["Privet,", "kak", "dela?"], "vocalized": null, "lit": [["hi", 0], ["how", 1], ["things", 2]], "natural": "Hi, how are you?", "notes": [], "tags": ["question"]},
{"id": "ru-002", "text": "Я не знаю, где мой телефон.", "tokens": ["Я", "не", "знаю,", "где", "мой", "телефон."], "translit": ["Ya", "ne", "znayu,", "gde", "moy", "telefon."], "vocalized": null, "lit": [["I", 0], ["not", 1], ["know", 2], ["where", 3], ["my", 4], ["phone", 5]], "natural": "I don't know where my phone is.", "notes": [], "tags": []},
{"id": "ru-003", "text": "Пойдём в кино вечером?", "tokens": ["Пойдём", "в", "кино", "вечером?"], "translit": ["Poydëm", "v", "kino", "vecherom?"], "vocalized": null, "lit": [["shall", 0], ["we", 0], ["go", 0], ["to", 1], ["cinema", 2], ["in-the-evening", 3]], "natural": "Shall we go to the movies tonight?", "notes": [], "tags": ["one_to_many", "question"]},
{"id": "ru-004", "text": "Спасибо, всё было очень вкусно.", "tokens": ["Спасибо,", "всё", "было", "очень", "вкусно."], "translit": ["Spasibo,", "vsë", "bylo", "ochen’", "vkusno."], "vocalized": null, "lit": [["thanks", 0], ["everything", 1], ["was", 2], ["very", 3], ["tasty", 4]], "natural": "Thanks, everything was delicious.", "notes": [], "tags": []}
]}
```

### `tests/fixtures/corpus/ar.json`

```json
{"language": "ar", "native": "en", "translit_scheme": "ar.ala_lc", "lines": [
{"id": "ar-001", "text": "صباح الخير يا سارة.", "tokens": ["صباح", "الخير", "يا", "سارة."], "translit": ["ṣabāḥ", "al-khayr", "yā", "Sārah."], "vocalized": ["صَبَاح", "الْخَيْر", "يَا", "سَارَة."], "lit": [["morning", 0], ["the", 1], ["good", 1], ["O", 2], ["Sara", 3]], "natural": "Good morning, Sara.", "notes": [], "tags": ["rtl", "one_to_many"]},
{"id": "ar-002", "text": "أين المحطة؟", "tokens": ["أين", "المحطة؟"], "translit": ["ayna", "al-maḥaṭṭah?"], "vocalized": ["أَيْنَ", "الْمَحَطَّة؟"], "lit": [["where", 0], ["the", 1], ["station", 1]], "natural": "Where is the station?", "notes": [], "tags": ["rtl", "one_to_many", "question"]},
{"id": "ar-003", "text": "أنا جائع جدا.", "tokens": ["أنا", "جائع", "جدا."], "translit": ["anā", "jāʼiʻ", "jiddan."], "vocalized": ["أَنَا", "جَائِع", "جِدًّا."], "lit": [["I", 0], ["hungry", 1], ["very", 2]], "natural": "I'm very hungry.", "notes": [], "tags": ["rtl"]},
{"id": "ar-004", "text": "سنذهب إلى البحر غدا.", "tokens": ["سنذهب", "إلى", "البحر", "غدا."], "translit": ["sanadhhab", "ilá", "al-baḥr", "ghadan."], "vocalized": ["سَنَذْهَب", "إِلَى", "الْبَحْر", "غَدًا."], "lit": [["we", 0], ["will", 0], ["go", 0], ["to", 1], ["the", 2], ["sea", 2], ["tomorrow", 3]], "natural": "We'll go to the sea tomorrow.", "notes": [], "tags": ["rtl", "one_to_many"]}
]}
```

### `tests/fixtures/corpus/he.json`

```json
{"language": "he", "native": "en", "translit_scheme": "he.sbl", "lines": [
{"id": "he-001", "text": "בוקר טוב, דני.", "tokens": ["בוקר", "טוב,", "דני."], "translit": ["boqer", "tov,", "Dani."], "vocalized": ["בֹּקֶר", "טוֹב,", "דָּנִי."], "lit": [["morning", 0], ["good", 1], ["Dani", 2]], "natural": "Good morning, Dani.", "notes": [], "tags": ["rtl"]},
{"id": "he-002", "text": "איפה התחנה?", "tokens": ["איפה", "התחנה?"], "translit": ["eifo", "hatakhanah?"], "vocalized": ["אֵיפֹה", "הַתַּחֲנָה?"], "lit": [["where", 0], ["the", 1], ["station", 1]], "natural": "Where is the station?", "notes": [], "tags": ["rtl", "one_to_many", "question"]},
{"id": "he-003", "text": "אני רעב מאוד.", "tokens": ["אני", "רעב", "מאוד."], "translit": ["ani", "ra'ev", "me'od."], "vocalized": ["אֲנִי", "רָעֵב", "מְאֹד."], "lit": [["I", 0], ["hungry", 1], ["very", 2]], "natural": "I'm very hungry.", "notes": [], "tags": ["rtl"]},
{"id": "he-004", "text": "נלך לים מחר.", "tokens": ["נלך", "לים", "מחר."], "translit": ["nelekh", "layam", "makhar."], "vocalized": ["נֵלֵךְ", "לַיָּם", "מָחָר."], "lit": [["we", 0], ["will", 0], ["go", 0], ["to", 1], ["the", 1], ["sea", 1], ["tomorrow", 2]], "natural": "We'll go to the sea tomorrow.", "notes": [], "tags": ["rtl", "one_to_many"]}
]}
```

### `tests/fixtures/corpus/ko.json`

```json
{"language": "ko", "native": "en", "translit_scheme": "ko.rr", "lines": [
{"id": "ko-001", "text": "안녕하세요, 지민 씨.", "tokens": ["안녕하세요,", "지민", "씨."], "translit": ["annyeonghaseyo,", "Jimin", "ssi."], "vocalized": null, "lit": [["hello", 0], ["Jimin", 1], ["Ms.", 2]], "natural": "Hello, Jimin.", "notes": [], "tags": []},
{"id": "ko-002", "text": "역이 어디예요?", "tokens": ["역이", "어디예요?"], "translit": ["yeogi", "eodiyeyo?"], "vocalized": null, "lit": [["station", 0], ["where", 1], ["is", 1]], "natural": "Where is the station?", "notes": [], "tags": ["liaison", "one_to_many", "question"]},
{"id": "ko-003", "text": "같이 밥 먹을래요?", "tokens": ["같이", "밥", "먹을래요?"], "translit": ["gachi", "bap", "meogeullaeyo?"], "vocalized": null, "lit": [["together", 0], ["meal", 1], ["want", 2], ["to", 2], ["eat", 2]], "natural": "Do you want to eat together?", "notes": [], "tags": ["palatalization", "one_to_many", "question"]},
{"id": "ko-004", "text": "정말 감사합니다.", "tokens": ["정말", "감사합니다."], "translit": ["jeongmal", "gamsahamnida."], "vocalized": null, "lit": [["really", 0], ["thank", 1], ["you", 1]], "natural": "Thank you so much.", "notes": [], "tags": ["nasalization", "one_to_many"]}
]}
```

### `tests/fixtures/corpus/th.json`

```json
{"language": "th", "native": "en", "translit_scheme": "th.rtgs", "lines": [
{"id": "th-001", "text": "สวัสดีครับ", "tokens": ["สวัสดี", "ครับ"], "translit": ["sawatdi", "khrap"], "vocalized": null, "lit": [["hello", 0]], "natural": "Hello.", "notes": [], "tags": ["unspaced", "no_gloss"]},
{"id": "th-002", "text": "ห้องน้ำอยู่ที่ไหน", "tokens": ["ห้องน้ำ", "อยู่", "ที่ไหน"], "translit": ["hongnam", "yu", "thinai"], "vocalized": null, "lit": [["bathroom", 0], ["is", 1], ["where", 2]], "natural": "Where is the bathroom?", "notes": [], "tags": ["unspaced", "question"]},
{"id": "th-003", "text": "วันนี้ร้อนมาก", "tokens": ["วันนี้", "ร้อน", "มาก"], "translit": ["wanni", "ron", "mak"], "vocalized": null, "lit": [["today", 0], ["hot", 1], ["very", 2]], "natural": "It's very hot today.", "notes": [], "tags": ["unspaced"]},
{"id": "th-004", "text": "ขอบคุณมาก", "tokens": ["ขอบคุณ", "มาก"], "translit": ["khopkhun", "mak"], "vocalized": null, "lit": [["thank", 0], ["you", 0], ["very", 1], ["much", 1]], "natural": "Thank you very much.", "notes": [], "tags": ["unspaced", "one_to_many"]}
]}
```

### `tests/fixtures/corpus/hi.json`

```json
{"language": "hi", "native": "en", "translit_scheme": "indic.iast", "lines": [
{"id": "hi-001", "text": "नमस्ते, आप कैसे हैं?", "tokens": ["नमस्ते,", "आप", "कैसे", "हैं?"], "translit": ["namaste,", "āp", "kaise", "haiṃ?"], "vocalized": null, "lit": [["hello", 0], ["you", 1], ["how", 2], ["are", 3]], "natural": "Hello, how are you?", "notes": [], "tags": ["schwa", "question"]},
{"id": "hi-002", "text": "स्टेशन कहाँ है?", "tokens": ["स्टेशन", "कहाँ", "है?"], "translit": ["sṭeśan", "kahāṃ", "hai?"], "vocalized": null, "lit": [["station", 0], ["where", 1], ["is", 2]], "natural": "Where is the station?", "notes": [], "tags": ["schwa", "question"]},
{"id": "hi-003", "text": "मुझे बहुत भूख लगी है।", "tokens": ["मुझे", "बहुत", "भूख", "लगी", "है।"], "translit": ["mujhe", "bahut", "bhūkh", "lagī", "hai."], "vocalized": null, "lit": [["me", 0], ["very", 1], ["hunger", 2], ["struck", 3], ["is", 4]], "natural": "I'm very hungry.", "notes": [], "tags": ["schwa"]},
{"id": "hi-004", "text": "कल हम समुद्र जाएँगे।", "tokens": ["कल", "हम", "समुद्र", "जाएँगे।"], "translit": ["kal", "ham", "samudra", "jāeṃge."], "vocalized": null, "lit": [["tomorrow", 0], ["we", 1], ["sea", 2], ["will", 3], ["go", 3]], "natural": "We'll go to the sea tomorrow.", "notes": [], "tags": ["schwa", "one_to_many"]}
]}
```
