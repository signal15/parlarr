> Working name in the original spec: Glossarr. Renamed Parlarr (see 00-brief.md D1). Where this spec and the brief disagree, the brief wins. "This folder" (the prototype location) means the parent folder of the repository checkout, which is not part of the repository (brief D18).

# Parlarr — build spec

> Working name: **Parlarr** (check GitHub, Docker Hub and domain availability before the first release; rename freely — keep it in one constant/config so a rename is a find-and-replace). Do **not** use "Lingarr" (an existing project) or "Bazarr" (existing).

## /goal

Build **Parlarr**, a self-hosted, Docker-packaged *arr-style web app that automatically creates **language-learning subtitles** for a media library: for every line of dialogue it shows (1) the original-language text with each word color-coded, (2) a word-for-word literal gloss in the user's native language, each word colored to match its source word, and (3) a natural, conversational translation. An optional transliteration line is added for non-Latin scripts. It integrates with Sonarr, Radarr and Bazarr, flags titles that are not in the user's native language, recommends and queues generation, monitors progress, and is configurable for many scenarios. Ship it as a multi-arch Docker image with CI publishing to GHCR (Docker Hub dropped, brief D17), an Unraid template, and a GitHub README with real screenshots.

Done means every item in **Definition of done** (bottom) is true.

---

## 1. Background: what the prototype proved

A working prototype lives in this folder. Read it before designing; port its logic rather than reinventing it.

| File | What it does | Port to |
|---|---|---|
| `make_ass.py` | Builds the inline-mode `.ass` file from cue JSON (`fr` tokens, `lit` `[gloss, src_index]` pairs, `en`). 8-color palette, per-word `\c` tags, outline/shadow. | `renderer/inline.py` |
| `prep_whisper.py` | Whisper JSON (word timestamps) → subtitle-sized cues; hallucination filters; batch splitting. Has `_selfcheck()`. | `pipeline/segment.py` |
| `merge.py` | Merges translated batches, restores timings, drops song/credit cues, flags batch cross-contamination by fuzzy-matching each translated cue against its source. | `pipeline/merge.py` |
| Example output folders | Cue JSON and `.ass` outputs for two sources (an SRT transcript and a Whisper transcript). Reference only: never commit them, or text taken from them, to the repo. | reference only |

Hard-won lessons (encode these as code and tests):

