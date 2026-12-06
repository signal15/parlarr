"""Check names are unique across .github/workflows/*.yml (PR #104 review round 4).

GitHub matches required status checks by name only, so two jobs with the same check name in
different workflows (one skipped, one real) can make a required check look satisfied.
"""

from collections import defaultdict
from pathlib import Path

# PyYAML is installed with uvicorn[standard], a runtime dependency.
import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def check_names(workflows: Path) -> dict[str, list[str]]:
    """Map each check name (the job `name`, or its id when unset) to the jobs that report it."""
    names: dict[str, list[str]] = defaultdict(list)
    for path in sorted(workflows.glob("*.yml")):
        jobs = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]
        for job_id, job in jobs.items():
            names[str(job.get("name", job_id))].append(f"{path.name}:{job_id}")
    return names


def test_check_names_are_unique_across_workflows() -> None:
    dupes = {name: jobs for name, jobs in check_names(WORKFLOWS).items() if len(jobs) > 1}
    assert not dupes, f"jobs share a check name: {dupes}"


def test_duplicate_check_name_is_detected(tmp_path: Path) -> None:
    (tmp_path / "a.yml").write_text("jobs:\n  screenshots: {}\n", encoding="utf-8")
    (tmp_path / "b.yml").write_text("jobs:\n  other:\n    name: screenshots\n", encoding="utf-8")
    assert check_names(tmp_path)["screenshots"] == ["a.yml:screenshots", "b.yml:other"]
