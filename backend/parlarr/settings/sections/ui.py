"""Settings → UI: theme, language and date/time display (01-architecture.md section 6.2)."""

from typing import Literal

from pydantic import ConfigDict, Field

from parlarr.core.models import CamelModel

NAME = "ui"
TITLE = "UI"
TAB = "ui"
ORDER = 10


class UiSettings(CamelModel):
    model_config = ConfigDict(extra="ignore")

    theme: Literal["dark", "light", "auto"] = Field(
        "dark", description="Colour theme; auto follows the operating system."
    )
    ui_language: str = Field(
        "en",
        description="Language of the web interface.",
        json_schema_extra={"x-widget": "language"},
    )
    first_day_of_week: Literal["sunday", "monday"] = Field(
        "monday",
        description="First day of the week in calendars.",
        json_schema_extra={"x-group": "Dates"},
    )
    short_date_format: Literal[
        "MMM D YYYY", "DD MMM YYYY", "MM/D/YYYY", "MM/DD/YYYY", "DD/MM/YYYY", "YYYY-MM-DD"
    ] = Field(
        "MMM D YYYY", description="Short date format.", json_schema_extra={"x-group": "Dates"}
    )
    long_date_format: Literal["dddd, MMMM D YYYY", "dddd, D MMMM YYYY"] = Field(
        "dddd, MMMM D YYYY", description="Long date format.", json_schema_extra={"x-group": "Dates"}
    )
    time_format: Literal["12h", "24h"] = Field(
        "24h", description="Clock format.", json_schema_extra={"x-group": "Dates"}
    )
    show_relative_dates: bool = Field(
        True,
        description="Show 'today', 'yesterday' and similar instead of dates where possible.",
        json_schema_extra={"x-group": "Dates"},
    )
    library_view: Literal["poster", "table", "overview"] = Field(
        "poster", description="Default view of the library pages."
    )
    color_impaired_mode: bool = Field(
        False, description="Add patterns and icons where the UI uses colour to show status."
    )


MODEL = UiSettings
