# Continuous integration

Each area has its own workflow in `.github/workflows/` (brief D17); `docs/design/04-testing.md`
section 13 lists every job, including the real transcription checks below, and the suggested
required checks. This page covers what maintainers need to know beyond that table: how the real
transcription checks work and which checks are required.

## Real transcription checks (`docker.yml`)

Unit and integration tests talk to a mock whisper server and a fake faster-whisper. Two checks run
the real backends on every pull request and push:

| Job | What it runs | Model |
|---|---|---|
| `build` (step "Real local transcription inside the image") | `scripts/verify_whisper_server.py --local-model` inside the freshly built `parlarr:ci` image, with the app's default local settings (CPU, int8, beam search, VAD filter). It runs through the entrypoint (unprivileged app user) and with `--network none`, so nothing is downloaded at run time | faster-whisper tiny (`Systran/faster-whisper-tiny`) |
| `whisper-server` | the official whisper.cpp image of release v1.9.6, then `scripts/verify_whisper_server.py --url` on the runner against it | whisper.cpp ggml tiny (`ggerganov/whisper.cpp`, `ggml-tiny.bin`) |

Both transcribe the same clip: `SPEECH_TEXT` (an invented French sentence, workflow `env`)
spoken by `espeak-ng -v fr -s 130` at run time. Audio is never committed (brief D18). The script
sends the clip through the same steps as a job (ffmpeg extraction to 16 kHz mono FLAC,
transcription with word timestamps, parsing into a `Transcript`). It fails unless the result has
timed segments, word timestamps in time order and the word `SPEECH_EXPECT` (`bonjour`). Accents
and case are ignored when the word is compared. The tiny models get parts of the robotic
espeak-ng sentence wrong, so only the greeting is asserted.

