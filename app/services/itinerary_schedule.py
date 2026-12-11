"""Deterministic daily activity scheduling with explicit time and data confidence."""

from __future__ import annotations

import math
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.schemas.itinerary_planning import Activity, ItineraryDay, ItineraryPlanRequest

MAX_DAILY_ACTIVITIES = 3
DEFAULT_ACTIVITY_MINUTES = 60
TRAVEL_BUFFER_MINUTES = 30
LUNCH_BREAK_MINUTES = 60
DAY_START = time(9, 0)
DAY_END = time(18, 0)


def distance_meters(first: tuple[float, float], second: tuple[float, float]) -> float:
    """Return straight-line distance for ordering nearby activities, not route time."""
    lat1, lon1 = map(math.radians, first)
    lat2, lon2 = map(math.radians, second)
    delta_lat = lat2 - lat1
    delta_lon = lon2 - lon1
    value = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lon / 2) ** 2
    )
    return 6_371_000 * 2 * math.asin(math.sqrt(value))


def schedule_days(
    request: ItineraryPlanRequest,
    *,
    candidates: list[dict[str, Any]],
    timezone_name: str | None,
    weather_by_date: dict[str, dict[str, Any]] | None = None,
    holidays: list[dict[str, Any]] | None = None,
    preserve: list[dict[str, Any]] | None = None,
) -> list[ItineraryDay]:
    """Create conflict-free day plans; no opening times or availability are inferred."""
    tz_name = timezone_name or request.timezone_name
    try:
        tz = ZoneInfo(tz_name) if tz_name else UTC
        timezone_verified = bool(tz_name)
    except ZoneInfoNotFoundError:
        tz_name = None
        tz = UTC
        timezone_verified = False
    weather_by_date = weather_by_date or {}
    holiday_dates = {
        str(item.get("date")): str(item.get("name") or "public holiday")
        for item in (holidays or [])
    }
    date_by_day = [
        request.departure_date + timedelta(days=offset) for offset in range(request.day_count)
    ]

    chosen: dict[date, list[dict[str, Any]]] = {day: [] for day in date_by_day}
    selected_input = [*(preserve or [])]
    for activity in request.selected_activities:
        item = activity.model_dump(mode="json")
        item.update(
            kind="user_selected",
            user_approved=True,
            verification_status="user_selected",
        )
        selected_input.append(item)
    deduplicated: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(selected_input):
        item = dict(item)
        key = str(item.get("activity_id") or f"anonymous:{index}")
        deduplicated[key] = item
    for item in deduplicated.values():
        parsed_date = _parse_date(item.get("preferred_date") or item.get("date"))
        if parsed_date is not None and parsed_date not in chosen:
            raise ValueError("A selected activity date must fall within the trip dates")
        target_date = parsed_date or _next_available_day(chosen, date_by_day)
        if target_date is None:
            raise ValueError("The trip has no day available for all user-selected activities")
        selected = dict(item)
        selected.setdefault(
            "kind",
            "user_selected"
            if item.get("user_approved") or item.get("verification_status") == "user_selected"
            else "provider",
        )
        if not selected.get("activity_id"):
            identity = f"{selected.get('name')}|{target_date}|{len(chosen[target_date])}"
            selected["activity_id"] = f"user:{uuid.uuid5(uuid.NAMESPACE_URL, identity)}"
        chosen[target_date].append(selected)

    remaining = list(candidates)
    for day_index, current_date in enumerate(date_by_day):
        current = chosen[current_date]
        daily_cap = 2 if day_index in {0, len(date_by_day) - 1} else MAX_DAILY_ACTIVITIES
        # Explicitly selected items are retained even if they exceed the provider activity cap.
        while len(current) < daily_cap and remaining:
            anchor = next(
                (
                    (float(item["latitude"]), float(item["longitude"]))
                    for item in reversed(current)
                    if item.get("latitude") is not None and item.get("longitude") is not None
                ),
                None,
            )
            index = _nearest_candidate_index(remaining, anchor)
            current.append({**remaining.pop(index), "kind": "provider"})

    result: list[ItineraryDay] = []
    for day_number, current_date in enumerate(date_by_day, start=1):
        items = chosen[current_date]
        if len(items) > 10:
            raise ValueError("A day cannot contain more than ten user-selected activities")
        activities = _schedule_one_day(items, current_date, tz, tz_name, timezone_verified)
        considerations: list[str] = []
        forecast = weather_by_date.get(current_date.isoformat())
        if forecast:
            precipitation = forecast.get("precipitation_sum")
            if precipitation is not None and precipitation >= 2:
                considerations.append(
                    "Forecast reports precipitation; venue suitability is unknown. "
                    "Review outdoor plans."
                )
            else:
                considerations.append(
                    "A provider forecast is available; check conditions before outdoor plans."
                )
        holiday_name = holiday_dates.get(current_date.isoformat())
        if holiday_name:
            considerations.append(
                f"A public holiday record ({holiday_name}) applies; "
                "opening hours were not verified."
            )
        if not timezone_verified:
            considerations.append(
                "Times are UTC estimates because no destination timezone was verified."
            )
        if len(activities) < MAX_DAILY_ACTIVITIES:
            considerations.append("Unscheduled time is intentionally left free.")
        estimated = [
            item.estimated_cost
            for item in activities
            if item.estimated_cost is not None and item.currency == request.budget_currency
        ]
        result.append(
            ItineraryDay(
                day_number=day_number,
                date=current_date,
                title=f"{request.destination} · Day {day_number}",
                description="Provider-listed and user-selected activities are scheduled below.",
                activities=activities,
                estimated_cost=sum(estimated, start=0),
                considerations=considerations,
            )
        )
    return result


