"""LangGraph itinerary research, deterministic scheduling, budgeting, and persistence."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal, TypedDict
from uuid import UUID, uuid4

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models import (
    FlightBooking,
    HotelBooking,
    Itinerary,
    Trip,
    TripStatus,
)
from app.db.repositories import (
    ItineraryRepository,
    TravelPreferenceRepository,
    TripRepository,
)
from app.providers.registry import ProviderRegistry
from app.providers.schemas import FlightSearchResult, HotelSearchResult, Location
from app.schemas.itinerary_planning import (
    BudgetSummary,
    ItineraryDay,
    ItineraryPlanRequest,
    ItineraryPlanResponse,
)
from app.services.itinerary_schedule import schedule_days, schedule_existing_day
from app.services.offer_storage import store_flight_search, store_hotel_search
from app.services.provider_search import (
    AttractionsInput,
    AttractionsService,
    FlightSearchInput,
    FlightSearchService,
    ForecastInput,
    GeocodingInput,
    GeocodingService,
    HolidayInput,
    HolidayService,
    HotelOccupancy,
    HotelSearchInput,
    HotelSearchService,
    WeatherService,
)
from app.services.travel_budget import calculate_budget

logger = logging.getLogger(__name__)
MAX_RESEARCH_RESULTS = 30
MAX_GRAPH_STEPS = 24


class ItineraryNarrative(BaseModel):
    model_config = ConfigDict(extra="forbid")

    overview: str = Field(min_length=1, max_length=2000)
    recommendations: list[str] = Field(default_factory=list, max_length=10)
    budget_tradeoffs: list[str] = Field(default_factory=list, max_length=8)


class ItineraryState(TypedDict, total=False):
    user_id: str
    trip_id: str
    request: dict[str, Any]
    preferences: dict[str, Any]
    preserve_activities: list[dict[str, Any]]
    target_day_number: int | None
    mode: Literal["plan", "regenerate", "regenerate_day"]
    research: dict[str, Any]
    candidates: list[dict[str, Any]]
    days: list[dict[str, Any]]
    cost_items: list[dict[str, Any]]
    budget: dict[str, Any]
    narrative: dict[str, Any]
    warnings: list[str]
    result: dict[str, Any]
    execution_id: str


class ItineraryWorkflow:
    """A small, bounded graph. Providers supply facts; Python controls schedules and costs."""

    def __init__(
        self,
        *,
        model: Any,
        providers: ProviderRegistry,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        checkpointer: Any,
        enable_llm: bool,
    ) -> None:
        self.model = model
        self.providers = providers
        self.settings = settings
        self.session_factory = session_factory
        self.checkpointer = checkpointer
        self.enable_llm = enable_llm
        builder = StateGraph(ItineraryState)
        builder.add_node("validate", self._validate)
        builder.add_node("load_context", self._load_context)
        builder.add_node("research", self._research)
        builder.add_node("schedule", self._schedule)
        builder.add_node("budget", self._budget)
        builder.add_node("explain", self._explain)
        builder.add_node("validate_output", self._validate_output)
        builder.add_node("persist", self._persist)
        builder.add_edge(START, "validate")
        builder.add_edge("validate", "load_context")
        builder.add_edge("load_context", "research")
        builder.add_edge("research", "schedule")
        builder.add_edge("schedule", "budget")
        builder.add_edge("budget", "explain")
        builder.add_edge("explain", "validate_output")
        builder.add_edge("validate_output", "persist")
        builder.add_edge("persist", END)
        self.graph = builder.compile(checkpointer=checkpointer)

    async def run(
        self,
        *,
        user_id: UUID,
        trip_id: UUID,
        request: ItineraryPlanRequest,
        mode: Literal["plan", "regenerate", "regenerate_day"] = "plan",
        preserve_activities: list[dict[str, Any]] | None = None,
        target_day_number: int | None = None,
    ) -> ItineraryPlanResponse:
        execution_id = str(uuid4())
        result = await self.graph.ainvoke(
            {
                "user_id": str(user_id),
                "trip_id": str(trip_id),
                "request": request.model_dump(mode="json"),
                "mode": mode,
                "preserve_activities": preserve_activities or [],
                "target_day_number": target_day_number,
                "warnings": [],
                "execution_id": execution_id,
            },
            config={
                "configurable": {"thread_id": f"itinerary:{trip_id}:{execution_id}"},
                "recursion_limit": MAX_GRAPH_STEPS,
                "metadata": {"trip_id": str(trip_id), "execution_id": execution_id},
            },
        )
        return ItineraryPlanResponse.model_validate(result["result"])

    async def _validate(self, state: ItineraryState) -> dict[str, Any]:
        request = ItineraryPlanRequest.model_validate(state["request"])
        if request.day_count > 30:
            raise ValueError("Trip planning is limited to 30 days")
        return {"request": request.model_dump(mode="json")}

    async def _load_context(self, state: ItineraryState) -> dict[str, Any]:
        request = ItineraryPlanRequest.model_validate(state["request"])
        warnings: list[str] = []
        preference_data: dict[str, Any] = {}
        cost_items: list[dict[str, Any]] = []
        user_id = UUID(state["user_id"])
        trip_id = UUID(state["trip_id"])
        async with self.session_factory() as session:
            preferences = await TravelPreferenceRepository().get_for_user(session, user_id)
            if preferences:
                preference_data = {
                    "preferred_currency": preferences.preferred_currency,
                    "preferred_cabin_class": preferences.preferred_cabin_class,
                    "preferred_hotel_rating": preferences.preferred_hotel_rating,
                    "preferred_travel_style": preferences.preferred_travel_style,
                    "dietary_preferences": preferences.dietary_preferences,
                    "accessibility_requirements": preferences.accessibility_requirements,
                }
            selected_flight = None
            selected_hotel = None
            if request.existing_flight_booking_id:
                selected_flight = await session.scalar(
                    select(FlightBooking).where(
                        FlightBooking.id == request.existing_flight_booking_id,
                        FlightBooking.user_id == user_id,
                    )
                )
                if selected_flight is None:
                    raise ValueError("Existing flight booking was not found for this user")
            if request.existing_hotel_booking_id:
                selected_hotel = await session.scalar(
                    select(HotelBooking).where(
                        HotelBooking.id == request.existing_hotel_booking_id,
                        HotelBooking.user_id == user_id,
                    )
                )
                if selected_hotel is None:
                    raise ValueError("Existing hotel booking was not found for this user")
            if selected_flight is not None:
                if selected_flight.booking_status.value == "confirmed":
                    cost_items.append(
                        {
                            "category": "flights",
                            "amount": str(selected_flight.total_amount),
                            "currency": selected_flight.currency,
                            "date": request.departure_date.isoformat(),
                            "confirmed": True,
                            "source": "owned_confirmed_booking",
                        }
                    )
                else:
                    warnings.append(
                        "The supplied flight booking is not confirmed; "
                        "its price is not counted as paid."
                    )
            if selected_hotel is not None:
                if selected_hotel.booking_status.value == "confirmed":
                    cost_items.append(
                        {
                            "category": "accommodation",
                            "amount": str(selected_hotel.total_amount),
                            "currency": selected_hotel.currency,
                            "date": request.departure_date.isoformat(),
                            "confirmed": True,
                            "source": "owned_confirmed_booking",
                        }
                    )
                else:
                    warnings.append(
                        "The supplied hotel booking is not confirmed; "
                        "its price is not counted as paid."
                    )

            trip = await TripRepository().get_for_user(session, user_id, trip_id)
            if trip is None:
                raise ValueError("Trip not found")
            if state.get("mode") != "plan":
                flights = (
                    await session.scalars(
                        select(FlightBooking).where(
                            FlightBooking.user_id == user_id,
                            FlightBooking.trip_id == trip_id,
                            FlightBooking.booking_status == "confirmed",
                        )
                    )
                ).all()
                hotels = (
                    await session.scalars(
                        select(HotelBooking).where(
                            HotelBooking.user_id == user_id,
                            HotelBooking.trip_id == trip_id,
                            HotelBooking.booking_status == "confirmed",
                        )
                    )
                ).all()
                for booking in flights:
                    cost_items.append(
                        {
                            "category": "flights",
                            "amount": str(booking.total_amount),
                            "currency": booking.currency,
                            "date": request.departure_date.isoformat(),
                            "confirmed": True,
                            "source": "owned_confirmed_booking",
                        }
                    )
                for booking in hotels:
                    cost_items.append(
                        {
                            "category": "accommodation",
                            "amount": str(booking.total_amount),
                            "currency": booking.currency,
                            "date": request.departure_date.isoformat(),
                            "confirmed": True,
                            "source": "owned_confirmed_booking",
                        }
                    )
                # Preserve confirmed and user-approved activities, never fabricate
                # itinerary slots from booking records.
                preserve = list(state.get("preserve_activities", []))
                existing_days = await ItineraryRepository().list_for_trip(
                    session, user_id, trip_id, limit=100
                )
                existing = existing_days[0]
                for day in existing:
                    for item in day.activities or []:
                        if item.get("user_approved") or item.get("confirmed_booking_id"):
                            preserve.append({**item, "preferred_date": day.date.isoformat()})
                unique = {
                    str(item.get("activity_id")): item
                    for item in preserve
                    if item.get("activity_id")
                }
                preserve = list(unique.values())
                state_preserve = preserve
            else:
                state_preserve = list(state.get("preserve_activities", []))
            await session.commit()
        merged = _apply_preferences(request, preference_data)
        return {
            "request": merged.model_dump(mode="json"),
            "preferences": preference_data,
            "cost_items": cost_items,
            "preserve_activities": state_preserve,
            "warnings": warnings,
        }

    async def _research(self, state: ItineraryState) -> dict[str, Any]:
        request = ItineraryPlanRequest.model_validate(state["request"])
        warnings = list(state.get("warnings", []))
        providers_seen: dict[str, Any] = {}
        destination_location: Location | None = None

        async def call(provider_label: str, awaitable: Any) -> Any:
            try:
                return await asyncio.wait_for(
                    awaitable, timeout=self.settings.provider_timeout_seconds
                )
            except Exception as exc:
                logger.info(
                    "Itinerary research provider unavailable",
                    extra={
                        "provider": provider_label,
                        "failure": type(exc).__name__,
                        "trip_id": state["trip_id"],
                    },
                )
                warnings.append(f"{provider_label} research is unavailable for this plan.")
                return None

        geocoded = await call(
            "geocoding",
            GeocodingService(
                self.providers.geocoding, provider_name=self.settings.geocoding_provider
            ).search(GeocodingInput(query=request.destination, limit=3)),
        )
        if geocoded is not None:
            places = getattr(geocoded, "data", [])
            if places:
                destination_location = places[0]
                providers_seen["geocoding"] = _source_data(geocoded)
        if destination_location is None:
            warnings.append(
                "Destination coordinates were not verified; geographic research was skipped."
            )

        weather_by_date: dict[str, dict[str, Any]] = {}
        holidays: list[dict[str, Any]] = []
        candidates: list[dict[str, Any]] = []
        timezone_name = request.timezone_name
        if destination_location is not None:
            forecast_days = min(request.day_count, 16)
            weather_result = await call(
                "weather",
                WeatherService(
                    self.providers.weather, provider_name=self.settings.weather_provider
                ).forecast(
                    ForecastInput(
                        latitude=destination_location.latitude,
                        longitude=destination_location.longitude,
                        days=forecast_days,
                    )
                ),
            )
            forecast = getattr(weather_result, "data", None) if weather_result else None
            if forecast is not None:
                timezone_name = timezone_name or forecast.timezone
                for index, raw_date in enumerate(forecast.daily_time or []):
                    weather_by_date[raw_date] = {
                        "weather_code": (
                            forecast.daily_weather_code[index]
                            if forecast.daily_weather_code
                            and index < len(forecast.daily_weather_code)
                            else None
                        ),
                        "precipitation_sum": (
                            forecast.precipitation_sum[index]
                            if forecast.precipitation_sum
                            and index < len(forecast.precipitation_sum)
                            else None
                        ),
                    }
                providers_seen["weather"] = _source_data(weather_result)
            if request.day_count > forecast_days:
                warnings.append(
                    "Weather forecast coverage is limited to the provider's 16-day range."
                )

            attractions = await call(
                "attractions",
                AttractionsService(
                    self.providers.attractions, provider_name=self.settings.attractions_provider
                ).nearby(
                    AttractionsInput(
                        latitude=destination_location.latitude,
                        longitude=destination_location.longitude,
                        radius_meters=30_000,
                        limit=min(MAX_RESEARCH_RESULTS, max(6, request.day_count * 3)),
                    )
                ),
            )
            places = getattr(attractions, "data", []) if attractions else []
            if places:
                ranked_places = _rank_attractions(places, request.interests)
                candidates = [
                    {
                        "activity_id": (
                            f"{getattr(place.source, 'provider', 'poi')}:{place.provider_id}"
                        ),
                        "provider_id": place.provider_id,
                        "name": place.name,
                        "description": None,
                        "location": request.destination,
                        "latitude": place.latitude,
                        "longitude": place.longitude,
                        "duration_minutes": 60,
                        "duration_is_estimate": True,
                        "category": place.categories[0] if place.categories else "attraction",
                        "source": place.source.provider,
                        "source_url": None,
                        "verification_status": "provider_listed",
                    }
                    for place in ranked_places[:MAX_RESEARCH_RESULTS]
                ]
                providers_seen["attractions"] = _source_data(attractions)
            if not candidates:
                warnings.append(
                    "No provider-listed attractions were available; no attractions were invented."
                )

            if destination_location.country_code:
                year_holidays: list[dict[str, Any]] = []
                years = range(request.departure_date.year, request.return_date.year + 1)
                for year in years:
                    holiday_result = await call(
                        "public_holidays",
                        HolidayService(
                            self.providers.holidays, provider_name=self.settings.holidays_provider
                        ).search(
                            HolidayInput(country_code=destination_location.country_code, year=year)
                        ),
                    )
                    if holiday_result:
                        year_holidays.extend(
                            item.model_dump(mode="json")
                            for item in getattr(holiday_result, "data", [])
                        )
                        providers_seen["public_holidays"] = _source_data(holiday_result)
                holidays = year_holidays
            else:
                warnings.append(
                    "Destination country code was unavailable; holiday lookup was skipped."
                )

        route_research: list[dict[str, Any]] = []
        if destination_location is not None and candidates and len(candidates) > 1:
            first, second = candidates[:2]
            route = await call(
                "routing",
                self.providers.osrm.route(
                    (first["latitude"], first["longitude"]),
                    (second["latitude"], second["longitude"]),
                    profile="walking",
                ),
            )
            if route is not None:
                route_research.append(route.model_dump(mode="json"))
                providers_seen["routing"] = route.source.model_dump(mode="json")

        travel_options, cost_items = await self._search_options(
            state, request, destination_location, warnings, providers_seen
        )
        return {
            "research": {
                "destination": destination_location.model_dump(mode="json")
                if destination_location
                else None,
                "weather_by_date": weather_by_date,
                "holidays": holidays,
                "travel_options": travel_options,
                "routes": route_research,
                "sources": providers_seen,
            },
            "candidates": candidates,
            "cost_items": [*state.get("cost_items", []), *cost_items],
            "timezone_name": timezone_name,
            "warnings": list(dict.fromkeys(warnings)),
        }

    async def _search_options(
        self,
        state: ItineraryState,
        request: ItineraryPlanRequest,
        destination: Location | None,
        warnings: list[str],
        providers_seen: dict[str, Any],
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        options: dict[str, Any] = {"flights": [], "hotels": []}
        costs: list[dict[str, Any]] = []
        if request.search_flights:
            flight_request = FlightSearchInput(
                departure_id=request.origin_airport_code,
                arrival_id=request.destination_airport_code,
                outbound_date=request.departure_date,
                return_date=request.return_date,
                adults=request.adults,
                children=len(request.child_ages),
                currency=request.budget_currency,
                cabin_class=(state.get("preferences") or {}).get("preferred_cabin_class")
                or "economy",
                maximum_results=10,
            )
            try:
                result = await asyncio.wait_for(
                    FlightSearchService(
                        self.providers.flights, provider_name=self.settings.flight_provider
                    ).search(flight_request),
                    timeout=self.settings.provider_timeout_seconds,
                )
                provider_results = result.offers if isinstance(result, FlightSearchResult) else []
                if isinstance(result, FlightSearchResult):
                    if self.settings.flight_provider == "duffel" and self.session_factory:
                        async with self.session_factory() as session:
                            await store_flight_search(
                                session,
                                UUID(state["user_id"]),
                                flight_request,
                                result,
                                trip_id=UUID(state["trip_id"]),
                            )
                    options["flights"] = [
                        {
                            "offer_id": item.offer_id,
                            "stored_offer_id": item.verification_offer_id,
                            "price": str(item.price),
                            "currency": item.currency,
                            "source_mode": item.source_mode,
                            "expires_at": item.expires_at.isoformat() if item.expires_at else None,
                            "fare_conditions": item.fare_conditions,
                            "provider": item.provider,
                        }
                        for item in provider_results
                    ]
                    providers_seen["flight_search"] = {
                        "provider": result.provider,
                        "source_mode": result.source_mode,
                        "retrieved_at": result.retrieved_at.isoformat(),
                        "warning": "Search offer, not a booking or guaranteed fare.",
                    }
                    if provider_results:
                        cheapest = min(provider_results, key=lambda item: item.price)
                        costs.append(
                            {
                                "category": "flights",
                                "amount": cheapest.price,
                                "currency": cheapest.currency,
                                "date": request.departure_date,
                                "source": "search_offer_estimate",
                            }
                        )
                else:
                    discovery = getattr(result, "data", None)
                    if discovery is not None:
                        provider_results = [*discovery.best_flights, *discovery.other_flights]
                        options["flights"] = [
                            {
                                "price": str(item.price),
                                "currency": discovery.currency,
                                "source_mode": "estimate",
                                "provider": discovery.source.provider,
                            }
                            for item in provider_results[:10]
                        ]
                        if provider_results:
                            cheapest = min(provider_results, key=lambda item: item.price)
                            costs.append(
                                {
                                    "category": "flights",
                                    "amount": cheapest.price,
                                    "currency": discovery.currency,
                                    "date": request.departure_date,
                                    "source": "search_estimate",
                                }
                            )
            except Exception as exc:
                warnings.append(
                    "Flight search failed; other itinerary research is still available."
                )
                logger.info(
                    "Itinerary flight search failed",
                    extra={"trip_id": state["trip_id"], "failure": type(exc).__name__},
                )

        if request.search_hotels:
            if destination is None or not destination.country_code:
                warnings.append(
                    "Hotel search skipped because destination country was not verified."
                )
            else:
                hotel_request = HotelSearchInput(
                    city_name=request.destination,
                    country_code=destination.country_code,
                    checkin=request.departure_date,
                    checkout=request.return_date,
                    occupancies=_occupancies(
                        request.adults, request.child_ages, request.room_count
                    ),
                    guest_nationality=request.guest_nationality,
                    currency=request.budget_currency,
                    maximum_results=10,
                    star_ratings=(
                        [float((state.get("preferences") or {}).get("preferred_hotel_rating"))]
                        if (state.get("preferences") or {}).get("preferred_hotel_rating")
                        else None
                    ),
                )
                try:
                    result = await asyncio.wait_for(
                        HotelSearchService(
                            self.providers.hotels, provider_name=self.settings.hotel_provider
                        ).search(hotel_request),
                        timeout=self.settings.provider_timeout_seconds,
                    )
                    if isinstance(result, HotelSearchResult):
                        if self.settings.hotel_provider == "liteapi" and self.session_factory:
                            async with self.session_factory() as session:
                                await store_hotel_search(
                                    session,
                                    UUID(state["user_id"]),
                                    hotel_request,
                                    result,
                                    trip_id=UUID(state["trip_id"]),
                                )
                        rates = [rate for hotel in result.hotels for rate in hotel.rates]
                        options["hotels"] = [
                            {
                                "hotel_name": hotel.hotel_name,
                                "provider_hotel_id": hotel.hotel_id,
                                "rates": [
                                    {
                                        "offer_id": rate.offer_id,
                                        "stored_offer_id": rate.verification_offer_id,
                                        "price": str(rate.total_price)
                                        if rate.total_price is not None
                                        else None,
                                        "currency": rate.currency,
                                        "expires_at": rate.expires_at.isoformat()
                                        if rate.expires_at
                                        else None,
                                        "refundable": rate.refundable,
                                        "cancellation_policies": [
                                            policy.model_dump(mode="json")
                                            for policy in rate.cancellation_policies or []
                                        ],
                                    }
                                    for rate in hotel.rates
                                ],
                                "source_mode": result.source_mode,
                            }
                            for hotel in result.hotels
                        ]
                        providers_seen["hotel_search"] = {
                            "provider": result.provider,
                            "source_mode": result.source_mode,
                            "retrieved_at": result.retrieved_at.isoformat(),
                            "warning": "Search rate, not a reservation or price guarantee.",
                        }
                        rates = [rate for rate in rates if rate.total_price is not None]
                        if rates:
                            cheapest = min(
                                rates, key=lambda item: item.total_price or Decimal("Infinity")
                            )
                            if cheapest.total_price is not None:
                                costs.append(
                                    {
                                        "category": "accommodation",
                                        "amount": cheapest.total_price,
                                        "currency": cheapest.currency,
                                        "date": request.departure_date,
                                        "source": "search_rate_estimate",
                                    }
                                )
                except Exception as exc:
                    warnings.append(
                        "Hotel search failed; other itinerary research is still available."
                    )
                    logger.info(
                        "Itinerary hotel search failed",
                        extra={"trip_id": state["trip_id"], "failure": type(exc).__name__},
                    )
        return options, costs

    async def _schedule(self, state: ItineraryState) -> dict[str, Any]:
        request = ItineraryPlanRequest.model_validate(state["request"])
        days = schedule_days(
            request,
            candidates=state.get("candidates", []),
            timezone_name=state.get("timezone_name"),
            weather_by_date=(state.get("research") or {}).get("weather_by_date", {}),
            holidays=(state.get("research") or {}).get("holidays", []),
            preserve=state.get("preserve_activities", []),
        )
        all_days = days
        target_day = state.get("target_day_number")
        if target_day is not None:
            if target_day < 1 or target_day > len(days):
                raise ValueError("Day number is outside this trip")
            days = [days[target_day - 1]]
        return {
            "days": [day.model_dump(mode="json") for day in days],
            "budget_days": [day.model_dump(mode="json") for day in all_days],
        }

    async def _budget(self, state: ItineraryState) -> dict[str, Any]:
        request = ItineraryPlanRequest.model_validate(state["request"])
        items = list(state.get("cost_items", []))
        for day in state.get("budget_days", state.get("days", [])):
            for activity in day.get("activities", []):
                if activity.get("estimated_cost") is not None:
                    items.append(
                        {
                            "category": "activities",
                            "amount": activity["estimated_cost"],
                            "currency": activity.get("currency"),
                            "date": day["date"],
                            "source": activity.get("source"),
                        }
                    )
        day_dates = [request.departure_date + timedelta(days=i) for i in range(request.day_count)]
        budget = calculate_budget(
            currency=request.budget_currency,
            traveler_count=request.traveler_count,
            day_dates=day_dates,
            budget=request.budget_amount,
            cost_items=items,
        )
        return {"budget": budget.model_dump(mode="json"), "cost_items": items}

    async def _explain(self, state: ItineraryState) -> dict[str, Any]:
        request = ItineraryPlanRequest.model_validate(state["request"])
        if not self.enable_llm:
            narrative = ItineraryNarrative(
                overview=(
                    f"A {request.day_count}-day draft for {request.destination}. "
                    "Only user-selected or provider-listed activities are included."
                ),
                recommendations=[
                    "Confirm attraction opening times directly before visiting.",
                    "Search offers are estimates and are not bookings.",
                ],
                budget_tradeoffs=[
                    "Budget totals include only known prices in the requested currency."
                ],
            )
            return {"narrative": narrative.model_dump(mode="json")}
        try:
            structured = self.model.with_structured_output(ItineraryNarrative)
            answer = await asyncio.wait_for(
                structured.ainvoke(
                    [
                        SystemMessage(
                            content=(
                                "Explain the itinerary using only supplied verified facts. "
                                "Do not add activities, prices, hours, travel times, availability, "
                                "or booking claims. "
                                "Explain that the budget is incomplete when categories are missing."
                            )
                        ),
                        HumanMessage(
                            content=str(
                                {
                                    "destination": request.destination,
                                    "interests": request.interests,
                                    "travel_style": request.travel_style,
                                    "days": state.get("days", []),
                                    "budget": state.get("budget", {}),
                                    "warnings": state.get("warnings", []),
                                }
                            )
                        ),
                    ]
                ),
                timeout=self.settings.groq_timeout_seconds,
            )
            narrative = ItineraryNarrative.model_validate(answer)
            return {"narrative": narrative.model_dump(mode="json")}
        except Exception as exc:
            logger.info(
                "Itinerary narrative unavailable",
                extra={"trip_id": state["trip_id"], "failure": type(exc).__name__},
            )
            return {
                "narrative": ItineraryNarrative(
                    overview=(
                        f"A {request.day_count}-day draft for {request.destination}. "
                        "Activities and costs remain subject to verification."
                    ),
                    recommendations=["Confirm opening times and availability before travel."],
                    budget_tradeoffs=["Unknown price categories are excluded from the subtotal."],
                ).model_dump(mode="json"),
                "warnings": [
                    *state.get("warnings", []),
                    "Personalized itinerary explanation was unavailable.",
                ],
            }

    async def _validate_output(self, state: ItineraryState) -> dict[str, Any]:
        request = ItineraryPlanRequest.model_validate(state["request"])
        validated_days = [ItineraryDay.model_validate(day) for day in state.get("days", [])]
        if state.get("target_day_number") is None and len(validated_days) != request.day_count:
            raise ValueError("Generated itinerary days do not cover the requested date range")
        return {
            "days": [item.model_dump(mode="json") for item in validated_days],
            "budget": BudgetSummary.model_validate(state["budget"]).model_dump(mode="json"),
            "narrative": ItineraryNarrative.model_validate(state["narrative"]).model_dump(
                mode="json"
            ),
        }

    async def _persist(self, state: ItineraryState) -> dict[str, Any]:
        request = ItineraryPlanRequest.model_validate(state["request"])
        user_id = UUID(state["user_id"])
        trip_id = UUID(state["trip_id"])
        warnings = list(
            dict.fromkeys([*state.get("warnings", []), *state["budget"].get("warnings", [])])
        )
        source_metadata = {
            "sources": (state.get("research") or {}).get("sources", {}),
            "travel_options": (state.get("research") or {}).get("travel_options", {}),
            "routes": (state.get("research") or {}).get("routes", []),
            "warnings": warnings,
            "last_execution_id": state["execution_id"],
        }
        async with self.session_factory() as session:
            trip = await TripRepository().get_for_user(session, user_id, trip_id)
            if trip is None:
                raise ValueError("Trip not found")
            if state.get("mode") != "plan":
                current, _ = await ItineraryRepository().list_for_trip(
                    session, user_id, trip_id, limit=100
                )
                current_by_day = {item.day_number: item for item in current}
                target_day = state.get("target_day_number")
                scheduled_days = [ItineraryDay.model_validate(day) for day in state.get("days", [])]
                if target_day is not None:
                    merged = []
                    for day_number, existing in current_by_day.items():
                        merged.append(
                            scheduled_days[0]
                            if day_number == target_day
                            else ItineraryDay(
                                day_number=existing.day_number,
                                date=existing.date,
                                title=existing.title,
                                description=existing.description,
                                activities=existing.activities,
                                estimated_cost=existing.estimated_cost,
                            )
                        )
                    scheduled_days = sorted(merged, key=lambda item: item.day_number)
            else:
                scheduled_days = [ItineraryDay.model_validate(day) for day in state.get("days", [])]
            version = (
                await ItineraryRepository().latest_version_for_trip(session, user_id, trip_id) + 1
            )
            if state.get("mode") != "plan":
                # Preserve existing confirmed booking records and existing user-approved activities.
                prior_source = trip.source_metadata or {}
                history = list(prior_source.get("version_history", []))
                history.append(
                    {
                        "version": version,
                        "changed_at": datetime.now(UTC).isoformat(),
                        "mode": state["mode"],
                    }
                )
                source_metadata["version_history"] = history[-50:]
            else:
                source_metadata["version_history"] = [
                    {
                        "version": version,
                        "changed_at": datetime.now(UTC).isoformat(),
                        "mode": "plan",
                    }
                ]

            trip.origin = request.origin
            trip.destination = request.destination
            trip.departure_date = request.departure_date
            trip.return_date = request.return_date
            trip.travelers_count = request.traveler_count
            trip.currency = request.budget_currency
            trip.estimated_budget = request.budget_amount
            trip.status = TripStatus.PLANNED
            trip.planning_data = {
                "request": request.model_dump(mode="json"),
                "preferences": state.get("preferences", {}),
                "additional_instructions": request.additional_instructions,
            }
            trip.budget_summary = state["budget"]
            trip.source_metadata = source_metadata
            for day in scheduled_days:
                session.add(
                    Itinerary(
                        trip_id=trip_id,
                        day_number=day.day_number,
                        version=version,
                        date=day.date,
                        title=day.title,
                        description=day.description,
                        activities=[item.model_dump(mode="json") for item in day.activities],
                        estimated_cost=day.estimated_cost,
                        considerations=day.considerations,
                    )
                )
            await session.commit()
            result = ItineraryPlanResponse(
                trip_id=trip_id,
                status=trip.status,
                version=version,
                origin=trip.origin,
                destination=trip.destination,
                departure_date=trip.departure_date,
                return_date=trip.return_date,
                traveler_count=trip.travelers_count,
                itinerary=scheduled_days,
                budget=BudgetSummary.model_validate(state["budget"]),
                overview=state["narrative"]["overview"],
                recommendations=state["narrative"].get("recommendations", []),
                warnings=warnings,
                source_metadata=source_metadata,
            )
            return {"result": result.model_dump(mode="json")}


class ItineraryPlanningService:
    """Owned trip CRUD and plan regeneration facade around the workflow graph."""

    def __init__(
        self,
        workflow: ItineraryWorkflow,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        self.workflow = workflow
        self.session_factory = session_factory
        self.trips = TripRepository()
        self.itineraries = ItineraryRepository()

    async def plan(self, *, user_id: UUID, request: ItineraryPlanRequest) -> ItineraryPlanResponse:
        async with self.session_factory() as session:
            trip = await self.trips.create_for_user(
                session,
                user_id=user_id,
                values={
                    "name": f"{request.destination} trip",
                    "origin": request.origin,
                    "destination": request.destination,
                    "departure_date": request.departure_date,
                    "return_date": request.return_date,
                    "travelers_count": request.traveler_count,
                    "currency": request.budget_currency,
                    "estimated_budget": request.budget_amount,
                    "status": TripStatus.DRAFT,
                },
            )
            await session.commit()
            trip_id = trip.id
        return await self.workflow.run(user_id=user_id, trip_id=trip_id, request=request)

    async def list_trips(
        self, user_id: UUID, *, offset: int = 0, limit: int = 50
    ) -> tuple[list[Trip], int]:
        async with self.session_factory() as session:
            return await self.trips.list_for_user(session, user_id, offset=offset, limit=limit)

    async def get_trip(self, user_id: UUID, trip_id: UUID) -> Trip | None:
        async with self.session_factory() as session:
            return await self.trips.get_for_user(session, user_id, trip_id)

    async def get_itinerary(
        self, user_id: UUID, trip_id: UUID
    ) -> tuple[Trip, list[Itinerary]] | None:
        async with self.session_factory() as session:
            trip = await self.trips.get_for_user(session, user_id, trip_id)
            if trip is None:
                return None
            days, _ = await self.itineraries.list_for_trip(session, user_id, trip_id, limit=100)
            return trip, days

    async def regenerate(
        self,
        *,
        user_id: UUID,
        trip_id: UUID,
        request: ItineraryPlanRequest | None = None,
        day_number: int | None = None,
    ) -> ItineraryPlanResponse:
        async with self.session_factory() as session:
            trip = await self.trips.get_for_user(session, user_id, trip_id)
            if trip is None:
                raise LookupError("Trip not found")
            stored = (trip.planning_data or {}).get("request")
            if stored is None and request is None:
                raise ValueError("Trip does not have saved planning requirements")
            previous = ItineraryPlanRequest.model_validate(stored) if stored else request
            if request is not None:
                previous = request
            assert previous is not None
            current, _ = await self.itineraries.list_for_trip(session, user_id, trip_id, limit=100)
            if day_number is not None and not any(
                item.day_number == day_number for item in current
            ):
                raise ValueError("Day number is outside this trip")
            preserve: list[dict[str, Any]] = []
            for day in current:
                if day_number is not None and day.day_number != day_number:
                    continue
                for item in day.activities or []:
                    if item.get("user_approved") or item.get("confirmed_booking_id"):
                        preserve.append({**item, "preferred_date": day.date.isoformat()})
            await session.commit()
        return await self.workflow.run(
            user_id=user_id,
            trip_id=trip_id,
            request=previous,
            mode="regenerate_day" if day_number is not None else "regenerate",
            preserve_activities=preserve,
            target_day_number=day_number,
        )

    async def modify(
        self,
        *,
        user_id: UUID,
        trip_id: UUID,
        patch: Any,
    ) -> ItineraryPlanResponse:
        if patch.departure_date is not None or patch.return_date is not None:
            async with self.session_factory() as session:
                trip = await self.trips.get_for_user(session, user_id, trip_id)
                if trip is None:
                    raise LookupError("Trip not found")
                confirmed_flight = await session.scalar(
                    select(FlightBooking.id).where(
                        FlightBooking.trip_id == trip_id,
                        FlightBooking.booking_status == "confirmed",
                    )
                )
                confirmed_hotel = await session.scalar(
                    select(HotelBooking.id).where(
                        HotelBooking.trip_id == trip_id,
                        HotelBooking.booking_status == "confirmed",
                    )
                )
                if confirmed_flight or confirmed_hotel:
                    raise ValueError(
                        "Travel dates cannot change while a confirmed booking is attached"
                    )
                data = dict((trip.planning_data or {}).get("request", {}))
                data["departure_date"] = (patch.departure_date or trip.departure_date).isoformat()
                data["return_date"] = (patch.return_date or trip.return_date).isoformat()
                if patch.budget_amount is not None:
                    data["budget_amount"] = str(patch.budget_amount)
                    data["budget_currency"] = patch.budget_currency or trip.currency
                request = ItineraryPlanRequest.model_validate(data)
                await session.commit()
            return await self.regenerate(user_id=user_id, trip_id=trip_id, request=request)

        async with self.session_factory() as session:
            trip = await self.trips.get_for_user(session, user_id, trip_id)
            if trip is None:
                raise LookupError("Trip not found")
            current, _ = await self.itineraries.list_for_trip(session, user_id, trip_id, limit=100)
            if not current:
                raise ValueError("Trip has no saved itinerary")
            request = ItineraryPlanRequest.model_validate((trip.planning_data or {})["request"])
            dates = {day.day_number: day.date for day in current}
            day_activities = {
                day.day_number: [dict(item) for item in day.activities or []] for day in current
            }
            for change in patch.changes:
                if change.day_number not in day_activities:
                    raise ValueError("Day number is outside this trip")
                activities = day_activities[change.day_number]
                index = (
                    next(
                        (
                            i
                            for i, item in enumerate(activities)
                            if item.get("activity_id") == change.activity_id
                        ),
                        None,
                    )
                    if change.action in {"remove", "replace"}
                    else None
                )
                if change.action in {"remove", "replace"} and index is None:
                    raise ValueError("Activity was not found in this itinerary")
                if index is not None and (
                    activities[index].get("confirmed_booking_id")
                    or activities[index].get("verification_status") == "confirmed"
                ):
                    raise ValueError("A confirmed booking cannot be removed or replaced")
                if change.action == "remove":
                    activities.pop(index)
                else:
                    selected = change.activity.model_dump(mode="json") if change.activity else {}
                    selected.update(
                        {
                            "preferred_date": dates[change.day_number].isoformat(),
                            "kind": "user_selected",
                            "user_approved": True,
                        }
                    )
                    if index is None:
                        activities.append(selected)
                    else:
                        activities[index] = selected
            modified_request = request.model_copy(
                update={
                    "budget_amount": patch.budget_amount
                    if patch.budget_amount is not None
                    else request.budget_amount,
                    "budget_currency": patch.budget_currency or request.budget_currency,
                    "selected_activities": [],
                }
            )
            updated_days = [
                schedule_existing_day(modified_request, day_number, activities)
                for day_number, activities in sorted(day_activities.items())
            ]
            cost_items = []
            for day in updated_days:
                for activity in day.activities:
                    if activity.estimated_cost is not None:
                        cost_items.append(
                            {
                                "category": "activities",
                                "amount": activity.estimated_cost,
                                "currency": activity.currency,
                                "date": day.date,
                                "source": activity.source,
                            }
                        )
            confirmed_flights = (
                await session.scalars(
                    select(FlightBooking).where(
                        FlightBooking.user_id == user_id,
                        FlightBooking.trip_id == trip_id,
                        FlightBooking.booking_status == "confirmed",
                    )
                )
            ).all()
            confirmed_hotels = (
                await session.scalars(
                    select(HotelBooking).where(
                        HotelBooking.user_id == user_id,
                        HotelBooking.trip_id == trip_id,
                        HotelBooking.booking_status == "confirmed",
                    )
                )
            ).all()
            for booking in [*confirmed_flights, *confirmed_hotels]:
                cost_items.append(
                    {
                        "category": "flights"
                        if isinstance(booking, FlightBooking)
                        else "accommodation",
                        "amount": booking.total_amount,
                        "currency": booking.currency,
                        "date": request.departure_date,
                        "confirmed": True,
                        "source": "owned_confirmed_booking",
                    }
                )
            source_metadata = dict(trip.source_metadata or {})
            travel_options = source_metadata.get("travel_options", {})
            priced_flights = [
                item for item in travel_options.get("flights", []) if item.get("price") is not None
            ]
            if priced_flights and not confirmed_flights:
                cheapest = min(priced_flights, key=lambda item: Decimal(str(item["price"])))
                cost_items.append(
                    {
                        "category": "flights",
                        "amount": cheapest["price"],
                        "currency": cheapest.get("currency"),
                        "date": modified_request.departure_date,
                        "source": "stored_search_offer_estimate",
                    }
                )
            priced_hotels = [
                rate
                for hotel in travel_options.get("hotels", [])
                for rate in hotel.get("rates", [])
                if rate.get("price") is not None
            ]
            if priced_hotels and not confirmed_hotels:
                cheapest = min(priced_hotels, key=lambda item: Decimal(str(item["price"])))
                cost_items.append(
                    {
                        "category": "accommodation",
                        "amount": cheapest["price"],
                        "currency": cheapest.get("currency"),
                        "date": modified_request.departure_date,
                        "source": "stored_search_rate_estimate",
                    }
                )
            budget = calculate_budget(
                currency=modified_request.budget_currency,
                traveler_count=modified_request.traveler_count,
                day_dates=[
                    modified_request.departure_date + timedelta(days=i)
                    for i in range(modified_request.day_count)
                ],
                budget=modified_request.budget_amount,
                cost_items=cost_items,
            )
            version = await self.itineraries.latest_version_for_trip(session, user_id, trip_id) + 1
            trip.origin = modified_request.origin
            trip.destination = modified_request.destination
            trip.departure_date = modified_request.departure_date
            trip.return_date = modified_request.return_date
            trip.travelers_count = modified_request.traveler_count
            trip.currency = modified_request.budget_currency
            trip.estimated_budget = modified_request.budget_amount
            trip.planning_data = {
                **(trip.planning_data or {}),
                "request": modified_request.model_dump(mode="json"),
            }
            trip.budget_summary = budget.model_dump(mode="json")
            source_metadata["version_history"] = [
                *(source_metadata.get("version_history", [])),
                {"version": version, "changed_at": datetime.now(UTC).isoformat(), "mode": "modify"},
            ][-50:]
            trip.source_metadata = source_metadata
            for day in updated_days:
                session.add(
                    Itinerary(
                        trip_id=trip_id,
                        day_number=day.day_number,
                        version=version,
                        date=day.date,
                        title=day.title,
                        description=day.description,
                        activities=[item.model_dump(mode="json") for item in day.activities],
                        estimated_cost=day.estimated_cost,
                        considerations=day.considerations,
                    )
                )
            await session.commit()
            return ItineraryPlanResponse(
                trip_id=trip_id,
                status=trip.status,
                version=version,
                origin=trip.origin,
                destination=trip.destination,
                departure_date=trip.departure_date,
                return_date=trip.return_date,
                traveler_count=trip.travelers_count,
                itinerary=updated_days,
                budget=budget,
                overview="Itinerary updated using the requested changes.",
                recommendations=["Verify opening times and availability before visiting."],
                warnings=budget.warnings,
                source_metadata=source_metadata,
            )

    async def get_budget(self, user_id: UUID, trip_id: UUID) -> dict[str, Any] | None:
        async with self.session_factory() as session:
            trip = await self.trips.get_for_user(session, user_id, trip_id)
            if trip is None:
                return None
            return {
                "trip_id": trip.id,
                "budget": trip.budget_summary,
                "source_metadata": trip.source_metadata,
            }


def _apply_preferences(
    request: ItineraryPlanRequest, preferences: dict[str, Any]
) -> ItineraryPlanRequest:
    updates: dict[str, Any] = {}
    if request.travel_style is None and preferences.get("preferred_travel_style"):
        updates["travel_style"] = preferences["preferred_travel_style"]
    if not request.dietary_preferences and preferences.get("dietary_preferences"):
        updates["dietary_preferences"] = preferences["dietary_preferences"]
    if not request.accessibility_requirements and preferences.get("accessibility_requirements"):
        updates["accessibility_requirements"] = preferences["accessibility_requirements"]
    if not updates:
        return request
    return request.model_copy(update=updates)


def _source_data(result: Any) -> dict[str, Any]:
    source = getattr(result, "source", None)
    if source is None:
        data = getattr(result, "data", None)
        source = getattr(data, "source", None)
    return {
        "provider": getattr(result, "provider", None),
        "source": source.model_dump(mode="json") if source is not None else None,
        "warnings": getattr(result, "warnings", []),
    }


def _rank_attractions(places: list[Any], interests: list[str]) -> list[Any]:
    keywords = [item.casefold() for item in interests]
    if not keywords:
        return places
    return sorted(
        places,
        key=lambda place: (
            -sum(key in f"{place.name} {' '.join(place.categories)}".casefold() for key in keywords)
        ),
    )


def _occupancies(adults: int, ages: list[int], rooms: int) -> list[HotelOccupancy]:
    result: list[HotelOccupancy] = []
    for room in range(rooms):
        room_adults = adults // rooms + int(room < adults % rooms)
        room_children = ages[room::rooms]
        if room_adults == 0:
            room_adults = 1
        result.append(HotelOccupancy(adults=room_adults, children=room_children))
    return result