The clip is tuned for that word. The first version ("Bonjour Margaux. On va au marché demain
matin ?" at espeak-ng's default speed) passed on one runner and came back as "Un jour, un jour"
on another. CTranslate2's int8 kernels differ between CPU generations, so the same audio and
model can decode differently. With the pause after "Bonjour !" and the slower speech, "bonjour"
came back in all 48 local trials (int8, float32 and int8_float32; 1 and 4 threads; beam 1 and 5;
VAD on and off; speeds 130 and 175) and from whisper.cpp. If you change the sentence, repeat
that kind of check before merging.

### Models

`scripts/fetch_model.py` (standard library only) downloads each model file from its official
Hugging Face repository at a pinned commit and checks the SHA-256 of every file. A file that is
already present with the right checksum is kept. `actions/cache` keeps the files in
`~/.cache/parlarr-ci/` under a key derived from `scripts/fetch_model.py`, so a change to the
pins starts a new cache. Every run verifies the files again, so a corrupted cache cannot reach
the tests: the script downloads the file again, and a download with the wrong checksum fails the
job.

### Time

Measured in the pull request that added these checks, on GitHub-hosted `ubuntu-latest` (Ubuntu
26.04): the local check adds about 15 s to `build` (`apt-get install espeak-ng`, the cold-cache
download of about 80 MB, and the transcription). `whisper-server` takes about 1 minute in total,
mostly pulling the whisper.cpp image (about 500 MB compressed) and installing ffmpeg. Both stay
far inside their timeouts (45 and 15 minutes), and `whisper-server` runs in parallel with `build`.

### Updating the pins

- whisper.cpp image: the upstream workflow tags every daily build `main-<commit>`. Take the
  commit of the new release tag (`gh api repos/ggml-org/whisper.cpp/commits/<tag> --jq .sha`),
  check that `ghcr.io/ggml-org/whisper.cpp:main-<commit>` exists, and pin it by the digest of its
  image index (`docker buildx imagetools inspect <image>`). Update `WHISPER_IMAGE` in
  `docker.yml` and, if the response format changed, the notes at the top of
  `scripts/verify_whisper_server.py`.
- Models: put the new commit and checksums in `MODELS` in `scripts/fetch_model.py`. The Hugging
  Face API `https://huggingface.co/api/models/<repo>/tree/<commit>` lists the SHA-256 of large
  files as `lfs.oid`. For small files, download them and hash them yourself.

### Running the checks locally

`make verify-transcription` runs the local check outside Docker. It fetches the faster-whisper
tiny model into `~/.cache/parlarr-ci` (set `CI_MODELS` to use another directory), and the clip
comes from the macOS `say` command. When `WHISPER_URL` is set, it also checks that server:

```sh
python3 scripts/fetch_model.py ggml-tiny ~/.cache/parlarr-ci/ggml
whisper-server -m ~/.cache/parlarr-ci/ggml/ggml-tiny.bin --port 8080 \
    --inference-path /v1/audio/transcriptions &
make verify-transcription WHISPER_URL=http://127.0.0.1:8080
```

The same model directory runs the real local test:
`PARLARR_TEST_WHISPER_MODEL_DIR=~/.cache/parlarr-ci/faster-whisper-tiny uv run pytest tests/transcribe/test_local_real.py`.

## Job timeouts

Every job has `timeout-minutes` (`docs/design/04-testing.md` section 13 lists them). A job that
reaches its limit is cancelled, and the check goes red although no test failed. Keep every limit
at least about 25% above the job's recent maximum duration; when a job grows closer than that,
raise its limit in the same change that notices it.

Measured over the last 150 workflow runs (successful jobs on GitHub-hosted
`ubuntu-latest`, November 2026):

| Job | Median | Maximum | Limit |
|---|---|---|---|
| `test` (backend) | 23.9 min | 29.7 min | 50 min (was 30) |
| `test-postgres` | 8.6 min | 10.1 min | 20 min |
| `unit` (frontend) | 3.1 min | 3.6 min | 15 min |
| `screenshot-shard` (each of 4) | 8.4 to 10.6 min | 11.3 min | 30 min |
| `e2e` | 3.9 min | 4.1 min | 40 min |
| `docs-screenshots` | 4.0 min | 4.5 min | 40 min |
| `python-e2e` | 1.0 min | 1.3 min | 20 min |
| `build` (docker) | 4.2 min | 4.7 min | 45 min |
| `whisper-server` | 0.9 min | 1.3 min | 15 min |
| `multiarch` | 8.4 min | 11.0 min | 90 min |

Only the backend `test` job was inside the 25% margin: it was cancelled at 30 minutes on one pull
request with no failing test.

To measure again: `gh run list --limit 150 --json databaseId`, then
`gh run view <id> --json jobs` and compare each job's `startedAt` and `completedAt`.

## Required checks

The ruleset `protect-staging-and-main` requires these status checks on `staging` and `main`:
`lint`, `test`, `test-postgres`, `media-check` (workflow `backend`), `unit`, `screenshots`
(workflow `frontend`), and `build`, `trivy` (workflow `docker`). `docs/maintainers/releasing.md`
covers the extra release checks on `main`. `usage-test` (workflow `usage`: the usage collector's
type check, tests and deploy dry run, [Usage collector](usage.md)) runs on every pull request
without a `paths` filter, so it can be added to the required checks.

GitHub matches required checks by name only, so every job reports a check name that no other
workflow uses (`tests/ci/test_check_names.py` fails otherwise). A skipped namesake would otherwise
satisfy a required check while the real one fails. That is why the frontend lint job is
`frontend-lint` (add it to the required checks: the required `lint` is the backend job), the
release jobs are `release-lint` and `release-build`, and the e2e screenshot job is
`docs-screenshots`.

Decision for the real transcription checks:

- The local check is a step of `build`, so it is required from the start. It has to be: a
  broken local backend in the image must block the merge, and `build` already gates the image.
- `whisper-server` (workflow `docker`) becomes required too: add it to the status checks of
  `protect-staging-and-main` once the pull request that added these checks is on `staging`.
  Both checks are stable. The image is pinned by digest, the models by checksum, the clip is
  generated from fixed text, and only one robust word is asserted. In that pull request,
  `whisper-server` passed all 6 runs. The local check passed all 4 runs with the current clip;
  it failed once with the first clip (see above).
  `whisper-server` runs on every pull request, and `docker.yml` has no `paths` filter, so it
  always reports. Its only outside dependencies are ghcr.io (the image pull; `build` already
  pulls its base images from registries) and, on a cache miss, Hugging Face.
- If either check flakes, follow the flake policy (`docs/design/04-testing.md` section 15): open
  a `flaky` issue the same day. To quarantine, remove `whisper-server` from the required checks,
  or give the local step `continue-on-error: true` with a comment naming the issue. Do not add
  retries.
