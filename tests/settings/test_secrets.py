import pytest
from pydantic import BaseModel, SecretStr, ValidationError

from parlarr.core.errors import ValidationFailed
from parlarr.core.models import CamelModel
from parlarr.settings import secrets


class Provider(CamelModel):
    name: str = "p"
    api_key: SecretStr | None = None


class Section(CamelModel):
    base_url: str = "http://localhost"
    token: SecretStr | None = None
    timeout_s: int = 30
    provider: Provider = Provider()
    providers: list[Provider] = []  # noqa: RUF012  # pydantic copies mutable defaults


def stored() -> Section:
    return Section(
        token=SecretStr("tok-123456"),
        provider=Provider(api_key=SecretStr("nested-key")),
        providers=[Provider(name="a", api_key=SecretStr("list-key"))],
    )


def test_mask_hides_every_secret_and_reports_set() -> None:
    masked = secrets.mask(stored())
    assert masked["token"] is None
    assert masked["tokenSet"] is True
    assert masked["provider"] == {"name": "p", "apiKey": None, "apiKeySet": True}
    assert masked["providers"] == [{"name": "a", "apiKey": None, "apiKeySet": True}]
    assert masked["baseUrl"] == "http://localhost"
    assert "tok-123456" not in str(masked)
    empty = secrets.mask(Section())
    assert (empty["token"], empty["tokenSet"]) == (None, False)


def test_merge_keeps_clears_and_replaces() -> None:
    old = stored()
    kept = secrets.merge({"baseUrl": "HTTP://LOCALHOST:80/v1", "token": None}, old)
    assert kept.base_url == "HTTP://LOCALHOST:80/v1"  # same scheme, host and port
    assert kept.token is not None
    assert kept.token.get_secret_value() == "tok-123456"
    omitted = secrets.merge({"timeoutS": 5}, old)
    assert omitted.token == old.token
    assert omitted.timeout_s == 5
    cleared = secrets.merge({"token": ""}, old)
    assert cleared.token is None
    replaced = secrets.merge({"token": "new-token"}, old)
    assert replaced.token is not None
    assert replaced.token.get_secret_value() == "new-token"


def test_put_replaces_non_secret_fields() -> None:
    """An omitted non-secret field takes its default; only secrets are merged."""
    old = stored().model_copy(update={"timeout_s": 99})
    merged = secrets.merge({"provider": {"name": "x"}}, old)
    assert merged.timeout_s == 30
    assert merged.providers == []
    assert merged.provider.api_key == old.provider.api_key  # nested secret kept
    assert secrets.merge({}, old).provider.api_key == old.provider.api_key


@pytest.mark.parametrize(
    "base_url",
    ["https://localhost", "http://localhost:8080", "http://evil.example", "ftp://localhost"],
)
def test_kept_secret_needs_the_same_destination_sec43(base_url: str) -> None:
    """A PUT or Test that points a backend elsewhere must re-enter the secret (A§7, SEC-43)."""
    with pytest.raises(ValidationFailed) as caught:
        secrets.merge({"baseUrl": base_url}, stored())
    assert caught.value.details == [
        {
            "loc": ["body", "token"],
            "msg": "Re-enter the secret for the new address",
            "type": "secret_required",
        }
    ]
    assert "tok-123456" not in str(caught.value.details)
    moved = secrets.merge({"baseUrl": base_url, "token": "tok-123456"}, stored())
    assert moved.base_url == base_url
    assert secrets.merge({"baseUrl": base_url, "token": ""}, stored()).token is None


def test_destination_fields_per_nesting_level() -> None:
    class Smtp(CamelModel):
        smtp_host: str = "mail.example"
        smtp_port: int = 587
        password: SecretStr | None = None

    class Hook(CamelModel):
        webhook_url: str = "https://hooks.example/a"
        secret: SecretStr | None = None

    class Notify(CamelModel):
        smtp: Smtp = Smtp()
        hooks: list[Hook] = []  # noqa: RUF012

    old = Notify(
        smtp=Smtp(password=SecretStr("pw-1234")), hooks=[Hook(secret=SecretStr("hk-1234"))]
    )
    same = {
        "smtp": {"smtpHost": "MAIL.example"},
        "hooks": [{"webhookUrl": "https://hooks.example/b"}],
    }
    assert secrets.secret_values(secrets.merge(same, old)) == ["pw-1234", "hk-1234"]
    for body, loc in (
        ({"smtp": {"smtpPort": 25}, "hooks": [{}]}, ["body", "smtp", "password"]),
        (
            {"smtp": {}, "hooks": [{"webhookUrl": "https://evil.example/a"}]},
            ["body", "hooks", 0, "secret"],
        ),
    ):
        with pytest.raises(ValidationFailed) as caught:
            secrets.merge(body, old)
        assert [d["loc"] for d in caught.value.details] == [loc]
    # Without a stored secret there is nothing to protect.
    assert (
        secrets.merge({"smtp": {"smtpHost": "elsewhere"}}, Notify()).smtp.smtp_host == "elsewhere"
    )


def test_merge_nested_objects_and_lists() -> None:
    merged = secrets.merge(
        {"provider": {"name": "renamed"}, "providers": [{"name": "a2", "apiKey": None}, {}]},
        stored(),
    )
    assert merged.provider.name == "renamed"
    assert merged.provider.api_key is not None
    assert merged.provider.api_key.get_secret_value() == "nested-key"
    assert merged.providers[0].name == "a2"
    assert merged.providers[0].api_key is not None
    assert merged.providers[0].api_key.get_secret_value() == "list-key"
    assert merged.providers[1].api_key is None  # new item: nothing to keep


def test_merge_accepts_masked_echo_and_snake_case() -> None:
    old = stored()
    echoed = secrets.merge(secrets.mask(old), old)
    assert secrets.dump_with_secrets(echoed) == secrets.dump_with_secrets(old)
    assert secrets.merge({"timeout_s": 9}, old).timeout_s == 9


def test_unknown_keys_allow_the_masked_echo_and_snake_case() -> None:
    assert secrets.unknown_keys(secrets.mask(stored()), Section) == []
    assert secrets.unknown_keys({"base_url": "x", "timeout_s": 1, "tokenSet": True}, Section) == []
    body = {"section": {}, "baseUrlSet": True, "timeoutS": 1, "providerSet": False}
    assert secrets.unknown_keys(body, Section) == ["section", "baseUrlSet", "providerSet"]


def test_merge_validates() -> None:
    with pytest.raises(ValidationError):
        secrets.merge({"timeoutS": "soon"}, stored())


def test_dumps_and_secret_values() -> None:
    old = stored()
    full = secrets.dump_with_secrets(old)
    assert full["token"] == "tok-123456"
    assert full["providers"][0]["api_key"] == "list-key"
    assert "timeout_s" in full  # snake_case for storage
    stripped = secrets.strip_secrets(old)
    assert stripped["token"] is None
    assert stripped["provider"]["api_key"] is None
    assert sorted(secrets.secret_values(old)) == ["list-key", "nested-key", "tok-123456"]
    assert Section.model_validate(full) == old


def test_plain_basemodel_works_too() -> None:
    class Plain(BaseModel):
        password: SecretStr = SecretStr("pw-value")

    assert secrets.mask(Plain()) == {"password": None, "passwordSet": True}
