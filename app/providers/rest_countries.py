"""REST Countries v5 adapter."""

from typing import Any

from pydantic import BaseModel, ConfigDict

from app.providers.errors import ProviderUnavailable
from app.providers.http import JsonProvider
from app.providers.schemas import CountryInfo, SourceInfo


class _CountryNames(BaseModel):
    model_config = ConfigDict(extra="ignore")

    common: str
    official: str | None = None


class _CountryCodes(BaseModel):
    model_config = ConfigDict(extra="ignore")

    alpha_2: str


class _CountryRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")

    names: _CountryNames
    codes: _CountryCodes
    capital: list[str] | None = None
    currencies: dict[str, Any] | None = None
    languages: dict[str, str] | None = None
    region: str | None = None
    subregion: str | None = None
    population: int | None = None


class _CountryData(BaseModel):
    model_config = ConfigDict(extra="ignore")

    objects: list[_CountryRecord]


class _CountryResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    data: _CountryData


class RestCountriesProvider(JsonProvider):
    """Get country reference information from the currently documented v5 API."""

    def __init__(self, *args: Any, base_url: str, api_key: str | None, **kwargs: Any) -> None:
        super().__init__("rest_countries", *args, **kwargs)
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    async def by_alpha2(self, country_code: str) -> CountryInfo | None:
        """Look up a country by its ISO alpha-2 code."""
        if not self.api_key:
            raise ProviderUnavailable(
                "rest_countries", "REST Countries v5 API key is not configured"
            )
        payload = await self.request_json(
            "GET",
            f"{self.base_url}/codes.alpha_2/{country_code.upper()}",
            headers={"Authorization": f"Bearer {self.api_key}"},
            params={
                "response_fields": (
                    "names.common,names.official,codes.alpha_2,capital,currencies,"
                    "languages,region,subregion,population"
                )
            },
            cache_ttl=86400,
            limiter_key="rest-countries-free",
            minimum_interval=0.5,
            quota_windows=((20, 10), (1000, 31 * 86400)),
        )
        response = self.validate(payload, _CountryResponse)
        if not response.data.objects:
            return None
        record = response.data.objects[0]
        return CountryInfo(
            common_name=record.names.common,
            official_name=record.names.official,
            country_code=record.codes.alpha_2,
            capital=record.capital or [],
            currencies=record.currencies or {},
            languages=record.languages or {},
            region=record.region,
            subregion=record.subregion,
            population=record.population,
            source=SourceInfo(provider="rest_countries", commercial_use="check_terms"),
        )
