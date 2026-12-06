"""Settings section ``budgets``: translation spending caps (01-architecture.md sections 4.10
and 6.2). The daily and monthly caps use the local calendar of the container's ``TZ``."""

from pydantic import ConfigDict, Field, JsonValue

from parlarr.core.models import CamelModel

NAME = "budgets"
TITLE = "Budgets"
TAB = "translation"
ORDER = 30

_BUDGETS: dict[str, JsonValue] = {"x-group": "Budgets"}
_USD: dict[str, JsonValue] = {**_BUDGETS, "x-unit": "USD"}


class BudgetsSettings(CamelModel):
    model_config = ConfigDict(extra="ignore")

    job_limit_usd: float | None = Field(
        10.0, ge=0, description="Most one job may spend. Empty = no limit.", json_schema_extra=_USD
    )
    daily_limit_usd: float | None = Field(
        25.0,
        ge=0,
        description="Most all jobs together may spend per local calendar day. Empty = no limit.",
        json_schema_extra=_USD,
    )
    monthly_limit_usd: float | None = Field(
        200.0,
        ge=0,
        description="Most all jobs together may spend per local calendar month. Empty = no limit.",
        json_schema_extra=_USD,
    )
    pause_on_unknown_price: bool = Field(
        True,
        description="Pause a job whose model has no entry in the price table, instead of running "
        "it without a cost record.",
        json_schema_extra=_BUDGETS,
    )
    auto_resume: bool = Field(
        True,
        description="Resume jobs paused by the daily or monthly limit when the day or month ends.",
        json_schema_extra=_BUDGETS,
    )


MODEL = BudgetsSettings
