import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from parlarr.settings import registry, sections
from parlarr.settings.sections.general import GeneralSettings
from parlarr.settings.sections.ui import UiSettings


def test_discovers_general_and_ui() -> None:
    found = registry.load_sections()
    assert found["general"].model is GeneralSettings
    assert found["ui"].model is UiSettings
    assert (found["general"].tab, found["general"].order, found["general"].title) == (
        "general",
        10,
        "General",
    )
    tabs = [registry.TABS.index(info.tab) for info in found.values()]
    assert tabs == sorted(tabs)


@pytest.fixture
def extra_section(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    """A second directory on the sections package path, like a module another PR adds."""
    monkeypatch.setattr(sections, "__path__", [*sections.__path__, str(tmp_path)])
    yield tmp_path
    for name in [m for m in sys.modules if m.startswith("parlarr.settings.sections.zz_")]:
        del sys.modules[name]


def test_new_module_needs_no_registry_edit(extra_section: Path) -> None:
    (extra_section / "zz_extra.py").write_text(
        "from parlarr.core.models import CamelModel\n"
        "NAME, TITLE, TAB, ORDER = 'zz_extra', 'Extra', 'translation', 99\n"
        "class ExtraSettings(CamelModel):\n    enabled: bool = True\n"
        "MODEL = ExtraSettings\n"
    )
    (extra_section / "zz_helpers.py").write_text("SHARED = 1\n")  # no MODEL: not a section
    found = registry.load_sections()
    assert found["zz_extra"].title == "Extra"
    assert "zz_helpers" not in found


def test_unknown_tab_is_rejected(extra_section: Path) -> None:
    (extra_section / "zz_bad.py").write_text(
        "from parlarr.core.models import CamelModel\n"
        "NAME, TITLE, TAB, ORDER = 'zz_bad', 'Bad', 'nowhere', 1\n"
        "MODEL = CamelModel\n"
    )
    with pytest.raises(ValueError, match="unknown tab"):
        registry.load_sections()


def test_general_validates_proxies_and_origins() -> None:
    GeneralSettings(trusted_proxies=["10.0.0.0/8", "172.18.0.2"], cors_allowed_origins=[])
    with pytest.raises(ValueError, match="does not appear to be an IPv4 or IPv6 network"):
        GeneralSettings(trusted_proxies=["not-an-ip"])
    with pytest.raises(ValueError, match="is not an origin"):
        GeneralSettings(cors_allowed_origins=["https://example.com/path"])
    GeneralSettings(cors_allowed_origins=["https://example.com", "http://nas:8080"])