def schedule_existing_day(
    request: ItineraryPlanRequest,
    day_number: int,
    activities: list[dict[str, Any]],
) -> ItineraryDay:
    """Revalidate a user-edited day without researching or rescheduling other days."""
    if day_number < 1 or day_number > request.day_count:
        raise ValueError("Day number is outside this trip")
    current_date = request.departure_date + timedelta(days=day_number - 1)
    timezone_name = request.timezone_name or next(
        (item.get("timezone_name") for item in activities if item.get("timezone_name")), None
    )
    try:
        tz = ZoneInfo(timezone_name) if timezone_name else UTC
    except ZoneInfoNotFoundError:
        tz = UTC
        timezone_name = None
    timezone_verified = timezone_name is not None
    rows = [dict(item) for item in activities]
    normalized = _schedule_one_day(rows, current_date, tz, timezone_name, timezone_verified)
    estimated = [
        item.estimated_cost
        for item in normalized
        if item.estimated_cost is not None and item.currency == request.budget_currency
    ]
    return ItineraryDay(
        day_number=day_number,
        date=current_date,
        title=f"{request.destination} · Day {day_number}",
        description="Updated day; only this day's activities were changed.",
        activities=normalized,
        estimated_cost=sum(estimated, start=0),
        considerations=(
            []
            if timezone_verified
            else ["Times are UTC estimates because no destination timezone was verified."]
        ),
    )


