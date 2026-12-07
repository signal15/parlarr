from collections.abc import AsyncIterator

import anyio
import pytest
import sqlalchemy as sa
from pydantic import SecretStr

from parlarr.core import events, redact
from parlarr.core.errors import NotFound, ValidationFailed
from parlarr.core.models import CamelModel
from parlarr.db import migrate, session
from parlarr.db.models.core import SettingsRow
from parlarr.settings import registry, service
from parlarr.settings.registry import SectionInfo
from parlarr.settings.sections.general import GeneralSettings
from parlarr.settings.sections.translation import TranslationSettings
from parlarr.settings.sections.ui import UiSettings
from tests.helpers import Golden

pytestmark = pytest.mark.anyio


class SecretSettings(CamelModel):
    url: str = "http://localhost"
    token: SecretStr | None = None


SECRET = SectionInfo("secretive", "Secretive", "translation", 50, SecretSettings)


@pytest.fixture
async def db(db_url: str) -> AsyncIterator[None]:
    engine = session.init_engine(db_url)
    await migrate.upgrade_to_head(engine)
    yield
    await session.dispose_engine()


def sections() -> dict[str, SectionInfo]:
    return {**registry.load_sections(), "secretive": SECRET}


async def test_defaults_without_rows(db: None) -> None:
    svc = await service.init(sections())
    assert service.get_service() is svc
    assert await svc.get(GeneralSettings) == GeneralSettings()
    assert svc.get_cached(UiSettings).theme == "dark"
    with pytest.raises(NotFound):
        await svc.get_by_name("nope")


async def test_put_stores_registers_secret_and_publishes(db: None) -> None:
    svc = await service.init(sections())
    subscription = events.bus.subscribe([events.EventType.SETTINGS_UPDATED])
    try:
        saved = await svc.put("secretive", {"url": "http://nas", "token": "tok-abcdef-123"})
        assert isinstance(saved, SecretSettings)
        assert redact.redact("value tok-abcdef-123") == "value ***"
        with anyio.fail_after(2):
            event = await anext(aiter(subscription))
        assert isinstance(event, events.Event)
        assert event.data == {"section": "secretive"}
    finally:
        subscription.close()
    async with session.session_scope() as s:
        row = await s.get(SettingsRow, "secretive")
        assert row is not None
        assert row.data == {"url": "http://nas", "token": "tok-abcdef-123"}
    # Reload from the database: values survive, omitted secret keeps, "" clears.
    svc = await service.init(sections())
    loaded = await svc.get(SecretSettings)
    assert loaded.token is not None
    assert loaded.token.get_secret_value() == "tok-abcdef-123"
    kept = await svc.put("secretive", {"url": "http://NAS:80/"})  # same origin: secret stays
    assert isinstance(kept, SecretSettings)
    assert kept.token == loaded.token
    with pytest.raises(ValidationFailed):  # another origin: the secret must be entered again
        await svc.put("secretive", {"url": "http://other"})
    moved = await svc.put("secretive", {"url": "http://other", "token": "tok-abcdef-123"})
    assert isinstance(moved, SecretSettings)
    assert moved.url == "http://other"
    cleared = await svc.put("secretive", {"url": "http://other", "token": ""})
    assert isinstance(cleared, SecretSettings)
    assert cleared.token is None
    assert cleared.url == "http://other"


async def test_saved_translation_model_survives_a_new_default(db: None) -> None:
    """Saved sections are stored in full, so an install that saved Sonnet keeps it after the
    default moved to Haiku (#35); only installs without a saved row get the new default."""
    svc = await service.init(sections())
    assert svc.get_cached(TranslationSettings).models.translation.model == "claude-haiku-5-5"
    async with session.session_scope() as s:
        s.add(
            SettingsRow(
                section="translation",
                data={
                    "models": {
                        "translation": {"provider": "anthropic", "model": "claude-sonnet-5-5"}
                    }
                },
            )
        )
    svc = await service.init(sections())
    assert svc.get_cached(TranslationSettings).models.translation.model == "claude-sonnet-5-5"