1. **Subtitle tracks lie.** A track tagged `fre` may be *Forced* (only the foreign-language lines: one French track was Forced, with 254 French cues vs 563 English). Detect via the forced disposition, titles like "Forced", and a cue-count ratio vs the reference/English track (< ~0.6 ⇒ partial).
2. **Image subtitles (PGS/VobSub) need OCR.** Treat OCR as an optional, off-by-default source.
3. **Bilingual tracks exist** (one ASS track titled "Simplified Chinese & French" held both languages, each cue `zh\Nfr`). Split lines by script/language detection and extract the wanted language.
4. **Transcripts have typos.** The translation step must fix obvious source errors and record what it changed.
5. **Whisper**: skips singing/crowd chanting (one transcript lost its first 4 minutes), mishears slang and names, never marks speaker turns, loops on repeated lines. `compression_ratio` flags whole 30-second windows, so dropping on it deletes genuine heated speech; collapse exact back-to-back repeats instead. Drop segments with no letters and known credit junk ("Sous-titrage…", a subtitling community's credit line, "Merci d'avoir regardé").
6. **Word alignment is the core data.** Every gloss word points to a source token index; one-to-many ("c'est" → "it is") and many-to-one ("ne…pas" → "not") are both normal. Validate every index.
7. **Batch translation must be resumable and verifiable.** Parallel batches once cross-contaminated each other's scratch files; the fuzzy source-match check caught it. Keep per-job isolated working directories.
8. **Rendering**: Homebrew ffmpeg lacked libass. The container's ffmpeg must have libass (Debian/Ubuntu ffmpeg does) so the app can render preview frames.
9. **MLX/Metal Whisper runs only natively on macOS**, never inside Docker. Remote transcription must be a first-class backend.
10. **Cost reality**: 1h40 of video ≈ 1,200–1,600 cues; translation ≈ 270k subagent tokens on a Sonnet-class model vs ≈ 820k on an Opus-class model. Show estimates before running and enforce budgets.

---

## 2. Architecture

- **Backend**: Python 3.12, FastAPI, Uvicorn. SQLAlchemy 2 + Alembic migrations, SQLite by default (`/config/parlarr.db`), PostgreSQL optional via env.
- **Jobs**: DB-backed job queue with an in-process worker pool (no Redis requirement). Jobs are resumable at stage and batch granularity, can be cancelled, retried and prioritized. Separate concurrency limits per resource: ffmpeg, transcription, translation (API rate limits).
- **Realtime**: WebSocket (or SSE) channel pushing job/queue/progress events to the UI, the same role SignalR plays in Sonarr.
- **Frontend**: React + TypeScript + Vite, served by the backend on the same port. Use a component library (Mantine recommended). **Look and feel of Sonarr/Radarr**: dark default theme with a light option, left sidebar nav, top search, table/poster/overview views, tabbed Settings, Activity/Queue/History, System/Status/Tasks/Logs. Original styling and code; mimic the layout conventions, not their assets or branding.
- **Media tooling**: ffmpeg/ffprobe (with libass) in the image; `pysubs2` for subtitle IO; `fontTools` for text metrics in column mode.
- **Packaging**: single image, multi-arch `linux/amd64` + `linux/arm64`. `PUID`/`PGID`/`TZ`/`UMASK` env vars, `/config` volume, media mounted at the same paths the *arr apps use (with optional path mappings). Healthcheck endpoint. Non-root runtime.
- **Code layout** (suggested): `backend/parlarr/{api,core,db,jobs,integrations,sources,transcribe,translate,transliterate,pipeline,renderer}`, `frontend/`, `docker/`, `docs/`, `tests/`.

---

## 3. Pipeline

For each media item (movie file or episode file), as stages with persisted state:

1. **Probe**: ffprobe streams; find sidecar subtitles (`.srt/.ass/.ssa/.vtt/.sub/.idx/.sup`) next to the video; read *arr metadata (original language, audio languages).
2. **Choose source(s)**: following the user's source priority (section 4).
3. **Acquire source text**: extract text subs, read sidecars, ask Bazarr, OCR (if enabled), and/or transcribe audio.
4. **Fuse / correct** (Hybrid): align Whisper words with subtitle cues by time; the LLM gets both per cue and keeps spoken wording and Whisper word timings while taking spelling, names, slang and speaker dashes from the subtitle text. Store a per-cue **confidence** (agreement score) and flag low-confidence cues.
5. **Segment**: subtitle-sized cues (configurable: max chars/line, max lines, min/max duration, gap split). Port `prep_whisper.py`.
6. **Clean**: drop music/lyrics-only cues (option to keep), credits, empty lines; strip SDH sound tags (option to keep).
7. **Translate**: batch cues to the translation backend; for each cue get `tokens` (source), `translit` (per token, if script needs it), `lit` (`[gloss_word, token_index]` pairs, source word order), `natural`, `notes` (source fixes made). Strict JSON schema, validation, retry on failure, resume from the first missing cue.
8. **Verify**: index ranges, counts, fuzzy match against the source (cross-contamination guard), empty fields, duplicate-run detection.
9. **Render**: inline and/or column mode (section 6) to `.ass`; optional fallback formats.
10. **Write outputs** next to the video (never overwrite unless the user enabled overwrite); notify *arr/media servers; record cost, tokens, durations and warnings.

Every stage logs, reports progress (`batch 3/8`, `transcribing 42%`), and can be retried alone.

---

## 4. Source modes and priority (user-orderable)

Settings → Sources shows an ordered, drag-to-reorder list with per-source enable toggles. The default order:

1. **Hybrid**: Whisper transcript, auto-corrected against original-language text subtitles when any are available (embedded text track, sidecar, or Bazarr-fetched). Falls through when transcription is unavailable.
2. **Embedded text subtitle** in the original language (full, not forced).
3. **Sidecar text subtitle** in the original language.
4. **Bazarr**: request or read original-language subtitles Bazarr has downloaded.
5. **Whisper only**: transcription without correction.
6. **OCR of image subtitles** (PGS/VobSub via tesseract), off by default.

Plus:
- **Track-quality gate**: reject forced/partial tracks automatically (forced flag, "Forced" or "Signs" titles, cue-ratio threshold, mostly-non-target-language content). Show why a track was rejected.
- **Language override** per title (when *arr metadata is wrong, for example a film listed as English that is partly French).
- **Per-library and per-title overrides** of the priority list.
- **Bilingual track splitting** by script and language detection.

---

## 5. Backends (all pluggable, configured in Settings)

### Transcription
- **Remote OpenAI-compatible** `POST /v1/audio/transcriptions` with word timestamps (`timestamp_granularities[]=word`, `response_format=verbose_json`). Works with OpenAI, **whisper.cpp `whisper-server`** (recommended on Apple Silicon Macs, Metal GPU), speaches/faster-whisper-server, and similar. Configurable base URL, API key, model, language hint, timeout. Upload audio (16 kHz mono FLAC/Opus) or, when the server shares the media mount, send a path (optional "shared path" mode with path mapping).
- **Local in-container** faster-whisper on CPU (optional; slow but needs nothing else). NVIDIA GPU variant image tag (`:cuda`) if feasible.
- **Chunking** for APIs with size limits (OpenAI 25 MB), with overlap and timestamp stitching.
- Hallucination filtering per section 1, lesson 5. VAD option.
- **Privacy notice** in the UI whenever audio would leave the local network.

### Translation (LLM)
- **Anthropic** (Claude) native SDK and **any OpenAI-compatible chat endpoint** (OpenAI, OpenRouter, Ollama, LM Studio, vLLM, LiteLLM). Per-task model selection (translation, hybrid fusion, review), temperature, batch size, concurrency, request timeout, retries with backoff.
- Use structured output / JSON schema / tool calling where the provider supports it; otherwise parse and validate.
- **Editable prompt templates** with sane defaults (port the prototype prompt: fix only obvious source errors, literal gloss in source order with index alignment, idiomatic natural line keeping tone and swearing, never consult the existing native-language subs for the natural line unless the user enables "reference mode").
- **Cost control**: token counting, per-job estimate before running (cues × avg tokens × model price table, editable), per-job / daily / monthly budget caps, auto-pause on cap, running cost shown live. Record actual input/output/cached tokens per job.

### Transliteration (line B, only for scripts that need it; toggle per language)
- Chinese: word segmentation (jieba) + Pinyin with tone marks (pypinyin); Cantonese Jyutping (pycantonese). The LLM resolves polyphones; the library cross-checks.
- Japanese: fugashi + UniDic readings → Hepburn romaji (cutlet); option for kana instead of romaji.
- Korean: Revised Romanization following pronunciation (g2pK or equivalent).
- Cyrillic: deterministic scheme (selectable), optional stress marks.
- Arabic and Hebrew: vowel restoration (LLM; CAMeL Tools / Nakdan optional) then transliteration; right-to-left handling (section 6).
- Thai/Lao/Khmer/Burmese: segmentation (PyThaiNLP for Thai) + national romanization.
- Indic scripts: indic-transliteration with schwa handling.
- Disagreement between the LLM and the library flags the cue for review.

---

## 6. Output and rendering

**Always three lines** (no two-line variant): A original (per-word colors), C literal gloss (smaller, italic, colors matching A), D natural translation (white). **B transliteration** is inserted between A and C when enabled for that script.

**Two layout modes**, user-selectable globally and per title:
- **Inline** (prototype behavior): each line centered; colors carry the alignment.
- **Column**: each word of A is placed with `\pos`, and its gloss (and transliteration) sits directly beneath it, column width = max(source, gloss, translit). Text widths measured with fontTools against the exact font used; long cues wrap into multiple column rows; RTL scripts laid out right to left word by word (avoid relying on the player's bidi reordering of colored runs). The prototype mockup is the reference.

**Style settings** with a live preview (rendered server-side with ffmpeg+libass onto a frame from the actual title, or a neutral background): palette (default 8 colors, colorblind-safe preset), fonts per script (bundle Noto Sans, Noto Sans CJK, Noto Naskh Arabic, Noto Sans Hebrew, Noto Sans Thai; option to embed fonts in the `.ass` `[Fonts]` section for players without them), sizes per line, outline/shadow, translucent backing box option, vertical margin, max line width.

**Files**: `<video base>.<srclang>.learn.ass` by default (pattern configurable, e.g. `{base}.{lang}.learn.{mode}.ass`), written next to the video. Options: write both layout modes, also export a plain fallback (`.srt` with three uncolored lines) for players that ignore ASS styling, never overwrite (default) or overwrite-own-files-only. Record generated files in the DB so the app can clean up or regenerate them, and never touch files it did not create.

**Player compatibility notes** in docs: libass-based players (mpv, VLC, IINA, Jellyfin web, Plex burn-in) render everything; some native TV clients simplify ASS. Column mode depends on font availability; embedded fonts mitigate that.

---

## 7. Library, languages and recommendations

- **Languages**: the user's native language (target of C and D; default English), and a list of learning languages with per-language settings (transliteration on/off, scheme, priority).
- **Library sync** from Sonarr/Radarr (API v3, multiple instances each): series/movies/episodes/files, original language, audio and subtitle languages from mediaInfo, tags, quality, paths. Incremental sync on schedule plus on webhook.
- **Flagging**: every title whose original language ≠ native language (or whose audio includes a learning language) is flagged. Show badges: has full original-language text track / forced-only / image-only / none; needs Whisper; already generated; out of date.
- **Recommendations page**: ranked list of titles worth generating, scored by: matches a learning language, source quality available (text track > Hybrid-capable > Whisper-only > OCR), estimated cost and time, popularity/rating from *arr metadata, and whether the audio is actually in that language. One-click "Generate" and bulk select. Explain each score.
- **Auto-generate rules**: per library/language/tag/quality profile, "on import" and/or scheduled, with budget guards. Episode handling: whole series, season, or new episodes only.
- **Manual search/add** by title for one-off jobs.

---

## 8. Integrations and API

### Inbound (Parlarr's own API)
- REST API at `/api/v1`, OpenAPI docs at `/api/docs`. Auth via `X-Api-Key` header or `apikey` query param. API key generated on first run, shown and regenerable in Settings → General, same pattern as the *arr apps.
- Webhook endpoints:
  - `POST /api/v1/webhook/sonarr` and `/radarr`: accept the *arr "Connect → Webhook" payloads (On Import/On Upgrade/On Rename/On Delete) and queue work.
  - `POST /api/v1/webhook/bazarr`: for Bazarr's **post-processing command** (provide a ready-to-paste `curl` command using Bazarr's variables for episode path, subtitle path and language). New original-language subs from Bazarr trigger (re)generation in Hybrid mode.
  - Generic `POST /api/v1/command` (`{"name":"Generate","path":...}` etc.).
- **Security**: incoming paths must resolve inside configured library roots (no traversal), rate limiting on auth failures, CORS off by default.
- UI auth: Forms (login page) or Basic, with optional "disabled for local addresses", matching *arr behavior.

### Outbound (from Parlarr to other services), each with URL + API key + test button
- Sonarr and Radarr (multiple instances): sync, path info, trigger rescan after writing files so sidecars are noticed.
- Bazarr: read available subtitles / trigger a search for original-language subtitles.
- Media servers (optional): Jellyfin, Emby, Plex: refresh the item after writing files.
- Transcription and translation backends (section 5).
- Notifications: generic webhook, Discord, Telegram, ntfy, Gotify, email; or Apprise URL list. Events: job done, job failed, budget cap hit, new recommendations.
- Store secrets server-side only; mask in the UI and in logs; never return them from the API after saving. Outbound URL validation (avoid SSRF into link-local/metadata addresses unless explicitly allowed).
- Anonymous usage ping to the developer (owner decision of 2026-12-03, brief D22): once a day, on by default, off with **Send anonymous usage data** in Settings → General or the setup wizard, or with `PARLARR_ANONYMOUS_USAGE=false`. It sends only a random installation ID, the version, the operating system, the architecture and whether Parlarr runs in the official image; never media, titles, paths, settings, host names, account data, audio or subtitle text.

---

## 9. UI pages (Sonarr-like)

- **Library**: Movies and Series, with poster/table/overview views, filters (language, status, flag, source availability), search, bulk actions.
- **Title detail**: files, detected tracks with the quality-gate verdict, chosen source chain, generated outputs, cost, history; buttons Generate / Regenerate / Change source / Change layout; **cue review editor** listing low-confidence and source-fixed cues side by side (source, Whisper, final), editable, with re-render.
- **Recommendations** (section 7).
- **Activity**: Queue with live per-stage progress bars and ETA, History, Blocklist/Failed with retry.
- **Settings tabs**: General (host, port, URL base, auth, API key, backups, updates, anonymous usage data), Languages, Media Management (paths, mappings, file naming, overwrite policy, cleanup), Sources (priority list, quality gate, OCR), Transcription, Translation (providers, models, prompts, budgets, price table), Transliteration, Output & Style (layout mode, palette, fonts, live preview), Connect (Sonarr/Radarr/Bazarr/media servers/notifications), UI (theme, date formats).
- **System**: Status (versions, ffmpeg capabilities incl. libass, backend reachability), Tasks (scheduled jobs, run now), Logs (viewer + download), Backup/Restore (`/config` zip), Updates (changelog link).
- Accessibility: keyboard navigation, focus states, color-contrast-checked palettes, colorblind-safe default.

---

## 10. Non-functional requirements

- Never modify or delete original media or files the app did not create.
- Idempotent and resumable jobs; crash-safe (state in DB, scratch in `/config/work/<job>`; cleaned on success, kept on failure for debugging, size-capped).
- Structured logging with redaction of secrets; log levels configurable.
- Works on low-power hosts (Raspberry Pi 4/5, NAS): heavy work is remote by default; local Whisper optional.
- Configuration via UI, persisted in DB; env vars for bootstrap (port, URL base, DB URL, log level) and `PARLARR_ANONYMOUS_USAGE=false` to turn the usage ping off (brief D22).
- i18n-ready frontend strings (English shipped).
- Database backups on schedule; migrations tested up and down.

---

## 11. Testing

- **Unit (pytest)**: segmentation (port `_selfcheck`), hallucination filters, track-quality gate (forced/partial/image/bilingual), alignment validation, merge and contamination guard, renderer (golden `.ass` snapshots for inline and column, LTR and RTL), transliteration adapters, cost estimation, path security.
- **Integration**: synthetic fixtures generated at test time with ffmpeg (short video + generated text subtitle tracks incl. a forced track, a bilingual track and a PGS track); mock transcription and LLM servers implementing the OpenAI-compatible and Anthropic APIs with canned responses; mock Sonarr/Radarr/Bazarr APIs and webhook payloads.
- **Frontend**: Vitest for components; **Playwright** e2e against a seeded demo instance (fake library with public-domain or generated artwork) covering setup, sync, recommendation → generate → progress → review → output.
- No copyrighted media, posters or film-derived subtitle text in the repo or screenshots. Use generated test patterns, public-domain/CC sources (e.g. Blender open movies), and invented demo titles.

---

## 12. Packaging, CI/CD and distribution

- **Dockerfile**: multi-stage (frontend build → Python wheels → slim runtime with ffmpeg+libass, fonts, tesseract optional layer). Labels (OCI), healthcheck, non-root, `PUID/PGID` support.
- **docker-compose.yml** example with Sonarr/Radarr/Bazarr alongside, and an example of pointing transcription at a Mac.
- **GitHub Actions**:
  - On PR: lint (ruff, mypy, eslint, tsc), tests (backend, frontend, e2e), Docker build (no push), Trivy scan.
  - On tag `v*`: buildx multi-arch, push to **GHCR** (`ghcr.io/signal15/parlarr`) with tags `latest`, `X.Y.Z`, `X.Y`, `develop` from main; generate SBOM and provenance; create the GitHub Release with changelog (release-please or git-cliff). Docker Hub was dropped by the owner on 2026-12-01 (brief D17): public GHCR images pull without a login.
  - Required secrets: none (GHCR uses `GITHUB_TOKEN`); publishing is switched on with the repository variable `PUBLISH_ENABLED`. Document how. **Do not push images or create releases without the owner's go-ahead.**
- **Image listing**: the GHCR package page, with the description (≤100 chars) from the image's OCI labels and a link to the repository; the install guide covers quick start, env vars, volumes, ports, tags and supported architectures. (The Docker Hub listing `docs/DOCKERHUB.md` went with Docker Hub, brief D17.)
- **Unraid** Community Applications template XML (`docker/unraid/parlarr.xml`) with icon.
- Optional: TrueNAS/Portainer notes.
- **Versioning**: SemVer; in-app version and update check against GitHub Releases.

---

## 13. Documentation

- **README.md** for GitHub: hero screenshot, what it does (with an example rendered frame in both layout modes, generated from synthetic or CC content), features, quick start (docker run and compose), first-run setup, integration guides (Sonarr/Radarr webhook, Bazarr post-processing command, media server refresh), transcription on a Mac (whisper.cpp `whisper-server` install, model download, launchd plist, firewall/LAN-only and token advice), translation provider setup (Anthropic, OpenAI, OpenRouter, Ollama), cost expectations table, player compatibility, FAQ, troubleshooting, contributing, license, acknowledgements (Whisper, *arr community).
- **Screenshots** captured automatically by a Playwright script (`scripts/screenshots.ts`) against the seeded demo instance in dark theme at 1440×900 and 2×, saved to `docs/screenshots/`, referenced from the README and the docs. Re-runnable in CI.
- `docs/` site (MkDocs Material) with full configuration reference generated from the settings schema, API reference from OpenAPI.
- `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, issue and PR templates.
- **License**: AGPL-3.0-or-later (brief D20).

---

## 14. Milestones

1. **Skeleton**: repo layout, FastAPI + DB + migrations, React shell with *arr-style layout, auth + API key, Docker image builds, CI on PRs.
2. **Core pipeline (CLI first)**: probe, track-quality gate, text-sub source, Whisper remote backend, segmentation, translation (Anthropic + OpenAI-compatible), verification, inline renderer. Reproduce the prototype outputs on fixtures.
3. **Jobs + monitoring**: queue, workers, resumability, progress over WebSocket, Activity UI, cost tracking and budgets.
4. **Integrations**: Sonarr/Radarr sync + webhooks, Bazarr post-processing endpoint, media-server refresh, notifications.
5. **Library UX**: flags, recommendations, auto-generate rules, title detail, cue review editor.
6. **Hybrid mode** with confidence scoring; source priority UI.
7. **Column mode**, live style preview, fonts, RTL.
8. **Transliteration** adapters (Cyrillic and Korean first, then Chinese, Japanese, Arabic, Hebrew, Thai, Indic).
9. **Distribution**: multi-arch release workflow to GHCR, Unraid template, README + screenshots, docs site.

---

## 15. Definition of done

- [ ] `docker compose up` on a fresh host gives a working UI; first-run wizard sets native language, learning languages, Sonarr/Radarr, transcription and translation backends, and shows the API key.
- [ ] Library syncs from Sonarr and Radarr; non-native titles are flagged with source-availability badges; recommendations are ranked with explanations and cost estimates.
- [ ] Generating a title produces a 3-line (plus optional transliteration) `.ass` next to the video in inline and/or column mode, with live progress, cost, and resumability after a container restart mid-job.
- [ ] Source priority is user-orderable; Hybrid uses Whisper corrected by original-language subtitles when available and falls back in the configured order; forced/partial/image tracks are detected and explained.
- [ ] Remote OpenAI-compatible transcription (verified against whisper.cpp `whisper-server`) and local CPU transcription both work; Anthropic and OpenAI-compatible translation both work; budgets stop runaway spend.
- [ ] Inbound API with API key + Sonarr/Radarr/Bazarr webhooks work; outbound integrations have test buttons; secrets are never exposed.
- [ ] Unit, integration and e2e tests pass in CI; images build for amd64 and arm64; release workflow is ready to push to GHCR once `PUBLISH_ENABLED` is set.
- [ ] README with auto-generated screenshots, Unraid template, docs site, and contributing/security files exist.
- [ ] No copyrighted media or film-derived text in the repository.
