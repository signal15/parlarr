# Canonical commands. `make check` runs everything CI runs; area PRs add their targets to it.
RUN := uv run --locked

.PHONY: install lint format typecheck test media-check check

install:
	uv sync --locked

lint:
	$(RUN) ruff check .
	$(RUN) ruff format --check .

format:
	$(RUN) ruff format .
	$(RUN) ruff check --fix .

typecheck:
	$(RUN) mypy

test:
	$(RUN) pytest --cov --cov-report=term --cov-report=json

media-check:
	uv run --no-project python scripts/check_no_media.py

.PHONY: test-postgres
# PostgreSQL tests in a throwaway container (--rm) on a random local port; needs Docker.
PG_IMAGE := postgres:19@sha256:4ea94de574c17f0372722806c949757050fbb1cd7648410fe45d6bba275cc00e
test-postgres:
	@docker info >/dev/null 2>&1 || { echo "make test-postgres needs Docker: start Docker and retry"; exit 1; }
	@name=parlarr-test-pg-$$$$-$$(date +%s); \
	docker run -d --rm --name $$name -e POSTGRES_USER=parlarr -e POSTGRES_PASSWORD=parlarr \
		-e POSTGRES_DB=parlarr_test -p 127.0.0.1::5432 $(PG_IMAGE) >/dev/null || exit 1; \
	trap 'docker stop $$name >/dev/null 2>&1' EXIT; \
	tries=0; until docker exec $$name pg_isready -h 127.0.0.1 -U parlarr -q; do \
		tries=$$((tries + 1)); [ $$tries -lt 120 ] || { echo "PostgreSQL did not start"; exit 1; }; \
		sleep 0.5; done; \
	port=$$(docker port $$name 5432/tcp | head -n 1 | sed 's/.*://'); \
	PARLARR_TEST_POSTGRES_URL=postgresql+asyncpg://parlarr:parlarr@127.0.0.1:$$port/parlarr_test \
	PARLARR_REQUIRE=postgres $(RUN) --extra postgres pytest -m postgres -q

.PHONY: test-unit golden coverage-check
# Fast loop (04-testing.md section 16).
test-unit:
	$(RUN) pytest -m "not slow and not integration and not postgres and not e2e" -x -q

# Rewrite golden files from the current output (04-testing.md section 9), then list them.
golden:
	$(RUN) pytest --update-golden -m "not postgres and not e2e"
	git status --short tests/fixtures/golden

# Each backend file this branch adds or changes needs 85 % (reads coverage.json from `test`).
coverage-check:
	$(RUN) python scripts/check_coverage.py

check: lint typecheck test coverage-check media-check test-postgres

# Frontend (PR-04). `frontend/` holds the app and Vitest; `e2e/` is its own pnpm package with
# Playwright. The screen specs need Chromium once: pnpm --dir e2e exec playwright install chromium
.PHONY: frontend-install frontend-lint frontend-test frontend-screenshots types

frontend-install:
	pnpm --dir frontend install --frozen-lockfile
	pnpm --dir e2e install --frozen-lockfile

frontend-lint: frontend-install
	pnpm --dir frontend lint
	pnpm --dir frontend typecheck
	pnpm --dir e2e typecheck

frontend-test: frontend-install
	pnpm --dir frontend exec vitest run --coverage

frontend-screenshots: frontend-install
	pnpm --dir frontend build
	pnpm --dir e2e exec playwright test -c playwright.config.ts

# frontend/src/api/schema.d.ts from the backend's OpenAPI document (the same JSON that
# `parlarr openapi` prints: create_app().openapi(), indented by 2).
types:
	$(RUN) python -c "import json, sys; from parlarr.api.app import create_app; sys.stdout.write(json.dumps(create_app().openapi(), indent=2) + '\n')" > frontend/openapi.json
	pnpm --dir frontend gen:api

check: frontend-lint frontend-test frontend-screenshots

