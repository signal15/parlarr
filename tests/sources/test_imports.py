"""Acceptance 5 (docs/design/01-architecture.md section 1.1): ``parlarr.sources`` is pure; it
never imports the database or the settings service, only section models from settings."""

import ast
from pathlib import Path

import parlarr.sources

FORBIDDEN = ("parlarr.db", "parlarr.settings.service", "parlarr.settings.registry")
SAME_LAYER = ("transcribe", "translate", "transliterate", "renderer", "integrations")


def imported_modules(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def test_sources_never_imports_db_or_settings_service() -> None:
    package = Path(parlarr.sources.__file__).parent
    modules = sorted(package.glob("*.py"))
    assert len(modules) >= 10
    for module in modules:
        for name in imported_modules(module):
            assert not name.startswith(FORBIDDEN), f"{module.name} imports {name}"
            if name.startswith("parlarr.settings"):
                assert name.startswith("parlarr.settings.sections"), f"{module.name} imports {name}"
            parts = name.split(".")
            assert not (parts[0] == "parlarr" and len(parts) > 1 and parts[1] in SAME_LAYER), name
            assert not (
                parts[0] == "parlarr"
                and len(parts) > 1
                and parts[1] in ("jobs", "pipeline", "library", "api")
            ), name