async def test_invalid_stored_row_falls_back_to_defaults(
    db: None, caplog: pytest.LogCaptureFixture
) -> None:
    async with session.session_scope() as s:
        s.add(SettingsRow(section="ui", data={"theme": "neon", "secretish": "do-not-log"}))
        s.add(SettingsRow(section="general", data={"instance_name": "Den", "gone_field": 1}))
    svc = await service.init(sections())
    assert svc.get_cached(UiSettings) == UiSettings()
    assert svc.get_cached(GeneralSettings).instance_name == "Den"  # extra fields are ignored
    assert "theme" in caplog.text
    assert "neon" not in caplog.text
    async with session.session_scope() as s:
        assert (await s.scalar(sa.select(SettingsRow.data).where(SettingsRow.section == "ui")))[
            "theme"
        ] == "neon"  # untouched until the next save


def test_schema_has_ui_hints_and_secret_marks() -> None:
    schema = service.settings_schema(sections())
    assert schema["tabs"][0] == "general"
    assert "connect" in schema["tabs"]
    by_name = {s["name"]: s for s in schema["sections"]}
    general = by_name["general"]["schema"]
    assert (general["x-section"], general["x-tab"], general["x-order"], general["x-title"]) == (
        "general",
        "general",
        10,
        "General",
    )
    assert "instanceName" in general["properties"]
    assert general["properties"]["trustedProxies"]["x-widget"] == "string-list"
    token = by_name["secretive"]["schema"]["properties"]["token"]
    assert token["x-secret"] is True
    assert "x-secret" not in by_name["secretive"]["schema"]["properties"]["url"]


@pytest.fixture
def only_core_sections() -> dict[str, SectionInfo]:
    found = registry.load_sections()
    return {name: found[name] for name in ("general", "ui")}


def test_markdown_reference_golden(
    only_core_sections: dict[str, SectionInfo], golden: Golden
) -> None:
    """Golden of the PR-03 sections only, so sections added by other PRs do not churn it."""
    golden.check(service.render_markdown(only_core_sections), "settings/reference_core.md")


def test_markdown_marks_secrets() -> None:
    text = service.render_markdown({"secretive": SECRET})
    assert "| `token` | string or null | `(secret)` |" in text


def test_markdown_lists_nested_fields_under_dotted_names() -> None:
    """The docs configuration reference (PR-28) must list every field, nested ones included."""
    found = registry.load_sections()
    text = service.render_markdown({n: found[n] for n in ("transcription", "output_style")})
    assert "| `remote` | object |" in text
    assert '| `remote.baseUrl` | string | `""` |' in text
    assert "| `remote.apiKey` | string or null | `(secret)` |" in text  # secrets inside models
    assert "| `remote.sharedPathMappings[].local` | string |" in text  # list items
    assert '| `layout` | "inline", "column", "both" |' in text  # enum behind a $ref


def test_markdown_lists_fields_of_optional_models() -> None:
    found = registry.load_sections()
    text = service.render_markdown({"translation": found["translation"]})
    assert "| `models.fusion` | object or null |" in text
    assert "| `models.fusion.provider` |" in text


def test_markdown_shows_default_factory_defaults() -> None:
    """Pydantic leaves ``default_factory`` defaults out of the JSON schema; the reference takes
    them from a default instance instead (review of PR-28)."""
    found = registry.load_sections()
    text = service.render_markdown(found)
    assert "| `retryDelaysS` | list of integer | `[60, 300, 1800]` |" in text
    assert '| `models.translation.model` | string | `"claude-haiku-5-5"` |' in text
    assert "| `models.translation` | object | fields below |" in text
    assert "| `models.fusion.model` | string | `-` |" in text  # optional model, null by default
