# Contributing to Parlarr

Thank you for helping. Bug reports, ideas, interface translations and pull requests are all
welcome. Please follow the [code of conduct](CODE_OF_CONDUCT.md), and report security problems
privately as described in [SECURITY.md](SECURITY.md), not in a public issue.

## Reporting a bug or asking for a feature

Use the issue forms on GitHub. For a bug, include the Parlarr version (System → Status), how you
run it (Docker, Unraid, …), what you did, what happened and the relevant lines from System → Logs.
Logs never contain API keys, but check them for paths or titles you would rather not share.

## Development setup

You need [uv](https://docs.astral.sh/uv/) for Python (it installs Python 3.14 from
`.python-version`), Node 24 (`.node-version`; fnm or nvm pick it up) with pnpm for the frontend,
and ffmpeg. Homebrew's ffmpeg lacks libass, so the tests that render subtitles skip on a Mac; CI
and the Docker image have it.

```sh
uv sync --all-extras          # backend, dev tools and every optional extra
make frontend-install         # frontend and Playwright dependencies (pnpm)
pnpm --dir frontend build     # the backend serves frontend/dist on its own port
PARLARR_CONFIG_DIR=~/.parlarr-dev uv run parlarr serve --port 9797
```

Then open `http://127.0.0.1:9797` and run the setup wizard. Rebuild the frontend after changing
it; the Vitest and Playwright suites (`make frontend-test`, `make frontend-screenshots`) cover
the UI.

`make check` runs everything CI runs: ruff, mypy, the backend tests with coverage, the
copyright check, the PostgreSQL tests (needs Docker), the frontend lint and tests, the screen
tests and the documentation build. Run it before every push. While you work, run single files,
for example `uv run pytest tests/core/test_http.py -q`. `CLAUDE.md` lists all commands and the
repository layout.

## How the project works

- **Design documents.** `docs/design/00-brief.md` holds the binding decisions; `spec.md`,
  `01-architecture.md` to `05-review-checklists.md` describe what to build and how. If your change
  disagrees with them, say so in the pull request.
- **Branches.** Create `feature/<issue number>-<short-name>` from `staging` and open the pull
  request against `staging`. `main` is the release branch. Pull requests are squash-merged.
  Update your branch with `git merge origin/staging`; never force-push a branch under review.
- **Commits** use a conventional prefix and the issue number, for example
  `fix: keep the API key out of access logs (#123)`.
- **Tests** come with every change, at the layer users reach: an HTTP endpoint, the CLI or the
  UI, not only a helper. Every new route needs a test that it rejects requests without the API
  key. Each backend file you change needs 85 % coverage (`make coverage-check`).
- **Keep it lean.** Prefer the standard library and the dependencies already in the project. A
  new package, Docker image or GitHub Action must be well respected and actively maintained (an
  established maintainer, broad adoption, a release in the last 12 months, not archived, no
  unpatched advisories, a licence compatible with AGPL-3.0); list it with that evidence in the
  pull request. Actions are pinned to full commit SHAs.
- **Interface text** is translated with i18next: every visible string is a key in
  `frontend/src/i18n/en/*.json`. A new settings or connection field needs its keys in
  `settings.json` or `connections.json`, and its English `.help` must match the field's
  description word for word; a new scheduled task needs `tasks.names.<name>` in `system.json`.
  `tests/api/test_settings_catalogue.py` checks this and prints the keys to add. New languages
  are welcome as new folders next to `en`.

## No copyrighted media

Never commit films, episodes, audio, posters, frames or subtitle text taken from a film or series:
not in code, tests, fixtures, documentation or screenshots. Test data is synthetic (ffmpeg test
patterns, invented titles and dialogue). `scripts/check_no_media.py` (run by `make check` and CI)
rejects video and audio files everywhere, subtitle files outside `tests/fixtures/` and
`docs/examples/`, and images outside the folders meant for them.

One narrow exception, on the website, its docs pages and the README: frames from works that are
verifiably in the public domain or licensed for commercial reuse and adaptation (CC0 or CC BY;
CC BY-SA only if the frame itself is released under CC BY-SA) may go in `website/img/frames/`,
the only place they are stored (the docs pages and the README show them from there). Record each
one in `website/img/frames/CREDITS.md` (title, author, year, licence and its URL, source page,
file URL, segment start and end, changes) and credit it next to the image wherever it is shown
(title, author, licence linked to its deed, source page, "subtitles added by Parlarr"). Such a
frame may show the subtitles Parlarr burned into it, and its alt text may quote them. Those
works' titles and authors appear only in their credits, captions, alt text and that rights file.
The check above fails on a frame without a complete entry and on an entry that names a missing
file. Everything else stays: no other copyrighted media, posters or frames, no subtitle files
from films or series, and no film-derived text anywhere else.

## Documentation

- `README.md` is the main user guide. Most pages of the documentation site include sections of
  it, so edit the README, not the page (see `docs/maintainers/docs-site.md`).
- After changing a settings section, an API route or response model, or the price table, run
  `make docs-reference` and commit the regenerated `docs/reference/*.md` and README cost table.
  CI fails when they are out of date.
- `make docs` builds the site strictly; `make docs-serve` previews it with live reload.
- Screenshots are regenerated with `make screenshots` (demo instance, invented data).

## Pull requests

Fill in the pull request template: what and why, the tests you ran with their results, decisions
you made, and new dependencies. Keep pull requests focused; several small ones are easier to
review than one large one. A maintainer reviews and merges.

## Licence

Parlarr is licensed under the GNU Affero General Public License v3.0 or later
(AGPL-3.0-or-later). By contributing, you agree that your contribution is licensed under the same
terms, including the section 7 additional permission in the licence section of the
[README](README.md#licence).