def _schedule_one_day(
    items: list[dict[str, Any]],
    current_date: date,
    tz: ZoneInfo | Any,
    tz_name: str | None,
    timezone_verified: bool,
) -> list[Activity]:
    scheduled: list[Activity] = []
    cursor = datetime.combine(current_date, DAY_START, tzinfo=tz)
    user_slots: list[tuple[datetime, datetime]] = []
    normalized: list[tuple[dict[str, Any], datetime | None]] = []
    for item in items:
        preferred = item.get("preferred_start_time")
        if preferred is None and item.get("start_at") is not None:
            preferred = item["start_at"]
        start = (
            datetime.combine(current_date, _parse_time(preferred, tz), tzinfo=tz)
            if preferred
            else None
        )
        normalized.append((item, start))
    normalized.sort(
        key=lambda pair: pair[1] or datetime.combine(current_date, DAY_START, tzinfo=tz)
    )

    for item, preferred_start in normalized:
        duration = int(item.get("duration_minutes") or DEFAULT_ACTIVITY_MINUTES)
        start = preferred_start or cursor
        if preferred_start is None and len(scheduled) == 2:
            start += timedelta(minutes=LUNCH_BREAK_MINUTES)
        end = start + timedelta(minutes=duration)
        if (
            start.timetz().replace(tzinfo=None) < DAY_START
            or end.timetz().replace(tzinfo=None) > DAY_END
        ):
            raise ValueError(
                "Selected activities do not fit within the 09:00–18:00 planning window"
            )
        if any(start < old_end and end > old_start for old_start, old_end in user_slots):
            raise ValueError("User-selected activities overlap; resolve the conflict to continue")
        user_slots.append((start, end))
        cursor = max(cursor, end + timedelta(minutes=TRAVEL_BUFFER_MINUTES))
        is_selected = (
            item.get("kind") == "user_selected"
            or item.get("verification_status") == "user_selected"
        )
        scheduled.append(
            Activity(
                activity_id=str(item.get("activity_id") or item.get("provider_id")),
                name=str(item.get("name") or "Selected activity"),
                description=item.get("description"),
                location=item.get("location"),
                latitude=item.get("latitude"),
                longitude=item.get("longitude"),
                start_at=start,
                end_at=end,
                duration_minutes=duration,
                duration_is_estimate=bool(item.get("duration_is_estimate", not is_selected)),
                estimated_cost=item.get("estimated_cost"),
                currency=item.get("currency"),
                category=str(item.get("category") or "unspecified"),
                source="user_selected" if is_selected else str(item.get("source") or "provider"),
                source_url=item.get("source_url"),
                booking_requirement=item.get("booking_requirement", "none"),
                verification_status="user_selected" if is_selected else "provider_listed",
                user_approved=bool(item.get("user_approved", is_selected)),
                confirmed_booking_id=item.get("confirmed_booking_id"),
                timezone_name=tz_name,
                timezone_verified=timezone_verified,
                time_basis=("user_timezone" if tz_name and timezone_verified else "utc_estimate"),
            )
        )
    return scheduled


def _nearest_candidate_index(
    candidates: list[dict[str, Any]], anchor: tuple[float, float] | None
) -> int:
    if anchor is None:
        return 0
    ranked = [
        (
            distance_meters(anchor, (float(item["latitude"]), float(item["longitude"]))),
            index,
        )
        for index, item in enumerate(candidates)
        if item.get("latitude") is not None and item.get("longitude") is not None
    ]
    return min(ranked)[1] if ranked else 0


def _next_available_day(chosen: dict[date, list[dict[str, Any]]], days: list[date]) -> date | None:
    return next((day for day in days if len(chosen[day]) < MAX_DAILY_ACTIVITIES), None)


def _nearest_available_day(
    chosen: dict[date, list[dict[str, Any]]], days: list[date], target: date | None
) -> date | None:
    if target is None:
        return _next_available_day(chosen, days)
    available = [day for day in days if len(chosen[day]) < MAX_DAILY_ACTIVITIES]
    return min(available, key=lambda day: abs((day - target).days)) if available else None


def _parse_date(value: Any) -> date | None:
    if value is None:
        return None
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def _parse_time(value: Any, tz: Any) -> time:
    if value is None:
        return DAY_START
    if isinstance(value, datetime):
        return value.astimezone(tz).timetz().replace(tzinfo=None)
    text = str(value)
    if "T" in text:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(tz).time()
    return value if isinstance(value, time) else time.fromisoformat(text)
