""".github/workflows/docker.yml builds and scans but never publishes (brief D17)."""

import re
from pathlib import Path

# PyYAML is installed with uvicorn[standard], a runtime dependency.
import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "docker.yml"
TEXT = WORKFLOW.read_text(encoding="utf-8")
JOBS = yaml.safe_load(TEXT)["jobs"]


def test_docker_workflow_never_publishes() -> None:
    for forbidden in ("--push", "push: true", "docker/login-action", "secrets.", "packages: write"):
        assert forbidden not in TEXT
    assert not any(
        "docker push" in step.get("run", "") for job in JOBS.values() for step in job["steps"]
    )


def test_docker_workflow_pins_actions_and_bounds_jobs() -> None:
    for job in JOBS.values():
        assert "timeout-minutes" in job
        assert (
            "github.event.pull_request.head.repo.full_name == github.repository" in job["runs-on"]
        )
        for step in job["steps"]:
            if "uses" in step:
                assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", step["uses"]), step["uses"]


def test_trivy_fails_on_fixable_high_and_critical() -> None:
    (scan,) = [s for s in JOBS["trivy"]["steps"] if "trivy-action" in s.get("uses", "")]
    assert scan["with"]["severity"] == "CRITICAL,HIGH"
    assert scan["with"]["ignore-unfixed"] is True
    assert scan["with"]["exit-code"] == "1"
