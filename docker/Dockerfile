# syntax=docker/dockerfile:1
# Parlarr image (brief D16, spec sections 2 and 12). Build from the repository root:
#   docker build -f docker/Dockerfile -t parlarr .
#
# There is no :cuda variant: GPU transcription needs cuBLAS and cuDNN, which this image does not
# include. For GPU transcription, point Parlarr at a whisper-server or an OpenAI-compatible
# endpoint on a GPU host instead.
#
# Stages: frontend (Vite build) -> python-deps (uv, all extras) -> runtime (Debian ffmpeg with
# libass, Noto fonts, tesseract). The repository layout is kept under /app (backend/parlarr next
# to frontend/dist), which is where parlarr.api.spa looks for the web interface.

ARG PYTHON_IMAGE=python:3.14-slim-trixie@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604
ARG NODE_IMAGE=node:24.14.1-trixie-slim@sha256:9707cd4542f400df5078df04f9652a272429112f15202d22b5b8bdd148df494f
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.10@sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f

FROM ${UV_IMAGE} AS uv

# --- Frontend: platform independent output, so it always builds natively. -----------------
FROM --platform=$BUILDPLATFORM ${NODE_IMAGE} AS frontend
# Same pnpm as .github/workflows/frontend.yml; npx runs it without a global install.
ARG PNPM_VERSION=12.15.0
ENV PNPM="npx --yes pnpm@${PNPM_VERSION}"
WORKDIR /src/frontend
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
COPY frontend/patches ./patches
RUN $PNPM install --frozen-lockfile
# index.html and the app shell import the logo and favicons from ../assets/brand.
COPY assets/brand /src/assets/brand
COPY frontend ./
RUN $PNPM build

# --- Python environment: runtime dependencies and every extra, no dev group. ----------------
FROM ${PYTHON_IMAGE} AS python-deps
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-dev --all-extras --no-install-project
COPY backend ./backend
# An editable install keeps the package at /app/backend/parlarr (see the header).
RUN uv sync --frozen --no-dev --all-extras \
    && python -m compileall -q /app/backend

# --- Runtime ---------------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS runtime
ARG VERSION=dev
ARG REVISION=unknown
ARG CREATED=unknown
LABEL org.opencontainers.image.title="Parlarr" \
      org.opencontainers.image.description="Self-hosted *arr-style app that generates colour-coded language-learning subtitles." \
      org.opencontainers.image.source="https://github.com/signal15/parlarr" \
      org.opencontainers.image.licenses="AGPL-3.0-or-later" \
      org.opencontainers.image.vendor="Snow Automation, LLC" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.created="${CREATED}"

# ffmpeg: Debian's build has libass (spec lesson 8). fonts-noto-core covers Latin, Cyrillic,
# Greek, Naskh Arabic, Hebrew, Thai and the Indic scripts; fonts-noto-cjk covers Chinese,
# Japanese and Korean. Tesseract data for the commonly learnt languages (OCR is optional).
# `apt-get upgrade` picks up Debian security fixes published after the pinned base image, and
# pip is removed: the app uses /app/.venv, and pip's vendored libraries only add CVEs.
RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends \
        ffmpeg \
        fonts-noto-core \
        fonts-noto-cjk \
        tesseract-ocr \
        tesseract-ocr-eng tesseract-ocr-fra tesseract-ocr-spa tesseract-ocr-deu \
        tesseract-ocr-ita tesseract-ocr-por tesseract-ocr-nld tesseract-ocr-rus \
        tesseract-ocr-jpn tesseract-ocr-chi-sim tesseract-ocr-chi-tra tesseract-ocr-kor \
        tesseract-ocr-ara tesseract-ocr-heb tesseract-ocr-tha tesseract-ocr-hin \
        tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall -q -y pip

COPY --from=python-deps /app /app
COPY --from=frontend /src/frontend/dist /app/frontend/dist
COPY docker/healthcheck.py /app/docker/healthcheck.py
COPY --chmod=0755 docker/entrypoint.sh /usr/local/bin/parlarr-entrypoint

# PARLARR_CONTAINER=1 marks the official image: the anonymous usage ping reports "docker": true.
ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/config/models \
    PUID=1000 \
    PGID=1000 \
    UMASK=022 \
    TZ=Etc/UTC \
    PARLARR_CONTAINER=1
WORKDIR /app
VOLUME /config
EXPOSE 9797
# The container starts as root only so the entrypoint can fix /config ownership; it then drops
# to PUID:PGID with setpriv before Parlarr starts.
ENTRYPOINT ["parlarr-entrypoint"]
CMD ["parlarr", "serve"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --start-interval=2s --retries=3 \
    CMD ["/app/.venv/bin/python", "/app/docker/healthcheck.py"]
