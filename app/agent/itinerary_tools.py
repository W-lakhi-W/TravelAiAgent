"""Register authenticated, user-scoped itinerary planning tools."""

from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.registry import AgentContext, ToolDefinition, ToolRegistry
from app.schemas.itinerary_planning import ItineraryPatchRequest, ItineraryPlanRequest
from app.services.itinerary_planner import ItineraryPlanningService


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlanTripArgs(_Args):
    planning_request: ItineraryPlanRequest


class TripArgs(_Args):
    trip_id: UUID


class ModifyItineraryArgs(TripArgs):
    changes: ItineraryPatchRequest


class RegenerateDayArgs(TripArgs):
    day_number: int


def register_itinerary_tools(
    registry: ToolRegistry,
    planner: ItineraryPlanningService,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async def plan_trip(context: AgentContext, args: PlanTripArgs) -> dict[str, Any]:
        result = await planner.plan(user_id=context.user_id, request=args.planning_request)
        return result.model_dump(mode="json")

    async def get_itinerary(context: AgentContext, args: TripArgs) -> dict[str, Any]:
        result = await planner.get_itinerary(context.user_id, args.trip_id)
        if result is None:
            return {"found": False}
        trip, days = result
        return {
            "found": True,
            "trip_id": str(trip.id),
            "itinerary": [day.model_dump(mode="json") for day in days],
        }

    async def modify_itinerary(context: AgentContext, args: ModifyItineraryArgs) -> dict[str, Any]:
        result = await planner.modify(
            user_id=context.user_id, trip_id=args.trip_id, patch=args.changes
        )
        return result.model_dump(mode="json")

    async def regenerate_day(context: AgentContext, args: RegenerateDayArgs) -> dict[str, Any]:
        result = await planner.regenerate(
            user_id=context.user_id, trip_id=args.trip_id, day_number=args.day_number
        )
        return result.model_dump(mode="json")

    async def get_budget(context: AgentContext, args: TripArgs) -> dict[str, Any]:
        result = await planner.get_budget(context.user_id, args.trip_id)
        return result or {"found": False}

    async def get_destination_research(context: AgentContext, args: TripArgs) -> dict[str, Any]:
        async with session_factory() as session:
            from app.db.repositories import TripRepository

            trip = await TripRepository().get_for_user(session, context.user_id, args.trip_id)
            if trip is None:
                return {"found": False}
            return {
                "found": True,
                "destination": trip.destination,
                "source_metadata": trip.source_metadata or {},
            }

    definitions = [
        (
            "plan_trip_itinerary",
            "Plan a trip from explicit details. Returns a draft, sources, and a known-cost budget. "
            "Flight and hotel searches are opt-in.",
            PlanTripArgs,
            plan_trip,
        ),
        (
            "get_trip_itinerary",
            "Read the authenticated user's saved itinerary for a trip.",
            TripArgs,
            get_itinerary,
        ),
        (
            "modify_trip_itinerary",
            "Apply activity and budget edits. Confirmed bookings are protected from removal.",
            ModifyItineraryArgs,
            modify_itinerary,
        ),
        (
            "regenerate_trip_day",
            "Regenerate one day while preserving other saved days and confirmed booking records.",
            RegenerateDayArgs,
            regenerate_day,
        ),
        (
            "get_trip_budget",
            "Read the known-cost budget summary for an owned trip.",
            TripArgs,
            get_budget,
        ),
        (
            "get_destination_research",
            "Read saved provider sources and travel-option research for an owned trip.",
            TripArgs,
            get_destination_research,
        ),
    ]
    for name, description, model, handler in definitions:
        registry.register(ToolDefinition(name, description, model, handler))
