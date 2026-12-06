"""Settings section discovery: every module in ``parlarr.settings.sections`` that defines
``NAME``, ``TITLE``, ``TAB``, ``ORDER`` and ``MODEL`` is a section (no registry to edit)."""

import importlib
import pkgutil
from dataclasses import dataclass

from parlarr.core.models import CamelModel
from parlarr.settings import sections as _sections_pkg

# Settings tabs in UI order (01-architecture.md section 6.2); `connect` holds the connections API.
TABS = (
    "general",
    "languages",
    "media_management",
    "sources",
    "transcription",
    "translation",
    "transliteration",
    "output_style",
    "connect",
    "ui",
)


@dataclass(frozen=True)
class SectionInfo:
    name: str
    title: str
    tab: str
    order: int
    model: type[CamelModel]


def load_sections() -> dict[str, SectionInfo]:
    """Import every module in parlarr.settings.sections and read NAME, TITLE, TAB, ORDER,
    MODEL. Sorted by tab position, then ORDER, then name."""
    found: list[SectionInfo] = []
    for module_info in pkgutil.iter_modules(_sections_pkg.__path__):
        module = importlib.import_module(f"{_sections_pkg.__name__}.{module_info.name}")
        if not hasattr(module, "MODEL"):
            continue  # helper module shared by sections
        info = SectionInfo(module.NAME, module.TITLE, module.TAB, module.ORDER, module.MODEL)
        if info.tab not in TABS:
            raise ValueError(f"settings section {info.name!r} has unknown tab {info.tab!r}")
        found.append(info)
    found.sort(key=lambda s: (TABS.index(s.tab), s.order, s.name))
    names = [s.name for s in found]
    if len(set(names)) != len(names):
        raise ValueError(f"duplicate settings section names in {names}")
    return {s.name: s for s in found}
