"""Import layering (01-architecture.md section 1.1), checked by parsing every module with ast."""

import ast
from pathlib import Path

PACKAGE_ROOT = Path(__file__).parents[1] / "backend" / "parlarr"

LAYERS = {
    "": 0,  # parlarr/__init__.py: name and version
    "core": 0,
    "db": 1,
    "settings": 2,
    "sources": 3,
    "transcribe": 3,
    "translate": 3,
    "transliterate": 3,
    "renderer": 3,
    "integrations": 3,
    "jobs": 4,
    "pipeline": 5,
    "library": 6,
    "api": 7,
}
MAY_IMPORT_ANYTHING = {"parlarr.cli", "parlarr.demo", "parlarr.__main__"}
PURE = {"sources", "transcribe", "translate", "transliterate", "renderer"}
PURE_FORBIDDEN = ("parlarr.db", "parlarr.settings.service")


def module_name(path: Path, root: Path) -> str:
    parts = ["parlarr", *path.relative_to(root).with_suffix("").parts]
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def package_of(module: str) -> str:
    parts = module.split(".")
    return parts[1] if len(parts) > 1 and parts[1] in LAYERS else ""


def imported_modules(tree: ast.Module, module: str, is_package: bool) -> list[str]:
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative: resolve against the importing module's package
                base = module.split(".") if is_package else module.split(".")[:-1]
                base = base[: len(base) - node.level + 1]
                target = ".".join([*base, node.module] if node.module else base)
            else:
                target = node.module or ""
            found.append(target)
            if target == "parlarr":  # `from parlarr import settings` may import a package
                found += [f"parlarr.{alias.name}" for alias in node.names]
    return [name for name in found if name == "parlarr" or name.startswith("parlarr.")]


def violations(root: Path = PACKAGE_ROOT) -> list[str]:
    problems = []
    for path in sorted(root.rglob("*.py")):
        module = module_name(path, root)
        if module in MAY_IMPORT_ANYTHING:
            continue
        source = package_of(module)
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        for target in imported_modules(tree, module, path.name == "__init__.py"):
            if target in MAY_IMPORT_ANYTHING:
                problems.append(f"{module} imports {target}")
                continue
            dest = package_of(target)
            # The top-level module only holds APP_NAME and __version__: importable everywhere.
            if dest not in ("", source) and LAYERS[dest] >= LAYERS[source]:
                problems.append(f"{module} (layer {LAYERS[source]}) imports {target}")
            if source in PURE and target.startswith(PURE_FORBIDDEN):
                problems.append(f"{module} must stay pure but imports {target}")
    return problems


def test_tree_respects_the_layers() -> None:
    assert violations() == []


def test_planted_violations_are_caught(tmp_path: Path) -> None:
    root = tmp_path / "parlarr"
    files = {
        "__init__.py": "",
        "core/__init__.py": "",
        "core/fine.py": "from parlarr.core import redact\nimport parlarr\n",
        "core/upward.py": "from parlarr.api import app\n",
        "core/relative.py": "from ..settings import service\n",
        "db/__init__.py": "from . import base\nfrom .base import X\n",
        "sources/__init__.py": "",
        "sources/sideways.py": "import parlarr.translate.cost\n",
        "renderer/__init__.py": "",
        "renderer/impure.py": "from parlarr.db.session import session_scope\n",
        "renderer/sections.py": "from parlarr.settings.sections.output_style import X\n",
        "jobs/__init__.py": "",
        "jobs/cli_user.py": "from parlarr import cli\n",
        "api/__init__.py": "",
        "api/ok.py": "from parlarr import settings, core\nfrom parlarr.library import flags\n",
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    assert violations(root) == [
        "parlarr.core.relative (layer 0) imports parlarr.settings",
        "parlarr.core.upward (layer 0) imports parlarr.api",
        "parlarr.jobs.cli_user imports parlarr.cli",
        "parlarr.renderer.impure must stay pure but imports parlarr.db.session",
        "parlarr.sources.sideways (layer 3) imports parlarr.translate.cost",
    ]
