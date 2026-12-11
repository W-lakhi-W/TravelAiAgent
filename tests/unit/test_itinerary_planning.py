from datetime import date, time, timedelta
from decimal import Decimal

import pytest

from app.schemas.itinerary_planning import ItineraryPlanRequest, SelectedActivity
from app.services.itinerary_schedule import schedule_days
from app.services.travel_budget import calculate_budget


def planning_request(**updates):
    tomorrow = date.today() + timedelta(days=1)
    values = {
        "origin": "Delhi",
        "destination": "Jaipur",
        "departure_date": tomorrow,
        "return_date": tomorrow + timedelta(days=2),
        "budget_amount": Decimal("1000.00"),
        "budget_currency": "USD",
    }
    values.update(updates)
    return ItineraryPlanRequest.model_validate(values)


def test_user_selected_activities_are_marked_and_scheduled_in_destination_timezone():
    request = planning_request(
        timezone_name="Asia/Kolkata",
        selected_activities=[
            SelectedActivity(name="Museum", preferred_date=date.today() + timedelta(days=1))
        ],
    )

    days = schedule_days(request, candidates=[], timezone_name=None)

    assert days[0].activities[0].name == "Museum"
    assert days[0].activities[0].user_approved is True
    assert days[0].activities[0].verification_status == "user_selected"
    assert days[0].activities[0].start_at.hour == 9
    assert days[0].activities[0].timezone_verified is True


def test_scheduler_rejects_selected_activity_dates_outside_trip():
    request = planning_request(
        selected_activities=[
            SelectedActivity(name="Outside", preferred_date=date.today() + timedelta(days=50))
        ]
    )

    with pytest.raises(ValueError, match="within the trip dates"):
        schedule_days(request, candidates=[], timezone_name=None)


def test_scheduler_rejects_overlapping_user_selected_activities():
    trip_date = date.today() + timedelta(days=1)
    request = planning_request(
        departure_date=trip_date,
        return_date=trip_date + timedelta(days=1),
        selected_activities=[
            SelectedActivity(
                name="First",
                preferred_date=trip_date,
                preferred_start_time=time(10),
                duration_minutes=120,
            ),
            SelectedActivity(
                name="Second",
                preferred_date=trip_date,
                preferred_start_time=time(11),
                duration_minutes=60,
            ),
        ],
    )

    with pytest.raises(ValueError, match="overlap"):
        schedule_days(request, candidates=[], timezone_name="UTC")


def test_budget_uses_decimal_and_excludes_currency_mismatch_without_conversion():
    summary = calculate_budget(
        currency="USD",
        traveler_count=2,
        day_dates=[date(2030, 1, 1)],
        budget=Decimal("100.00"),
        cost_items=[
            {
                "category": "activities",
                "amount": "12.35",
                "currency": "USD",
                "date": date(2030, 1, 1),
            },
            {"category": "flights", "amount": "50.00", "currency": "EUR", "date": date(2030, 1, 1)},
        ],
    )

    assert summary.estimated_total == Decimal("12.35")
    assert summary.per_person_estimate == Decimal("6.18")
    assert summary.categories["flights"] is None
    assert "flights" in summary.missing_categories
    assert summary.daily_totals["2030-01-01"] == Decimal("12.35")
    assert any("no exchange rate" in warning for warning in summary.warnings)
