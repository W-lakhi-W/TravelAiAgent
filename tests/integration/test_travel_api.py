"""Authenticated provider endpoints use the offline mock registry by default."""

import uuid


def _token(client):
    email = f"travel-{uuid.uuid4().hex}@example.com"
    password = "Travel-api-test-52!"
    assert (
        client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": password, "full_name": "Travel Test"},
        ).status_code
        == 201
    )
    response = client.post("/api/v1/auth/login", data={"username": email, "password": password})
    assert response.status_code == 200
    return response.json()["access_token"]


def test_travel_information_routes_require_auth_and_return_mock_sources(client):
    paths = (
        ("/api/v1/travel/weather?latitude=48.8&longitude=2.3", "GET"),
        ("/api/v1/travel/geocode?query=Paris", "GET"),
        ("/api/v1/travel/reverse-geocode?latitude=48.8&longitude=2.3", "GET"),
        ("/api/v1/travel/attractions?latitude=48.8&longitude=2.3", "GET"),
        ("/api/v1/travel/holidays/FR/2027", "GET"),
    )
    for path, _method in paths:
        assert client.get(path).status_code == 401

    headers = {"Authorization": f"Bearer {_token(client)}"}
    for path, _method in paths:
        response = client.get(path, headers=headers)
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["provider"] == "mock"
        assert payload["source"]["provider"] == "mock"
        assert payload["warnings"]


def test_travel_routes_validate_coordinates_country_and_year(client):
    headers = {"Authorization": f"Bearer {_token(client)}"}
    assert (
        client.get("/api/v1/travel/weather?latitude=91&longitude=0", headers=headers).status_code
        == 422
    )
    assert client.get("/api/v1/travel/geocode?query=x", headers=headers).status_code == 422
    assert client.get("/api/v1/travel/holidays/USA/2027", headers=headers).status_code == 422
    assert client.get("/api/v1/travel/holidays/FR/0", headers=headers).status_code == 422


def test_flight_search_requires_auth_and_mock_mode_returns_no_fabricated_offers(client):
    path = "/api/v1/flights/search"
    payload = {
        "origin": "LHR",
        "destination": "JFK",
        "departure_date": "2027-06-12",
        "adults": 1,
    }
    assert client.post(path, json=payload).status_code == 401
    headers = {"Authorization": f"Bearer {_token(client)}"}
    response = client.post(path, headers=headers, json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["provider"] == "mock"
    assert result["source_mode"] == "mock"
    assert result["offers"] == []


def test_hotel_search_requires_auth_and_mock_mode_returns_no_fabricated_rates(client):
    path = "/api/v1/hotels/search"
    payload = {
        "city_name": "New York",
        "country_code": "US",
        "check_in_date": "2027-06-12",
        "check_out_date": "2027-06-15",
        "occupancies": [{"adults": 2, "children": [8]}],
        "currency": "USD",
        "guest_nationality": "US",
    }
    assert client.post(path, json=payload).status_code == 401
    headers = {"Authorization": f"Bearer {_token(client)}"}
    response = client.post(path, headers=headers, json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["provider"] == "mock"
    assert result["source_mode"] == "mock"
    assert result["hotels"] == []
