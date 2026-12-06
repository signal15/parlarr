from pathlib import Path

import pytest

from parlarr.core import config
from parlarr.core.config import load_bootstrap


def test_defaults() -> None:
    config = load_bootstrap({})
    assert config.port == 9797
    assert config.url_base == ""
    assert config.log_level == "info"
    assert config.config_dir == Path("/config")
    assert config.database_url == "sqlite+aiosqlite:////config/parlarr.db"
    assert config.logs_dir == Path("/config/logs")
    assert config.restore_dir == Path("/config/restore")


def test_values_are_read_and_normalised(tmp_path: Path) -> None:
    config = load_bootstrap(
        {
            "PARLARR_PORT": "8123",
            "PARLARR_URL_BASE": "parlarr/",
            "PARLARR_LOG_LEVEL": "DEBUG",
            "PARLARR_CONFIG_DIR": str(tmp_path),
            "PARLARR_DATABASE_URL": "postgres://u:p@db/parlarr",
        }
    )
    assert (config.port, config.url_base, config.log_level) == (8123, "/parlarr", "debug")
    assert config.database_url == "postgresql+asyncpg://u:p@db/parlarr"
    assert config.database_url != str(tmp_path)
    assert load_bootstrap({"PARLARR_URL_BASE": "/a/b/"}).url_base == "/a/b"
    assert load_bootstrap({"PARLARR_URL_BASE": "/"}).url_base == ""


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PARLARR_PORT", "0"),
        ("PARLARR_PORT", "70000"),
        ("PARLARR_PORT", "http"),
        ("PARLARR_URL_BASE", "/has space"),
        ("PARLARR_URL_BASE", "/a?b"),
        ("PARLARR_DATABASE_URL", "mysql://db/x"),
        ("PARLARR_DATABASE_URL", "parlarr.db"),
        ("PARLARR_LOG_LEVEL", "verbose"),
    ],
)
def test_bad_values_name_the_variable(name: str, value: str) -> None:
    with pytest.raises(ValueError, match=name):
        load_bootstrap({name: value})


def test_create_dirs(tmp_path: Path) -> None:
    config = load_bootstrap({"PARLARR_CONFIG_DIR": str(tmp_path / "cfg")})
    config.create_dirs()
    assert sorted(p.name for p in (tmp_path / "cfg").iterdir()) == [
        "backups",
        "cache",
        "logs",
        "models",
        "work",
    ]


@pytest.mark.parametrize(
    ("value", "off"),
    [(None, False), ("", False), ("true", False), ("false", True), (" OFF ", True), ("0", True)],
)
def test_anonymous_usage_variable_only_turns_the_ping_off(value: str | None, off: bool) -> None:
    env = {} if value is None else {"PARLARR_ANONYMOUS_USAGE": value}
    assert config.anonymous_usage_forced_off(env) is off


def test_usage_url_and_container_marker() -> None:
    assert config.usage_url({}) == "https://usage.parlarr.app/v1/ping"
    assert (
        config.usage_url({"PARLARR_USAGE_URL": "http://mock:1/v1/ping"}) == "http://mock:1/v1/ping"
    )
    assert config.in_official_image({}) is False
    assert config.in_official_image({"PARLARR_CONTAINER": "1"}) is True
