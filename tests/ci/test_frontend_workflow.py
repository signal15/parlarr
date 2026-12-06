""".github/workflows/frontend.yml: screenshots merge (CI-SHOTS, #76), concurrency (#98)."""

from pathlib import Path

# PyYAML is installed with uvicorn[standard], a runtime dependency.
import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "frontend.yml"
JOBS = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]


def test_screenshots_merge_keeps_shard_artifacts() -> None:
    # Deleting the shard artifacts after a merge would make a "Re-run failed jobs" merge
    # see only the re-run shard and publish an incomplete `screenshots` artifact.
    (merge,) = [
        step
        for step in JOBS["screenshots"]["steps"]
        if step.get("uses", "").startswith("actions/upload-artifact/merge@")
    ]
    assert merge["with"]["name"] == "screenshots"
    assert merge["with"]["pattern"] == "screenshots-shard-*"
    assert not merge["with"].get("delete-merged", False)
    assert JOBS["screenshot-shard"]["strategy"]["matrix"]["shard"] == [1, 2, 3, 4]


def test_only_pull_request_runs_are_cancelled() -> None:
    """A later push must not cancel a staging run: its head would lose its checks (#98)."""
    assert yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["concurrency"] == {
        "group": "${{ github.workflow }}-${{ github.ref }}",
        "cancel-in-progress": "${{ github.event_name == 'pull_request' }}",
    }
