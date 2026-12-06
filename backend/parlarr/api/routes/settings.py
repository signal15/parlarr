"""Settings sections: schema, masked read, merged write and connection test (brief D9)."""

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends
from pydantic import Field

from parlarr.api.models import ERROR_RESPONSES
from parlarr.api.testers import SECTION_TESTERS, redact_check
from parlarr.core.errors import NotFound, ValidationFailed
from parlarr.core.health import CheckResult
from parlarr.core.models import CamelModel
from parlarr.settings import secrets
from parlarr.settings.service import SettingsService, get_service

router = APIRouter(prefix="/settings", tags=["settings"], responses=ERROR_RESPONSES)


class SectionSchema(CamelModel):
    name: str
    title: str
    tab: str
    order: int
    json_schema: dict[str, Any] = Field(alias="schema")


class SettingsSchema(CamelModel):
    tabs: list[str]
    sections: list[SectionSchema]


Service = Annotated[SettingsService, Depends(get_service)]
Section = Annotated[dict[str, Any], Body()]


@router.get("/schema", response_model=SettingsSchema)
async def get_settings_schema(service: Service) -> dict[str, Any]:
    """JSON Schema of every section with the UI hints (``x-*``)."""
    return service.schema()


@router.get("/{section}", response_model=dict[str, Any])
async def get_settings_section(section: str, service: Service) -> dict[str, Any]:
    """One section; secrets are ``null`` plus ``<field>Set``."""
    return secrets.mask(await service.get_by_name(section))


@router.put("/{section}", response_model=dict[str, Any])
async def put_settings_section(section: str, body: Section, service: Service) -> dict[str, Any]:
    """Save a section. Omitted or ``null`` secrets keep the stored value; ``""`` clears. A key
    that is no field of the section is refused (422), so a body wrapped in the section name does
    not reset the whole section to its defaults."""
    unknown = secrets.unknown_keys(body, type(await service.get_by_name(section)))[:20]
    if unknown:
        message = (
            f"Unknown key in settings section {section!r}: {', '.join(unknown)}. Send the "
            "section's fields at the top level of the body."
        )
        details = [
            {"loc": ["body", key], "msg": "Unknown field", "type": "extra_forbidden"}
            for key in unknown
        ]
        raise ValidationFailed(message, details=details)
    return secrets.mask(await service.put(section, body))


@router.post("/{section}/test", response_model=CheckResult)
async def test_settings_section(section: str, body: Section, service: Service) -> CheckResult:
    """Test the (unsaved) section values with stored secrets merged in."""
    tester = SECTION_TESTERS.get(section)
    if tester is None:
        await service.get_by_name(section)  # unknown section -> 404 with that message
        raise NotFound(f"settings section {section!r} has no test")
    config = secrets.merge(body, await service.get_by_name(section))
    return redact_check(await tester(config), config)
