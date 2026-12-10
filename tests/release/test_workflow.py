""".github/workflows/release.yml: publishing gates, pinned actions, actionlint (D17, SEC-65)."""

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

# PyYAML is installed with uvicorn[standard], a runtime dependency.
import yaml

from tests.helpers import require

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
TEXT = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
DOC: dict[str, Any] = yaml.safe_load(TEXT)
JOBS: dict[str, Any] = DOC["jobs"]
# PyYAML reads the key `on` as the boolean True.
TRIGGERS: dict[str, Any] = DOC.get("on") or DOC[True]
_cliff = re.search(r"ghcr\.io/orhun/git-cliff/git-cliff:[\w.]+@sha256:[0-9a-f]{64}", TEXT)
assert _cliff is not None, "git-cliff must run from its image pinned by digest"
CLIFF_IMAGE = _cliff[0]


def test_actionlint_passes_on_every_workflow() -> None:
    """Runs in CI through the `release-lint` job of release.yml; locally needs the binary."""
    require("actionlint", shutil.which("actionlint") is not None, "actionlint is not installed")
    result = subprocess.run(
        ["actionlint", "-color=false"], cwd=ROOT, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_triggers_are_release_tags_main_and_manual_runs() -> None:
    assert TRIGGERS["push"]["tags"] == ["v*"]
    assert TRIGGERS["push"]["branches"] == ["main"]
    assert "workflow_dispatch" in TRIGGERS
    assert "pull_request_target" not in TRIGGERS
    assert "pull_request" in TRIGGERS  # lint and the dry run only


def test_actions_are_pinned_to_commit_shas_and_jobs_are_bounded() -> None:
    for name, job in JOBS.items():
        assert "timeout-minutes" in job, name
        for step in job["steps"]:
            if "uses" in step:
                assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", step["uses"]), step["uses"]
    assert re.search(r"@[0-9a-f]{40} # v\d+\.\d+", TEXT)


def test_runs_on_is_the_fork_safe_expression_in_every_job() -> None:
    for name, job in JOBS.items():
        assert (
            "github.event.pull_request.head.repo.full_name == github.repository" in job["runs-on"]
        )
        assert "vars.RUNS_ON" in job["runs-on"], name


def test_default_permissions_are_read_only() -> None:
    assert DOC["permissions"] == {"contents": "read"}
    assert JOBS["publish"]["permissions"] == {"contents": "read", "packages": "write"}
    assert JOBS["release"]["permissions"] == {"contents": "write"}
    assert JOBS["site"]["permissions"] == {"contents": "read"}
    for name in ("release-lint", "release-build"):
        assert "permissions" not in JOBS[name]


# The jobs that run in the publish environment, and the only secrets each may read: the image jobs
# use their own GITHUB_TOKEN; the website (#93) and usage collector (#96) deploys use the Cloudflare
# secrets.
PUBLISH_ENVIRONMENT_SECRETS = {
    "publish": {"GITHUB_TOKEN"},
    "release": {"GITHUB_TOKEN"},
    "site": {"CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"},
    "usage": {"CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID", "USAGE_STATS_PASSWORD"},
}


def test_only_the_publishing_jobs_use_the_publish_environment() -> None:
    for name, job in JOBS.items():
        uses_environment = job.get("environment") == "publish"
        assert uses_environment == (name in PUBLISH_ENVIRONMENT_SECRETS), name
        job_text = yaml.safe_dump(job)
        secrets = set(re.findall(r"secrets\.(\w+)", job_text))
        assert secrets == PUBLISH_ENVIRONMENT_SECRETS.get(name, set()), name
    assert "env" not in DOC
    assert all("env" not in job for job in JOBS.values())


def test_images_go_to_ghcr_only() -> None:
    """Owner decision 2026-12-01 (brief D17, issue #209): no Docker Hub login, tag or job."""
    assert set(JOBS) == {"release-lint", "release-build", "publish", "release", "site", "usage"}
    assert not re.search(r"(?i)docker ?hub|dockerhub|hub\.docker", TEXT)
    logins = [s for s in JOBS["publish"]["steps"] if "login-action" in s.get("uses", "")]
    assert [s["with"] for s in logins] == [
        {
            "registry": "ghcr.io",
            "username": "${{ github.actor }}",
            "password": "${{ secrets.GITHUB_TOKEN }}",
        }
    ]


def test_publishing_is_gated_on_publish_enabled() -> None:
    assert JOBS["publish"]["if"] == (
        "github.event_name != 'pull_request' && vars.PUBLISH_ENABLED == 'true'"
    )
    # Fail closed: the release needs `publish`, so GitHub skips it when `publish` is skipped
    # (PUBLISH_ENABLED unset) or fails. A status function such as always() would undo that.
    release = JOBS["release"]
    assert release["needs"] == "publish"
    assert release["if"] == "startsWith(github.ref, 'refs/tags/v')"


def test_dry_run_builds_both_architectures_and_pushes_nothing() -> None:
    build = JOBS["release-build"]
    assert build["if"] == "github.event_name == 'pull_request' || vars.PUBLISH_ENABLED != 'true'"
    assert "environment" not in build
    text = yaml.safe_dump(build)
    assert "linux/amd64,linux/arm64" in text
    assert "type=cacheonly" in text
    for forbidden in ("--push", "docker login", "login-action", "secrets.", "gh release"):
        assert forbidden not in text


def test_image_is_pushed_to_ghcr_for_two_architectures_with_attestations() -> None:
    (push,) = [s for s in JOBS["publish"]["steps"] if "--push" in s.get("run", "")]
    run = push["run"]
    assert "--platform linux/amd64,linux/arm64" in run
    assert "--sbom=true" in run
    assert "--provenance=mode=max" in run
    meta = next(s for s in JOBS["publish"]["steps"] if s.get("id") == "meta")["run"]
    assert 'args="$args -t ghcr.io/${GITHUB_REPOSITORY,,}:${tag}"' in meta


def test_index_annotations_link_the_repository_description_licence_and_vendor() -> None:
    """GHCR reads these from the image index that provenance turns the push into (issue #98);
    the vendor names the copyright holder on the index and the image (issue #109)."""
    (push,) = [s for s in JOBS["publish"]["steps"] if "--push" in s.get("run", "")]
    run = push["run"]
    source = "https://github.com/$GITHUB_REPOSITORY"
    assert f'--annotation "index:org.opencontainers.image.source={source}"' in run
    assert '--annotation "index:org.opencontainers.image.description=$DESCRIPTION"' in run
    assert '--annotation "index:org.opencontainers.image.licenses=AGPL-3.0-or-later"' in run
    assert '--annotation "index:org.opencontainers.image.vendor=Snow Automation, LLC"' in run
    assert push["env"]["DESCRIPTION"] == "${{ steps.meta.outputs.description }}"
    dockerfile = (ROOT / "docker" / "Dockerfile").read_text(encoding="utf-8")
    assert 'org.opencontainers.image.licenses="AGPL-3.0-or-later"' in dockerfile
    assert 'org.opencontainers.image.vendor="Snow Automation, LLC"' in dockerfile


def _bash4() -> str | None:
    """A bash new enough for ${VAR,,} (macOS ships 3.2 as /bin/bash), or None."""
    bash = shutil.which("bash")
    if bash is None:
        return None
    major = subprocess.run(
        [bash, "-c", "echo ${BASH_VERSINFO[0]}"], capture_output=True, text=True, check=False
    ).stdout.strip()
    return bash if major.isdigit() and int(major) >= 4 else None


def _run_meta_step(tmp_path: Path, stub: str) -> tuple[subprocess.CompletedProcess[str], str]:
    """Run the "Compute image tags" script as GitHub does (bash -e), with python3 wrapped.

    ``stub`` is shell code that runs before the real python3; it sees the arguments as $1 (the
    script path) and $2 (the release_meta.py command).
    """
    bash = _bash4()
    require("bash", bash is not None, "bash 4 or newer is not installed")
    assert bash is not None
    real = shutil.which("python3")
    assert real is not None
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    wrapper = bin_dir / "python3"
    wrapper.write_text(f'#!/bin/sh\n{stub}\nexec "{real}" "$@"\n', encoding="utf-8")
    wrapper.chmod(0o755)
    output = tmp_path / "github_output"
    output.touch()
    version = subprocess.run(
        [real, "scripts/release_meta.py", "app-version"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "REF": f"refs/tags/v{version}",
        "GITHUB_REPOSITORY": "Signal15/Parlarr",
        "GITHUB_OUTPUT": str(output),
    }
    meta = next(s for s in JOBS["publish"]["steps"] if s.get("id") == "meta")
    result = subprocess.run(
        [bash, "-e", "-c", meta["run"]],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return result, output.read_text(encoding="utf-8")


def test_compute_image_tags_writes_the_tag_arguments(tmp_path: Path) -> None:
    result, output = _run_meta_step(tmp_path, ":")
    assert result.returncode == 0, result.stderr
    tag_args = next(line for line in output.splitlines() if line.startswith("tag-args="))
    targets = tag_args.removeprefix("tag-args=").split()
    assert set(targets[0::2]) == {"-t"}
    assert "ghcr.io/signal15/parlarr:latest" in targets[1::2]
    assert all(t.startswith("ghcr.io/signal15/parlarr:") for t in targets[1::2])
    assert "\nversion=" in output
    assert "\ndescription=" in output


@pytest.mark.parametrize("command", ["check-version", "tags", "app-version", "short-description"])
def test_compute_image_tags_stops_when_release_meta_fails(tmp_path: Path, command: str) -> None:
    """bash -e ignores a failing $(...) in a for-loop word list; each call has its own line."""
    stub = f'if [ "$2" = {command} ]; then echo "release_meta: boom" >&2; exit 1; fi'
    result, output = _run_meta_step(tmp_path, stub)
    assert result.returncode != 0
    assert "boom" in result.stderr
    assert output == ""


@pytest.mark.parametrize("command", ["tags", "app-version", "short-description"])
def test_compute_image_tags_stops_when_release_meta_prints_nothing(
    tmp_path: Path, command: str
) -> None:
    result, output = _run_meta_step(tmp_path, f'if [ "$2" = {command} ]; then exit 0; fi')
    assert result.returncode != 0
    assert "printed no image tags" in result.stdout
    assert output == ""


def test_version_is_checked_against_the_tag_before_anything_is_pushed() -> None:
    steps = JOBS["publish"]["steps"]
    check = next(i for i, s in enumerate(steps) if "check-version" in s.get("run", ""))
    push = next(i for i, s in enumerate(steps) if "--push" in s.get("run", ""))
    assert check < push


def test_release_runs_for_every_tag_and_marks_pre_releases() -> None:
    assert "contains(github.ref, '-')" not in JOBS["release"]["if"]  # pre-releases are released
    create = next(s for s in JOBS["release"]["steps"] if "gh release create" in s.get("run", ""))
    assert "--verify-tag" in create["run"]
    assert "--prerelease" in create["run"]
    cliff = next(s for s in JOBS["release"]["steps"] if CLIFF_IMAGE in s.get("run", ""))
    assert "--config cliff.toml --latest" in cliff["run"]
    assert JOBS["release"]["steps"][0]["with"]["fetch-depth"] == 0


def test_only_first_party_actions_receive_tokens() -> None:
    """D19: only GitHub and Docker actions run in the image jobs; only `gh release create` gets
    contents: write.

    The website job adds uv's and pnpm's setup actions; it deploys with the locked wrangler, not
    through an action. The usage collector deploy runs pnpm's setup action and Cloudflare's
    wrangler-action; its Cloudflare token reaches only the secrets check and wrangler-action,
    never pnpm."""
    extra = {
        "site": {"astral-sh/setup-uv", "pnpm/action-setup"},
        "usage": {"pnpm/action-setup", "cloudflare/wrangler-action"},
    }
    for name, job in JOBS.items():
        for step in job["steps"]:
            uses = step.get("uses", "")
            allowed = uses.split("/")[0] in {"", "actions", "docker"}
            allowed = allowed or uses.split("@")[0] in extra.get(name, set())
            assert allowed, f"{name}: {uses}"
    release = JOBS["release"]["steps"]
    holders = [s for s in release if "GITHUB_TOKEN" in str(s) or "GH_TOKEN" in str(s)]
    assert [s.get("name") for s in holders] == ["Create the GitHub Release"]
    usage = JOBS["usage"]["steps"]
    holders = [s for s in usage if "CLOUDFLARE_API_TOKEN" in str(s)]
    assert [s.get("name") for s in holders] == [
        "Check the Cloudflare secrets",
        "Deploy the usage collector",
    ]
    assert "cloudflare/wrangler-action@" in holders[1]["uses"]


def test_usage_collector_deploys_only_from_main_and_tags_when_publishing_is_enabled() -> None:
    job = JOBS["usage"]
    assert job["if"] == (
        "github.event_name == 'push' && (github.ref == 'refs/heads/main' || "
        "startsWith(github.ref, 'refs/tags/v')) && vars.PUBLISH_ENABLED == 'true'"
    )
    assert job["needs"] == "release-lint"
    assert job["permissions"] == {"contents": "read"}
    assert job["concurrency"] == {"group": "usage-deploy", "cancel-in-progress": False}
    check, *rest = job["steps"]
    assert check["id"] == "cloudflare"
    # Every step after the check is skipped when the Cloudflare secrets are missing.
    assert all(s["if"] == "steps.cloudflare.outputs.deploy == 'true'" for s in rest)
    deploy = rest[-1]["with"]
    assert deploy["workingDirectory"] == "usage"
    assert deploy["secrets"] == "${{ steps.cloudflare.outputs.worker-secrets }}"
    assert "wranglerVersion" not in deploy  # the locked wrangler of usage/pnpm-lock.yaml


_TOKEN = {"CLOUDFLARE_API_TOKEN": "tok-123"}
_ACCOUNT = {"CLOUDFLARE_ACCOUNT_ID": "acc-456"}
_PASSWORD = {"USAGE_STATS_PASSWORD": "pw-789"}


@pytest.mark.parametrize(
    ("secrets", "expected"),
    [
        ({}, "deploy=false\n"),
        (_TOKEN, "deploy=false\n"),
        (_ACCOUNT | _PASSWORD, "deploy=false\n"),
        (_TOKEN | _ACCOUNT, "deploy=true\n"),
        (_TOKEN | _ACCOUNT | _PASSWORD, "deploy=true\nworker-secrets=USAGE_STATS_PASSWORD\n"),
    ],
)
def test_usage_collector_secrets_check(
    tmp_path: Path, secrets: dict[str, str], expected: str
) -> None:
    """Missing Cloudflare secrets skip the deploy with a warning instead of failing the job; the
    stats password is uploaded only when it is set (wrangler-action fails on an empty value)."""
    bash = shutil.which("bash")
    assert bash is not None
    output = tmp_path / "github_output"
    output.touch()
    names = ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID", "USAGE_STATS_PASSWORD")
    env = {k: v for k, v in os.environ.items() if k not in names}
    env |= {name: secrets.get(name, "") for name in names} | {"GITHUB_OUTPUT": str(output)}
    check = JOBS["usage"]["steps"][0]
    result = subprocess.run(
        [bash, "-e", "-c", check["run"]], env=env, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    assert output.read_text(encoding="utf-8") == expected
    warned = result.stdout.startswith("::warning::")
    assert warned == (expected == "deploy=false\n")
    for value in secrets.values():
        assert value not in result.stdout + result.stderr


def test_untrusted_values_never_reach_run_scripts_through_expressions() -> None:
    for name, job in JOBS.items():
        for step in job["steps"]:
            for match in re.findall(r"\$\{\{[^}]*\}\}", step.get("run", "")):
                pytest.fail(f"{name}: expression {match} inside a run script; use env")


def test_cliff_config_is_valid_and_groups_conventional_commits() -> None:
    import tomllib

    config = tomllib.loads((ROOT / "cliff.toml").read_text(encoding="utf-8"))
    assert config["git"]["conventional_commits"] is True
    groups = {p.get("group") for p in config["git"]["commit_parsers"]}
    assert {"Features", "Fixes"} <= groups


def _git(repo: Path, *args: str) -> None:
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(repo),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)


def _squash_merge(repo: Path, message: str) -> None:
    """One squash-merged pull request on staging: a single commit titled after the PR."""
    _git(repo, "commit", "--allow-empty", "-m", message)


def _promote_and_tag(repo: Path, tag: str) -> None:
    """The documented promotion: fast-forward main to the tested staging commit, then tag it."""
    _git(repo, "branch", "-f", "main", "staging")
    _git(repo, "tag", "-a", tag, "-m", f"Parlarr {tag}", "main")


def test_cliff_notes_list_each_pull_request_of_the_release_grouped_by_type(
    tmp_path: Path,
) -> None:
    """docs/maintainers/releasing.md promotion shape: squash PRs on staging, main fast-forwarded."""
    docker_ok = shutil.which("docker") is not None and (
        subprocess.run(["docker", "info"], capture_output=True, check=False).returncode == 0
    )
    binary = shutil.which("git-cliff")
    require(
        "git-cliff", binary is not None or docker_ok, "neither git-cliff nor Docker is available"
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "staging")
    _squash_merge(repo, "chore: initialize repository")
    _squash_merge(repo, "feat: add library scan (#3)\n\n* feat: first pass\n* fix typo")
    _squash_merge(repo, "ci: add lint job (#4)")
    _promote_and_tag(repo, "v0.1.0")
    _squash_merge(repo, "feat: add review editor (#7)\n\n* first draft\n* address review")
    _squash_merge(repo, "Update README")
    _squash_merge(repo, "docs: explain the setup wizard (#8)")
    _squash_merge(repo, "fix!: rename the media root setting (#9)")
    _squash_merge(repo, "test: cover the editor (#10)")
    _promote_and_tag(repo, "v0.2.0")
    _git(repo, "checkout", "-q", "--detach", "v0.2.0")  # what the tag-triggered checkout does
    shutil.copy(ROOT / "cliff.toml", repo / "cliff.toml")

    args = ["--config", "cliff.toml", "--latest", "--strip", "header"]
    if binary is not None:
        command = [binary, *args]
    else:
        command = ["docker", "run", "--rm", "-v", f"{repo}:/app", CLIFF_IMAGE, *args]
    result = subprocess.run(command, cwd=repo, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    notes = result.stdout

    assert notes.lstrip().startswith("## 0.2.0")
    assert "### Features\n\n- add review editor (#7)" in notes
    assert "### Documentation\n\n- explain the setup wizard (#8)" in notes
    assert "- **BREAKING** rename the media root setting (#9)" in notes
    # Earlier releases, squash bodies, unconventional titles and skipped types stay out.
    for absent in ("library scan", "first draft", "Update README", "lint job", "cover the editor"):
        assert absent not in notes, absent


def test_header_does_not_claim_the_gates_protect_the_package() -> None:
    # GitHub cannot scope packages: write to a branch, so the environment and the tag ruleset
    # gate only this workflow's jobs; the header must say so instead of overclaiming.
    assert "no other branch or tag can publish" not in TEXT
    assert "cannot limit" in TEXT and "per repository" in TEXT


# --- the website job (issue #93) ---------------------------------------------------------------

SITE = JOBS["site"]
READY = "steps.cloudflare.outputs.ready == 'true'"


def test_site_is_deployed_only_from_main_and_tags_with_publish_enabled() -> None:
    assert SITE["if"] == (
        "github.event_name == 'push' && (github.ref == 'refs/heads/main' || "
        "startsWith(github.ref, 'refs/tags/v')) && vars.PUBLISH_ENABLED == 'true'"
    )
    assert SITE["environment"] == "publish"
    assert SITE["needs"] == "release-lint"


def test_site_job_warns_and_deploys_nothing_without_the_cloudflare_secrets() -> None:
    first, *rest = SITE["steps"]
    assert first["id"] == "cloudflare"
    assert "::warning::" in first["run"] and "ready=false" in first["run"]
    assert set(first["env"]) == {"CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"}
    *build_and_deploy, indexnow = rest
    for step in build_and_deploy:
        assert step.get("if") == READY, step.get("name") or step.get("uses")
    # Issue #56: IndexNow only after a deploy from main, never from a v* tag.
    assert indexnow["if"] == READY + " && github.ref == 'refs/heads/main'"
    assert indexnow["run"] == "python3 scripts/indexnow.py"


def test_secrets_check_sets_ready_only_with_both_secrets(tmp_path: Path) -> None:
    script = SITE["steps"][0]["run"]
    for token, account, ready in (("t", "a", "true"), ("", "a", "false"), ("t", "", "false")):
        out = tmp_path / "out"
        out.write_text("")
        env = {"CLOUDFLARE_API_TOKEN": token, "CLOUDFLARE_ACCOUNT_ID": account}
        result = subprocess.run(
            ["bash", "-e", "-c", script],
            env={**env, "GITHUB_OUTPUT": str(out), "PATH": os.environ["PATH"]},
            capture_output=True,
            text=True,
            check=True,
        )
        assert out.read_text() == f"ready={ready}\n"
        assert ("::warning::" in result.stdout) == (ready == "false")


def test_site_job_builds_and_checks_the_site_exactly_as_docs_yml() -> None:
    docs = yaml.safe_load((WORKFLOWS / "docs.yml").read_text(encoding="utf-8"))
    docs_runs = [s["run"] for s in docs["jobs"]["docs-build"]["steps"] if "run" in s]
    build = [run for run in docs_runs if "wrangler" not in run]  # the dry run stays in docs.yml
    site_runs = [s["run"] for s in SITE["steps"] if "run" in s]
    assert [run for run in site_runs if run in build] == build
    assert build[-1] == "uv run --locked python scripts/check_site.py"


def test_site_job_passes_the_web_analytics_variable_to_the_build_and_the_check() -> None:
    steps = [s for s in SITE["steps"] if "scripts/build_site.py" in s.get("run", "")]
    steps += [s for s in SITE["steps"] if "scripts/check_site.py" in s.get("run", "")]
    assert len(steps) == 2
    for step in steps:
        assert step["env"] == {"CF_WEB_ANALYTICS_TOKEN": "${{ vars.CF_WEB_ANALYTICS_TOKEN }}"}


def test_cloudflare_secrets_reach_only_the_www_script_and_wrangler() -> None:
    holders = [s for s in SITE["steps"] if "secrets." in yaml.safe_dump(s)]
    assert [s.get("id") or s.get("run") or s["uses"].split("@")[0] for s in holders] == [
        "cloudflare",
        "python3 scripts/cf_www_redirect.py",
        LOCKED_WRANGLER_DEPLOY,
    ]


LOCKED_WRANGLER_INSTALL = "pnpm --dir usage install --frozen-lockfile"
LOCKED_WRANGLER_DEPLOY = "usage/node_modules/.bin/wrangler deploy"


def test_site_is_deployed_with_the_locked_wrangler_and_only_the_deploy_gets_the_token() -> None:
    """Issue #130: wrangler comes from usage/pnpm-lock.yaml, installed in a step without secrets;
    only the deploy step runs it with the Cloudflare token and account ID."""
    runs = [s.get("run") for s in SITE["steps"]]
    install = SITE["steps"][runs.index(LOCKED_WRANGLER_INSTALL)]
    deploy = SITE["steps"][runs.index(LOCKED_WRANGLER_DEPLOY)]
    # The install runs right before the deploy; only the IndexNow step (issue #56) follows it.
    assert runs.index(LOCKED_WRANGLER_INSTALL) == runs.index(LOCKED_WRANGLER_DEPLOY) - 1
    assert runs[runs.index(LOCKED_WRANGLER_DEPLOY) + 1 :] == ["python3 scripts/indexnow.py"]
    assert "env" not in install and "secrets." not in yaml.safe_dump(install)
    assert deploy["run"] == LOCKED_WRANGLER_DEPLOY  # from the root: the site's wrangler.jsonc
    assert "uses" not in deploy and "working-directory" not in deploy
    assert deploy["env"] == {
        "CLOUDFLARE_API_TOKEN": "${{ secrets.CLOUDFLARE_API_TOKEN }}",
        "CLOUDFLARE_ACCOUNT_ID": "${{ secrets.CLOUDFLARE_ACCOUNT_ID }}",
    }
    assert not any("wrangler-action" in s.get("uses", "") for s in SITE["steps"])
    # pnpm at the version of the usage collector deploy and usage.yml.
    pnpm = [s["with"] for job in (SITE, JOBS["usage"]) for s in job["steps"] if "pnpm/" in str(s)]
    assert len(pnpm) == 2 and pnpm[0] == pnpm[1]
    usage_yml = (WORKFLOWS / "usage.yml").read_text(encoding="utf-8")
    assert f"PNPM_VERSION: {pnpm[0]['version']}\n" in usage_yml
    www = [s["run"] for s in SITE["steps"] if "cf_www_redirect" in s.get("run", "")]
    assert www == ["python3 scripts/cf_www_redirect.py"]  # no --dry-run: it applies the redirect


def test_site_job_restores_no_uv_cache() -> None:
    uv = [s for s in SITE["steps"] if s.get("uses", "").startswith("astral-sh/setup-uv@")]
    assert [s["with"] for s in uv] == [{"enable-cache": False}]


def test_image_builds_pin_binfmt_and_buildkit_by_digest() -> None:
    """Issue #130: every QEMU setup runs the binfmt image pinned by digest with no image cache,
    every buildx setup the BuildKit image pinned by digest, with the same pins in every job."""
    binfmt: set[str] = set()
    buildkit: set[str] = set()
    jobs: set[str] = set()
    pinned = r"[\w.-]+@sha256:[0-9a-f]{64}"
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for name, job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].items():
            for step in job.get("steps", []):
                uses, args = step.get("uses", ""), step.get("with", {})
                if uses.startswith("docker/setup-qemu-action@"):
                    jobs.add(f"{path.stem}/{name}")
                    assert args["cache-image"] is False, name
                    assert re.fullmatch(rf"docker\.io/tonistiigi/binfmt:{pinned}", args["image"])
                    binfmt.add(args["image"])
                if uses.startswith("docker/setup-buildx-action@"):
                    jobs.add(f"{path.stem}/{name}")
                    assert re.fullmatch(rf"image=moby/buildkit:{pinned}", args["driver-opts"])
                    buildkit.add(args["driver-opts"])
    assert jobs == {"docker/multiarch", "release/release-build", "release/publish"}
    assert len(binfmt) == 1 and len(buildkit) == 1, (binfmt, buildkit)


def test_runner_docs_say_a_public_repository_uses_only_github_hosted_runners() -> None:
    """Issue #130: a fork pull request can rewrite runs-on, so the fork fallback is no boundary."""
    workflows = [p.read_text(encoding="utf-8") for p in WORKFLOWS.glob("*.yml")]
    docs = [
        (ROOT / "docs" / name).read_text(encoding="utf-8")
        for name in (
            "maintainers/releasing.md",
            "design/00-brief.md",
            "design/04-testing.md",
            "design/05-review-checklists.md",
        )
    ]
    for text in workflows + docs:
        flat = " ".join(text.replace("#", " ").split())
        assert "forks always" not in flat and '"self-hosted"' not in flat
        assert text in docs or "a fork pull request can rewrite runs-on" in flat
    for text in docs:
        flat = " ".join(text.split()).lower()
        assert "while the repository is public, use only github-hosted runners" in flat
        assert "a fork pull request can rewrite `runs-on`" in flat
