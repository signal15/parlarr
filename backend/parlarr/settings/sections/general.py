"""Settings → General: instance, security and housekeeping (01-architecture.md section 6.2)."""

import ipaddress
import re
from typing import Literal
from urllib.parse import urlsplit

from pydantic import ConfigDict, Field, field_validator
from pydantic.config import JsonDict

from parlarr.core import config
from parlarr.core.models import CamelModel

NAME = "general"
TITLE = "General"
TAB = "general"
ORDER = 10

_LABEL = r"[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?"
_HOST_NAME = re.compile(rf"(?=.{{1,253}}$){_LABEL}(\.{_LABEL})*")


def _usage_hints(schema: JsonDict) -> None:
    """UI hints of ``anonymous_usage``; ``readOnly`` while PARLARR_ANONYMOUS_USAGE=false turns
    the ping off (the schema is built once per start, after the environment is set)."""
    schema.update({"x-group": "Privacy", "x-widget": "anonymous-usage"})
    if config.anonymous_usage_forced_off():
        schema["readOnly"] = True


class GeneralSettings(CamelModel):
    model_config = ConfigDict(extra="ignore")

    instance_name: str = Field(
        "Parlarr", min_length=1, max_length=64, description="Name shown in the browser title."
    )
    auth_method: Literal["forms", "basic"] = Field(
        "forms",
        description="Forms shows a login page; Basic uses the browser's login prompt.",
        json_schema_extra={"x-group": "Security"},
    )
    # The Literal values are the wire values of brief D10 (aliases rename fields, not values).
    authentication_required: Literal["enabled", "disabledForLocalAddresses"] = Field(
        "enabled",
        description=(
            "Skip the web UI login for clients on the local network (RFC 1918, loopback, "
            "link-local and ULA addresses) that open Parlarr by IP address, localhost or an "
            "allowed host name. The API key is still required. Clients that arrive from a port "
            "forwarder (Docker Desktop's 192.168.65.0/24 or the container's default gateway) "
            "still log in: every client the forwarder passes on, even one from the internet, "
            "arrives from its address. See trusted port forwarders."
        ),
        json_schema_extra={"x-group": "Security", "x-widget": "auth-required"},
    )
    session_days: int = Field(
        30,
        ge=1,
        le=365,
        description="How long a 'remember me' login lasts.",
        json_schema_extra={"x-group": "Security", "x-advanced": True},
    )
    trusted_proxies: list[str] = Field(
        [],
        description=(
            "IP addresses or CIDR ranges of reverse proxies whose X-Forwarded-For and "
            "X-Forwarded-Host (or Forwarded) headers are trusted. Proxy headers from any other "
            "peer make the request non-local. A trusted proxy must send X-Forwarded-For (without "
            "it no client is local), and for the local-address bypass and first-run setup to "
            "work through it, it must set X-Forwarded-Host itself, overwriting any value the "
            "client sent (nginx: proxy_set_header X-Forwarded-Host $host;)."
        ),
        json_schema_extra={"x-group": "Security", "x-widget": "string-list", "x-advanced": True},
    )
    trusted_forwarders: list[str] = Field(
        [],
        description=(
            "IP addresses or CIDR ranges of port forwarders whose clients may use the "
            "local-address bypass: Docker Desktop's 192.168.65.0/24 or the container's default "
            "gateway (for example 172.17.0.1), which are refused otherwise. List one only when "
            "Parlarr's published port cannot be reached from outside your network."
        ),
        json_schema_extra={
            "x-group": "Security",
            "x-widget": "string-list",
            "x-advanced": True,
            "x-show-if": {"field": "authenticationRequired", "equals": "disabledForLocalAddresses"},
        },
    )
    allowed_hosts: list[str] = Field(
        [],
        description=(
            "Host names (without port) that may use the local-address login bypass and the "
            "first-run setup, in addition to IP addresses and localhost. Protects against DNS "
            "rebinding."
        ),
        json_schema_extra={"x-group": "Security", "x-widget": "string-list", "x-advanced": True},
    )
    cors_allowed_origins: list[str] = Field(
        [],
        description="Exact origins allowed to call the API from a browser; empty turns CORS off.",
        json_schema_extra={"x-group": "Security", "x-widget": "string-list", "x-advanced": True},
    )
    log_level: Literal["debug", "info", "warning", "error"] | None = Field(
        None,
        description="Overrides PARLARR_LOG_LEVEL while the app runs; empty uses the variable.",
        json_schema_extra={"x-group": "Logging"},
    )
    backup_interval_days: int = Field(
        7,
        ge=1,
        le=30,
        description="Days between scheduled backups.",
        json_schema_extra={"x-group": "Backups"},
    )
    backup_retention_days: int = Field(
        28,
        ge=1,
        le=365,
        description="Scheduled backups older than this are deleted.",
        json_schema_extra={"x-group": "Backups"},
    )
    update_check: bool = Field(
        True, description="Check GitHub for new releases.", json_schema_extra={"x-group": "Updates"}
    )
    anonymous_usage: bool = Field(
        True,
        description=(
            "A daily anonymous ping shows the developer how many people use Parlarr and which "
            "versions to support."
        ),
        json_schema_extra=_usage_hints,
    )

    @field_validator("trusted_proxies", "trusted_forwarders")
    @classmethod
    def _networks(cls, value: list[str]) -> list[str]:
        for entry in value:
            ipaddress.ip_network(entry, strict=False)  # ValueError -> validation error
        return value

    @field_validator("allowed_hosts")
    @classmethod
    def _hosts(cls, value: list[str]) -> list[str]:
        hosts = [entry.strip().lower().rstrip(".") for entry in value]
        for host in hosts:
            if not _HOST_NAME.fullmatch(host):
                raise ValueError(f"{host!r} is not a host name like parlarr.example.com")
        return hosts

    @field_validator("cors_allowed_origins")
    @classmethod
    def _origins(cls, value: list[str]) -> list[str]:
        for origin in value:
            parts = urlsplit(origin)
            if parts.scheme not in ("http", "https") or not parts.netloc or parts.path:
                raise ValueError(f"{origin!r} is not an origin like https://example.com")
        return value


MODEL = GeneralSettings
