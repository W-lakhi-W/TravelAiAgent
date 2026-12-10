"""OpenSky Network flight-state adapter."""

import time
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.providers.errors import ProviderUnavailable
from app.providers.http import JsonProvider
from app.providers.schemas import FlightState, SourceInfo

TOKEN_URL = (
    "https://auth.opensky-network.org/auth/realms/opensky-network/protocol/openid-connect/token"
)


class _OpenSkyResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    time: int
    states: list[list[Any]] | None = None


class _OpenSkyToken(BaseModel):
    access_token: str
    expires_in: int


class OpenSkyProvider(JsonProvider):
    """Fetch current state vectors; OpenSky limits may change and are account-dependent."""

    def __init__(
        self,
        *args: Any,
        base_url: str,
        client_id: str | None,
        client_secret: str | None,
        **kwargs: Any,
    ) -> None:
        super().__init__("opensky", *args, **kwargs)
        self.base_url = base_url.rstrip("/")
        self.client_id = client_id
        self.client_secret = client_secret
        self._token: str | None = None
        self._token_expires_at = 0.0

    async def _bearer_token(self) -> str | None:
        if not self.client_id or not self.client_secret:
            return None
        if self._token and self._token_expires_at > time.monotonic() + 30:
            return self._token
        payload = await self.request_json(
            "POST",
            TOKEN_URL,
            form={
                "grant_type": "client_credentials",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            },
            retry_post=True,
        )
        token = self.validate(payload, _OpenSkyToken)
        self._token = token.access_token
        self._token_expires_at = time.monotonic() + token.expires_in
        return self._token

    async def states(
        self,
        *,
        icao24: str | None = None,
        lamin: float | None = None,
        lomin: float | None = None,
        lamax: float | None = None,
        lomax: float | None = None,
    ) -> list[FlightState]:
        """Fetch live aircraft state vectors in an optional bounding box."""
        if bool(self.client_id) != bool(self.client_secret):
            raise ProviderUnavailable(
                "opensky", "Both OpenSky OAuth client credentials are required"
            )
        params: dict[str, Any] = {}
        if icao24:
            params["icao24"] = icao24.lower()
        bounds = {"lamin": lamin, "lomin": lomin, "lamax": lamax, "lomax": lomax}
        params.update({key: value for key, value in bounds.items() if value is not None})
        token = await self._bearer_token()
        headers = {"Authorization": f"Bearer {token}"} if token else None
        payload = await self.request_json(
            "GET",
            f"{self.base_url}/states/all",
            params=params,
            headers=headers,
            cache_ttl=10,
        )
        response = self.validate(payload, _OpenSkyResponse)
        source = SourceInfo(
            provider="opensky",
            attribution="OpenSky Network",
            license="OpenSky terms and data-use restrictions apply",
            commercial_use="check_terms",
        )
        flights: list[FlightState] = []
        for state in response.states or []:
            if len(state) < 12 or not state[0]:
                continue
            last_contact = datetime.fromtimestamp(state[4], UTC) if state[4] is not None else None
            flights.append(
                FlightState(
                    icao24=state[0],
                    callsign=state[1].strip() or None if state[1] else None,
                    origin_country=state[2],
                    last_contact=last_contact,
                    longitude=state[5],
                    latitude=state[6],
                    barometric_altitude_meters=state[7],
                    on_ground=state[8],
                    velocity_mps=state[9],
                    true_track_degrees=state[10],
                    vertical_rate_mps=state[11],
                    source=source,
                )
            )
        return flights
