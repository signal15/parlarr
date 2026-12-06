"""No workflow may cancel push runs (#98): a later staging push or a rerun of an older commit
would cancel the staging run in progress and leave the staging head without green checks."""

from pathlib import Path

import pytest

# PyYAML is installed with uvicorn[standard], a runtime dependency.
import yaml

WORKFLOWS = sorted((Path(__file__).resolve().parents[2] / ".github" / "workflows").glob("*.yml"))
ALLOWED = {False, "${{ github.event_name == 'pull_request' }}"}


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda p: p.name)
def test_only_pull_request_runs_are_cancelled(workflow: Path) -> None:
    doc = yaml.safe_load(workflow.read_text(encoding="utf-8"))
    blocks = [doc.get("concurrency")] + [job.get("concurrency") for job in doc["jobs"].values()]
    for block in blocks:
        if isinstance(block, dict):
            assert block.get("cancel-in-progress", False) in ALLOWED, block


def test_workflows_found() -> None:
    assert len(WORKFLOWS) >= 5