.PHONY: docker-smoke
# Build the image and run tests/docker against it (scripts/docker_smoke.sh, lesson 8, entrypoint),
# then delete the image. Needs Docker; not part of `check` (04-testing.md D-T11).
docker-smoke:
	@docker info >/dev/null 2>&1 || { echo "make docker-smoke needs Docker: start Docker and retry"; exit 1; }
	@tag=parlarr:smoke-$$$$-$$(date +%s); \
	trap 'docker image rm -f $$tag >/dev/null 2>&1' EXIT; \
	docker build -f docker/Dockerfile -t $$tag . || exit 1; \
	echo "image size: $$(docker save $$tag | gzip -1 | wc -c | tr -d ' ') bytes compressed (docker save | gzip -1), $$(docker run --rm --entrypoint du $$tag -sxb / | cut -f1) bytes unpacked"; \
	PARLARR_TEST_IMAGE=$$tag PARLARR_REQUIRE=docker $(RUN) pytest tests/docker -q

.PHONY: e2e screenshots
# Demo flows (PR-26, 04-testing.md section 12): Playwright against `parlarr demo` (which serves
# frontend/dist), then the pytest e2e tests of the demo itself. Needs Chromium once:
# pnpm --dir e2e exec playwright install chromium
e2e: frontend-install
	pnpm --dir frontend build
	pnpm --dir e2e exec playwright test -c flows.config.ts
	$(RUN) pytest -m e2e -q

# README and docs screenshots: the flows, then every main page into docs/screenshots/.
screenshots: frontend-install
	pnpm --dir frontend build
	node scripts/screenshots.ts

check: e2e

.PHONY: verify-transcription
# The real transcription checks of docker.yml (docs/maintainers/ci.md), outside Docker: the local
# backend with faster-whisper tiny, then whisper-server at WHISPER_URL when it is set. The clip
# comes from macOS `say`. Not part of `check`: it downloads about 80 MB once (checksum-verified)
# into CI_MODELS, and tests never download models.
CI_MODELS ?= $(HOME)/.cache/parlarr-ci
verify-transcription:
	uv run --no-project python scripts/fetch_model.py faster-whisper-tiny $(CI_MODELS)/faster-whisper-tiny
	$(RUN) --extra local-whisper python scripts/verify_whisper_server.py \
		--local-model $(CI_MODELS)/faster-whisper-tiny --expect bonjour
	@if [ -n "$(WHISPER_URL)" ]; then \
		$(RUN) python scripts/verify_whisper_server.py --url "$(WHISPER_URL)" --expect bonjour; fi

.PHONY: docs docs-serve docs-reference
# Documentation site (PR-28, docs/maintainers/docs-site.md): fail on stale generated files, then
# build strictly (any warning fails) into site/docs/ with Zensical, which reads mkdocs.yml.
docs:
	$(RUN) python scripts/gen_docs_reference.py --check
	$(RUN) python scripts/render_examples.py --check
	$(RUN) --group docs zensical build --strict

docs-serve:
	$(RUN) --group docs zensical serve

# Rewrite docs/reference/*.md and the README cost table after a settings, route or price change.
docs-reference:
	$(RUN) python scripts/gen_docs_reference.py

.PHONY: site site-serve site-dry-run
# The website https://parlarr.app (docs/maintainers/docs-site.md): the docs, then the landing page,
# the Unraid template, the headers and the 404 page around them in site/, then the checks that CI
# runs before a deploy. With CF_WEB_ANALYTICS_TOKEN set, every page gets the Web Analytics beacon.
# Wrangler is pinned to the version release.yml deploys with (pnpm dlx: nothing is installed).
WRANGLER := pnpm dlx wrangler@4.170.0
site: docs
	$(RUN) python scripts/build_site.py
	$(RUN) python scripts/check_site.py

# Serve site/ the way Cloudflare does (headers, 404 page, trailing slashes) on 127.0.0.1:8787.
site-serve: site
	$(WRANGLER) dev --ip 127.0.0.1 --port 8787

# Validate wrangler.jsonc against site/ offline, like docs.yml (no Cloudflare account needed).
site-dry-run: site
	$(WRANGLER) deploy --dry-run

check: site

.PHONY: usage-check
# Anonymous usage collector (usage/, docs/maintainers/usage.md), as the `usage-test` job of
# usage.yml runs it: type check, tests (one of them in workerd) and an offline deploy dry run.
usage-check:
	pnpm --dir usage install --frozen-lockfile
	pnpm --dir usage typecheck
	pnpm --dir usage test
	pnpm --dir usage dry-run

check: usage-check
