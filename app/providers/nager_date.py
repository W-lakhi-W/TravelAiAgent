"""Nager.Date v4 public holiday adapter."""

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.providers.errors import ProviderValidationError
from app.providers.http import JsonProvider
from app.providers.schemas import PublicHoliday, SourceInfo


class _Holiday(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    date: str
    name: str
    country_code: str = Field(alias="countryCode")
    national_holiday: bool = Field(alias="nationalHoliday")
    subdivision_codes: list[str] | None = Field(default=None, alias="subdivisionCodes")
    holiday_types: list[str] = Field(default_factory=list, alias="holidayTypes")


class NagerDateProvider(JsonProvider):
    """Get public holidays from the current Nager.Date v4 endpoint."""

    def __init__(self, *args: Any, base_url: str, cache_ttl: int = 86400, **kwargs: Any) -> None:
        super().__init__("nager_date", *args, **kwargs)
        self.base_url = base_url.rstrip("/")
        self.cache_ttl = cache_ttl

    async def public_holidays(self, country_code: str, year: int) -> list[PublicHoliday]:
        """Fetch public holidays for one country and calendar year."""
        code = country_code.strip().upper()
        if not re.fullmatch(r"[A-Z]{2}", code) or not 1 <= year <= 9999:
            raise ProviderValidationError("nager_date", "Invalid country code or year")
        root = self.base_url.removesuffix("/api/v4")
        payload = await self.request_json(
            "GET", f"{root}/api/v4/Holidays/{code}/{year}", cache_ttl=self.cache_ttl
        )
        records = self.validate(payload, list[_Holiday])
        source = SourceInfo(provider="nager_date", license="MIT", commercial_use="check_terms")
        return [
            PublicHoliday.model_validate(
                {
                    "date": holiday.date,
                    "name": holiday.name,
                    "countryCode": holiday.country_code,
                    "nationalHoliday": holiday.national_holiday,
                    "subdivisionCodes": holiday.subdivision_codes,
                    "holidayTypes": holiday.holiday_types,
                    "source": source,
                }
            )
            for holiday in records
        ]
