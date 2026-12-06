import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_coverage.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_coverage", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def entry(percent: float, statements: int) -> dict[str, object]:
    return {"summary": {"percent_covered": percent, "num_statements": statements}}


def test_threshold_small_files_and_missing_files() -> None:
    check = load()
    report = {
        "files": {
            "backend/parlarr/good.py": entry(85.0, 200),
            "backend/parlarr/bad.py": entry(84.9, 200),
            "backend/parlarr/tiny.py": entry(0.0, 9),
        }
    }
    files = [*report["files"], "backend/parlarr/never.py"]
    assert check.failures(report, files) == [
        "backend/parlarr/bad.py: 84.9 % < 85 %",
        "backend/parlarr/never.py: not measured (never imported by a test?)",
    ]


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_main_checks_files_changed_since_the_merge_base(tmp_path: Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Test")
    package = tmp_path / "backend" / "parlarr"
    package.mkdir(parents=True)
    (package / "old.py").write_text("x = 1\n")
    git("add", ".")
    git("commit", "-q", "-m", "base")
    git("checkout", "-q", "-b", "feature")
    (package / "new.py").write_text("y = 2\n")
    (package / "db" / "migrations").mkdir(parents=True)
    (package / "db" / "migrations" / "rev.py").write_text("z = 3\n")
    (tmp_path / "README.md").write_text("not backend\n")
    git("add", ".")
    git("commit", "-q", "-m", "change")
    report = tmp_path / "coverage.json"
    report.write_text(json.dumps({"files": {"backend/parlarr/new.py": entry(10.0, 50)}}))
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--report", str(report), "--base", "main"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "backend/parlarr/new.py: 10.0 %" in result.stderr
    assert "rev.py" not in result.stderr  # migrations are exempt
    assert "1 changed backend file(s) checked, 1 below the threshold" in result.stdout
