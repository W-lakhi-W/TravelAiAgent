"""Nager.Date v4 public holiday adapter."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.providers.http import JsonProvider
from app.providers.schemas import PublicHoliday, SourceInfo


class _Holiday(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    date: str
    local_name: str | None = Field(default=None, alias="localName")
    name: str | None = None
    country_code: str = Field(alias="countryCode")
    global_holiday: bool = Field(alias="global")
    counties: list[str] | None = None
    types: list[str] = Field(default_factory=list)


class NagerDateProvider(JsonProvider):
    """Get public holidays from the current Nager.Date v4 endpoint."""

    def __init__(self, *args: Any, base_url: str, **kwargs: Any) -> None:
        super().__init__("nager_date", *args, **kwargs)
        self.base_url = base_url.rstrip("/")

    async def public_holidays(self, country_code: str, year: int) -> list[PublicHoliday]:
        """Fetch public holidays for one country and calendar year."""
        payload = await self.request_json(
            "GET", f"{self.base_url}/Holidays/{country_code.upper()}/{year}", cache_ttl=86400
        )
        records = self.validate(payload, list[_Holiday])
        source = SourceInfo(provider="nager_date", license="MIT", commercial_use="check_terms")
        return [
            PublicHoliday.model_validate(
                {
                    "date": holiday.date,
                    "localName": holiday.local_name,
                    "name": holiday.name,
                    "countryCode": holiday.country_code,
                    "global": holiday.global_holiday,
                    "counties": holiday.counties,
                    "types": holiday.types,
                    "source": source,
                }
            )
            for holiday in records
        ]
