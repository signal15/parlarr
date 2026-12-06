# Releasing Parlarr

This page is for maintainers. It explains how publishing is protected, how to set it up once, and
how to cut a release. The workflow is `.github/workflows/release.yml` (brief D17). It also deploys
the website <https://parlarr.app>; [the website page](docs-site.md) covers its hosting, the
Cloudflare token and the rollback.

`release.yml` pushes and releases nothing without the owner's go-ahead: its publishing steps are
off until the setup below is complete and the repository variable `PUBLISH_ENABLED` is `true`.
These gates cover `release.yml` only; they cannot stop another workflow from pushing the image
(see [Who can publish](#who-can-publish)).

## What the workflow does

| Trigger | Result |
|---|---|
| tag `vX.Y.Z` | multi-arch image (linux/amd64, linux/arm64) to GHCR (`ghcr.io/signal15/parlarr`) with tags `latest`, `X.Y.Z`, `X.Y`; SBOM and provenance attestations; image index annotations (source repository, description, licence) that GHCR shows; GitHub Release with a git-cliff changelog |
| tag `vX.Y.Z-rc.1` (any tag with a `-`) | the same image build with only its own tag (`latest` and `X.Y` do not move), GitHub Release marked as pre-release |
| push to `main` | the image tagged `develop` |
| manual run (Actions, "Run workflow") | on `main` the same as a push to `main`; with `PUBLISH_ENABLED` unset a dry run on any branch |
| push to `main` or tag `v*` | also the website: job `site` builds and checks it as `docs.yml` does, sets up the `www` redirect and deploys it to Cloudflare Workers ([website](docs-site.md)); a manual run never deploys it |

On pushes to `main` and `v*` tags the `usage` job also deploys the anonymous usage collector at
`usage.parlarr.app` to Cloudflare Workers, when the Cloudflare secrets are set (see
[Usage collector](usage.md)).

With `PUBLISH_ENABLED` unset the workflow does a dry run: it builds both architectures and skips
every push, release and deploy step. Pull requests that change the release files get the same dry run.
GHCR is the only registry (owner decision of 2026-12-01, brief D17): public GHCR images pull
without a login, so Docker Hub would add nothing but a second place to keep in sync. One tag
serves both architectures; Docker picks the right one. There is no CUDA image: GPU transcription needs
cuBLAS and cuDNN, which the image does not include.

The tag list comes from `scripts/release_meta.py`, which `tests/release/` tests:

```sh
python3 scripts/release_meta.py tags refs/tags/v1.2.3     # latest, 1.2.3, 1.2
python3 scripts/release_meta.py tags refs/heads/main      # develop
```

## One-time setup

Publishing is safe only when **both** protections below exist. If you cannot create both, leave
`PUBLISH_ENABLED` unset (fail closed).

GitHub offers environments with deployment branch and tag policies, and tag rulesets, only on
public repositories, or on private repositories under a GitHub Pro, Team or Enterprise plan. On
GitHub Free with a private repository neither exists: keep publishing off until the repository is
public or the plan allows both.

### 1. The `publish` environment

1. Settings, Environments, New environment: `publish`.
2. Deployment branches and tags, Selected branches and tags: add the branch rule `main` and the
   tag rule `v*`. Remove "No restriction".
3. Optional extra hardening: Required reviewers (one maintainer other than the person who tags).
   Reviewers never replace step 2 or the tag ruleset below.

The image needs no secret: the `publish` job pushes to GHCR with its own `GITHUB_TOKEN`, which
the workflow grants `packages: write` in that job only. The environment holds only Cloudflare
secrets: `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID`, which the website
([website](docs-site.md#one-time-setup-for-the-deploy)) and the
[usage collector](usage.md#secrets-and-setup) share, and the collector's optional
`USAGE_STATS_PASSWORD`. Without the first two the `site` and `usage` jobs warn and deploy
nothing, and the image and the release are not affected. The environment's branch and tag
rules are what keep the `publish` and `release` jobs to `main` and `v*` tags. They do not protect
the package itself: see [Who can publish](#who-can-publish).

### 2. The `v*` tag ruleset

GitHub checks only the ref name against the environment policy, not whether the tagged commit is
on `main`. Anyone who can push a branch could push a `v*` tag at a commit whose `release.yml` was
changed. The ruleset prevents that.

Settings, Rules, Rulesets, New tag ruleset:

- Target: tags, matching `v*`.
- Rules: Restrict creations, Restrict updates, Restrict deletions.
- Bypass list: the Maintain and Admin roles.

### 3. Let maintainers fast-forward `main`

A release moves `main` forward to a `staging` commit that CI has already tested (see "Cutting a
release"). Pull requests into `main` are not used: the repository allows only squash merges, so a
release pull request would put one squash commit on `main`. The release notes would then show that
single commit instead of the pull requests it contains, and the next release pull request would
conflict, because `main` and `staging` would share no history.

The ruleset `protect-staging-and-main` requires a pull request on both branches and has no bypass,
so it blocks the fast-forward push. Change it once:

1. Settings, Rules, Rulesets, `protect-staging-and-main`: remove the rule "Require a pull request
   before merging". Keep "Restrict deletions", "Block force pushes" and "Require status checks to
   pass", with no bypass, on both branches.
2. New branch ruleset `staging-pull-requests`: target `staging`; rule "Require a pull request
   before merging" with only the Squash merge method; no bypass.
3. New branch ruleset `main-pull-requests`: target `main`; rule "Require a pull request before
   merging"; bypass list: the Maintain and Admin roles (Always allow).

4. New branch ruleset `main-release-checks`: target `main` only; rule "Require status checks to
   pass" with the checks `multiarch` (workflow `docker`: the linux/amd64 + linux/arm64 build),
   `e2e` and `python-e2e` (workflow `e2e`); no bypass. Do not add `multiarch` to `staging`: it runs
   only on pushes, never on pull requests, so a pull request into `staging` would wait for it
   forever. The `staging` push runs it on the same commit, and GitHub reads status checks per
   commit, so the fast-forward of `main` waits until it is green. `e2e` and `python-e2e` do run
   on pull requests, so they may also be required on `staging` (add them to the status checks of
   `protect-staging-and-main`), as `docs/design/04-testing.md` section 13 suggests. Add `e2e` and
   `python-e2e` only once `.github/workflows/e2e.yml` exists on `staging`: a required check that
   never reports blocks every push to `main`.

Maintainers can then push `main` directly, but only as a fast-forward (force pushes stay blocked)
and only to a commit whose required checks have passed (the CI of the `staging` push, including
both architectures and the end-to-end tests). Nobody else can push `main` at all.

### 4. Turn publishing on

Settings, Secrets and variables, Actions, Variables: add `PUBLISH_ENABLED` = `true`. Remove it (or
set anything else) to stop `release.yml` from publishing immediately. The image and the release
need nothing else: no registry account, token or secret. The website also needs the Cloudflare
secrets above.

### 5. Make the GHCR package public, once

The first push creates the package `parlarr` under the owner's account (Your profile, Packages,
or the Packages list on the repository page). A new package is private, so users could not pull
it. Open the package, Package settings, Danger Zone, Change visibility: **Public**. This cannot
be undone: a public package can never be made private again. Do it after the first push of
`develop` (or the first release), then check from a machine that is not logged in to GHCR:

```sh
docker logout ghcr.io
docker pull ghcr.io/signal15/parlarr:develop
```

The image index annotations link the package to this repository and give it its description
(the `org.opencontainers.image.description` label of `docker/Dockerfile`, at most 100
characters; `scripts/release_meta.py short-description` checks it).

### 6. Optional: the usage collector

To deploy the anonymous usage collector, add `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID` and,
for the statistics page, `USAGE_STATS_PASSWORD` (at least 20 characters) to the `publish`
environment. Without the first two the `usage` job warns and deploys nothing. Details, limits and
rollback: [Usage collector](usage.md).

### Who can publish

The environment, the tag ruleset and `PUBLISH_ENABLED` keep the publishing jobs of `release.yml`
to `main` and `v*` tags. They do not protect the package. GitHub cannot limit a `GITHUB_TOKEN`
with `packages: write` to a branch, and GHCR grants GitHub Actions access per repository, not per
branch. So any workflow on any branch of this repository can ask for `packages: write` and push
`ghcr.io/signal15/parlarr:latest`, without `PUBLISH_ENABLED`, the environment or a tag. That
includes pull requests opened from a branch of this repository; only pull requests from forks get
a read-only token.

The image is therefore only as trustworthy as the people with write access to the repository:

- Grant the Write role (or higher) only to people you trust to publish the image. Outside
  contributors work from forks.
- Optional hardening, where GitHub offers push rulesets for this repository: Settings, Rules,
  Rulesets, New push ruleset; rule "Restrict file paths" with the path `.github/workflows/**`;
  bypass list: the Maintain and Admin roles. People with the Write role can then no longer push a
  workflow change on any branch, so they cannot add a workflow that pushes the image.

### Runners

The repository variable `RUNS_ON` chooses the runner of the jobs as a JSON runner label; unset,
jobs run on GitHub-hosted `ubuntu-latest`. While the repository is public, use only GitHub-hosted
runners: a fork pull request can rewrite `runs-on` and reach any runner registered for the
repository. The release jobs need Docker with buildx.

The image jobs (`multiarch` in `docker.yml`, `release-build` and `publish` in `release.yml`) pin
the binfmt image of `docker/setup-qemu-action` and the BuildKit image of
`docker/setup-buildx-action` as `<tag>@sha256:<digest>`. To update them, read the digest of the
new tag's image index with `docker buildx imagetools inspect docker.io/tonistiigi/binfmt:<tag>`
or `docker buildx imagetools inspect moby/buildkit:<tag>` and change the tag and the digest in
all three jobs; `tests/release/test_workflow.py` checks that they match.

## Cutting a release

`main` only ever fast-forwards to a tested `staging` commit, so it keeps the `staging` history:
one squash commit per pull request. git-cliff builds the release notes from those commits
(`cliff.toml`; `tests/release/test_workflow.py` checks this shape).

1. On `staging`, set `__version__` in `backend/parlarr/__init__.py` to the new version through a
   normal pull request (`chore: release 1.2.3 (#issue)`). The in-app update check compares
   `__version__` with the newest GitHub Release, so the tag and the version must match. The
   workflow fails before pushing anything when they differ.
2. Wait until CI on that `staging` commit is green. Optional dry run: with `PUBLISH_ENABLED`
   unset, run the workflow manually on `staging` and check that the `release-build` job builds both
   architectures.
3. Fast-forward `main` to exactly that commit and tag it (only maintainers can, see the
   rulesets):

   ```sh
   git fetch origin
   sha=$(git rev-parse origin/staging)    # the commit CI tested; check it is the version bump
   git push origin "$sha:main"            # rejected unless it is a fast-forward with green checks
   git tag -a v1.2.3 -m "Parlarr 1.2.3" "$sha"
   git push origin v1.2.3
   ```

4. Watch the `release` workflow. When it is green:
   - the GitHub Release `Parlarr v1.2.3` exists with the changelog (one entry per pull request,
     grouped by type);
   - the GHCR package shows `latest`, `1.2.3` and `1.2`.

### Pre-releases

A release candidate uses the same steps with a SemVer pre-release suffix in both places:
`__version__ = "1.2.3-rc.1"` and the tag `v1.2.3-rc.1`. It publishes only the image tag
`1.2.3-rc.1` (`latest` and `1.2` do not move) and marks the GitHub Release as a pre-release. For
the final release, set `__version__` to `1.2.3` in a new pull request and repeat the steps with
the tag `v1.2.3`.

## Verifying the images

```sh
docker buildx imagetools inspect ghcr.io/signal15/parlarr:1.2.3        # both platforms listed
docker buildx imagetools inspect ghcr.io/signal15/parlarr:1.2.3 \
  --format '{{ json .SBOM }}'                                           # SBOM attestation
docker buildx imagetools inspect ghcr.io/signal15/parlarr:1.2.3 \
  --format '{{ json .Provenance }}'                                     # provenance attestation
docker run --rm -p 9797:9797 -v parlarr-test:/config ghcr.io/signal15/parlarr:1.2.3
```

Open the UI, then check System, Status shows `1.2.3` and "Updates" reports no newer release. The
tags `latest`, `1.2` and `1.2.3` must have the same digest.

## If something goes wrong

- A push to `main` that is rejected: the commit is not a fast-forward of `main` or its required
  checks have not passed yet. Wait for CI on `staging`, or fix `staging`, and push again.
- A tag that failed before pushing (version mismatch): fix the cause, delete the tag
  (administrators bypass the ruleset) and tag again. A tag pushed while `PUBLISH_ENABLED` was
  unset only ran the dry run: set the variable, delete the tag and tag again.
- A `publish` job that fails at the GHCR login or push with "denied" or "permission_denied":
  the repository has no write access to the package. Open the package, Package settings, Manage
  Actions access, and give this repository the Write role, then "Re-run failed jobs".
- `docker pull` asks users to log in, or reports "denied": the package is still private. Make
  it public (One-time setup, step 5).
- A failed `release` job after `publish` succeeded: the images are pushed but there is no GitHub
  Release. Fix the cause and choose "Re-run failed jobs"; `publish` is not repeated.
- A `usage` job that warns "the usage collector was not deployed": the Cloudflare secrets are
  missing (step 6). A failed or bad collector deploy: [Usage collector](usage.md#rollback-and-shutdown).
- A bad image: publish a fixed patch release. Do not move an `X.Y.Z` tag; `latest` and `X.Y`
  follow the next release automatically.
- A bad website deploy: roll the Worker back with `wrangler rollback`
  ([website](docs-site.md#deploys-and-rollback)), then fix `main`.
- A `site` job that warns "CLOUDFLARE_API_TOKEN or CLOUDFLARE_ACCOUNT_ID is not set": add both
  secrets to the `publish` environment and choose "Re-run jobs".

## Unraid

- `docker/unraid/parlarr.xml` is the Community Applications template. The website publishes it
  and its icon (`https://parlarr.app/unraid/parlarr.xml` and
  `https://parlarr.app/unraid/parlarr-icon-512.png`), and its `TemplateURL` and `Icon` point
  there, so they work while the repository is private. Submit the template to the Community
  Applications maintainers after the first release. When the image
  gains an environment variable, volume or port, update the template; `tests/release/` fails if
  they drift apart.
