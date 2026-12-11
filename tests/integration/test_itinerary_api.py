from datetime import date, timedelta
from uuid import uuid4


def _token(client, label: str) -> str:
    email = f"itinerary-{label}-{uuid4().hex}@example.test"
    password = "StrongPass123!"
    assert (
        client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": password, "full_name": "Itinerary User"},
        ).status_code
        == 201
    )
    response = client.post("/api/v1/auth/login", data={"username": email, "password": password})
    assert response.status_code == 200
    return response.json()["access_token"]


def test_trip_planning_budget_versioning_and_user_ownership(client):
    owner_headers = {"Authorization": f"Bearer {_token(client, 'owner')}"}
    other_headers = {"Authorization": f"Bearer {_token(client, 'other')}"}
    departure = date.today() + timedelta(days=5)
    request = {
        "origin": "Delhi",
        "destination": "Jaipur",
        "departure_date": departure.isoformat(),
        "return_date": (departure + timedelta(days=2)).isoformat(),
        "budget_amount": "500.00",
        "budget_currency": "USD",
        "selected_activities": [
            {
                "name": "City museum",
                "preferred_date": departure.isoformat(),
                "estimated_cost": "12.50",
                "currency": "USD",
            }
        ],
    }

    planned = client.post("/api/v1/trips/plan", headers=owner_headers, json=request)
    assert planned.status_code == 200, planned.text
    plan = planned.json()
    trip_id = plan["trip_id"]
    assert plan["version"] == 1
    assert len(plan["itinerary"]) == 3
    assert plan["budget"]["estimated_total"] == "12.50"
    assert plan["itinerary"][0]["activities"][0]["verification_status"] == "user_selected"

    budget_edit = client.patch(
        f"/api/v1/trips/{trip_id}/itinerary",
        headers=owner_headers,
        json={"budget_amount": "600.00"},
    )
    assert budget_edit.status_code == 200, budget_edit.text
    assert budget_edit.json()["version"] == 2
    assert budget_edit.json()["budget"]["estimated_total"] == "12.50"

    fetched = client.get(f"/api/v1/trips/{trip_id}/itinerary", headers=owner_headers)
    assert fetched.status_code == 200
    assert fetched.json()["version"] == 2
    assert len(fetched.json()["itinerary"]) == 3
    assert client.get(f"/api/v1/trips/{trip_id}", headers=other_headers).status_code == 404
    assert client.get(f"/api/v1/trips/{trip_id}/budget", headers=other_headers).status_code == 404
