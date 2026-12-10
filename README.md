# Travel AI Agent Backend

A modular FastAPI backend foundation for an AI travel assistant. It includes an app-scoped provider layer and a PostgreSQL persistence foundation for users, preferences, conversations, trips, offers, bookings, passengers, guests, payments, and status history. Booking/payment APIs, provider booking integrations, authentication endpoints, and AI planning workflows are not enabled in this phase.

## Stack

Python 3.12+, FastAPI, Pydantic Settings, SQLAlchemy 2 async, PostgreSQL, Alembic, optional Redis, async HTTPX providers, Pytest, Ruff, Docker Compose.

## Architecture

`app/main.py` builds the application and owns the lifecycle of the database engine, shared HTTPX client, and provider registry. `app/db/models.py` defines typed ORM models; `app/db/repositories.py` provides user-scoped persistence methods; `app/schemas` contains request/read contracts; `app/services` contains transactional itinerary and booking state workflows. Alembic is the only schema-management path; application startup never creates tables.

## Prerequisites

- Python 3.12 or later
- PostgreSQL for database-backed features (the API shell starts without connecting to it)
- Docker and Docker Compose for containerized development, if desired

## Local setup

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"
Copy-Item .env.example .env
```

Set `SECRET_KEY` and `DATABASE_URL` in `.env` for your environment. Keep credentials out of source control. `USE_MOCK_PROVIDERS=true` is the default. Mock providers return empty results or an explicit unavailable response; they never invent weather, flight prices, hotel availability, or bookings.

To call live providers locally, set `USE_MOCK_PROVIDERS=false` and choose `PROVIDER_USE_CASE=non_commercial` only if that describes your actual use. Add the required provider keys and set `NOMINATIM_CONTACT` to identify the app in its User-Agent. Country, holiday, route, geocoding, weather, and attraction providers can be called independently through the injected registry. Missing credentials raise a provider-unavailable error rather than falling back to invented data.

Run the server:

```powershell
uvicorn app.main:app --reload
```

The API is available at `http://localhost:8000`; Swagger UI is at `http://localhost:8000/docs`, ReDoc at `/redoc`, and health at `/health`.

## Docker Compose

```powershell
Copy-Item .env.example .env
docker compose up --build
```

Compose starts the API, PostgreSQL, and Redis. PostgreSQL data persists in `postgres_data`. For integration tests, start only the isolated test database with `docker compose --profile testing up -d postgres-test`; it listens on port 5433 and uses a temporary in-container data directory. Configure `TEST_DATABASE_URL` to point to a dedicated database whose name includes `test`. To use Redis for shared response caches and distributed provider rate limits, set `PROVIDER_USE_REDIS_CACHE=true`.

## Database and migrations

Start PostgreSQL, configure `DATABASE_URL`, then apply migrations:

```powershell
docker compose up -d postgres
python -m alembic upgrade head
```

Create a new migration after changing models and review the generated operations before applying:

```powershell
python -m alembic revision --autogenerate -m "describe schema change"
python -m alembic upgrade head
python -m alembic downgrade -1
```

The app provides `get_db_session` for request-scoped `AsyncSession` injection. Repositories flush but do not commit; service workflows own transaction boundaries. Passwords should be hashed with `app.services.security.hash_password` before passing them to `UserRepository`; `UserCreate` never maps to a persisted ORM object directly.

## Authentication

Authentication endpoints are available under `/api/v1/auth`:

- `POST /register` accepts JSON fields `email`, `password`, and `full_name`; passwords must be at least 12 characters and use at least three character types.
- `POST /login` uses OAuth2 password form fields (`username` is the account email) and returns a 15-minute access token plus a 7-day refresh token.
- `POST /refresh` accepts `{"refresh_token": "..."}` and rotates the token. Reuse of a rotated token revokes its full token family.
- `POST /logout` accepts the current refresh token and revokes it.
- `GET /me` requires `Authorization: Bearer <access_token>`.

Example requests (replace the placeholders locally; never commit or share live tokens):

```bash
curl -X POST http://localhost:8000/api/v1/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"email":"you@example.test","password":"Replace-This-Password-52!","full_name":"Example User"}'

curl -X POST http://localhost:8000/api/v1/auth/login \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  --data-urlencode 'username=you@example.test' \
  --data-urlencode 'password=Replace-This-Password-52!'

curl http://localhost:8000/api/v1/auth/me \
  -H 'Authorization: Bearer <ACCESS_TOKEN>'

curl -X POST http://localhost:8000/api/v1/auth/refresh \
  -H 'Content-Type: application/json' -d '{"refresh_token":"<REFRESH_TOKEN>"}'

curl -X POST http://localhost:8000/api/v1/auth/logout \
  -H 'Content-Type: application/json' -d '{"refresh_token":"<REFRESH_TOKEN>"}'
```

Configure `JWT_SECRET_KEY`, `JWT_ALGORITHM`, `ACCESS_TOKEN_EXPIRE_MINUTES`, and `REFRESH_TOKEN_EXPIRE_DAYS`. Development generates an ephemeral JWT key if none is set; set a unique secret of at least 32 characters in production. Refresh tokens are stored only as SHA-256 hashes. Password hashes use Argon2id. Auth endpoints are rate limited per client IP using the existing local limiter or Redis limiter when configured. Swagger UI at `/docs` includes the OAuth2 Authorize flow and the auth request schemas.

Run auth and database tests after starting the isolated test database:

```powershell
docker compose --profile testing up -d postgres-test
pytest tests/integration/test_auth.py tests/integration/test_database.py
```

## Groq AI chat

The authenticated `POST /api/v1/ai/chat` endpoint uses the official asynchronous Groq Python SDK. The supported production model default is `openai/gpt-oss-120b`; choose another currently supported model with `GROQ_MODEL` if needed. See [Groq's model list](https://console.groq.com/docs/models).

For live Groq calls, set `GROQ_API_KEY` in your private `.env` and set `USE_MOCK_PROVIDERS=false`. Configure `GROQ_MODEL`, `GROQ_TIMEOUT_SECONDS` (default 30), and `GROQ_MAX_RETRIES` (default 2) as needed. The SDK client is created once per application startup and closed on shutdown. In mock mode, the endpoint explicitly returns mock output instead of making a provider request.

Example:

```bash
curl -X POST http://localhost:8000/api/v1/ai/chat \
  -H 'Authorization: Bearer <ACCESS_TOKEN>' \
  -H 'Content-Type: application/json' \
  -d '{"message":"Plan a three-day trip to Jaipur within 15000 INR.","temperature":0.7,"max_tokens":800}'
```

The response contains `response`, `model`, `conversation_id`, and provider token `usage` when returned. Successful turns are stored in the existing user-owned conversation and message tables; each request loads at most the most recent 20 user/assistant messages. The system prompt is server-defined, and the endpoint does not execute tool calls.

Example response:

```json
{
  "response": "A practical travel-planning response from the configured model.",
  "model": "openai/gpt-oss-120b",
  "conversation_id": "<CONVERSATION_UUID>",
  "usage": {
    "prompt_tokens": 30,
    "completion_tokens": 150,
    "total_tokens": 180
  }
}
```

Missing or rejected credentials and unavailable provider responses return 503, rate limits return 429, timeouts return 504, and malformed provider responses return 502. Messages and API keys are not written to application logs. Groq errors never include upstream response details in the API body.

Groq chat tests use a mocked SDK client and make no external API requests:

```powershell
pytest tests/integration/test_ai_chat.py tests/unit/test_provider_adapters.py
```

## Tests and lint

```powershell
pytest
ruff check .
ruff format --check .
```

The ordinary test suite needs no external APIs. Database integration tests use the separate `TEST_DATABASE_URL` and run Alembic migrations against it before executing; they refuse a database name without `test` in it.

```powershell
docker compose --profile testing up -d postgres-test
pytest
ruff check .
ruff format --check .
```

## Provider policies and limitations

- Open-Meteo's public API is for non-commercial use and requires CC BY 4.0 attribution. The adapter enforces its published free request windows; use an appropriately licensed endpoint for commercial workloads. [Terms](https://open-meteo.com/en/terms) ¬∑ [Attribution](https://open-meteo.com/en/license)
- OpenTripMap's free plan is non-commercial and documents 5,000 requests per day and 10 requests per second. Its results can carry ODbL or source-specific licensing. [Plans](https://dev.opentripmap.org/price) ¬∑ [API and data terms](https://dev.opentripmap.org/product)
- Public Nominatim is limited to one request per second across the application, requires an identifying User-Agent, caching, and visible OSM attribution. This adapter supports complete user queries and reverse geocoding; do not use it for autocomplete or systematic/bulk lookups. The public Nominatim service must not be automatically invoked by an LLM tool. [Usage policy](https://operations.osmfoundation.org/policies/nominatim/)
- OpenStreetMap data is ODbL. Show ‚Äú¬© OpenStreetMap contributors‚Äù where the data appears. The adapter queries named nearby features via Overpass; it does not proxy map tiles. [Attribution and licence](https://www.openstreetmap.org/copyright)
- The public OSRM demo is best-effort, non-commercial, and asks clients not to exceed one request per second. Point `OSRM_BASE_URL` at an appropriately operated service for production traffic. [Demo server policy](https://github.com/Project-OSRM/osrm-backend/wiki/Demo-server)
- OpenSky access limits depend on authentication and may change. OAuth client credentials are optional; the adapter honors `429` and does not promise coverage or availability. [REST API](https://openskynetwork.github.io/opensky-api/rest.html) ¬∑ [Access FAQ](https://dev.opensky-network.org/about/faq)
- REST Countries currently uses v5 bearer authentication and has a free monthly request quota. Its adapter is disabled until a key is configured. [API documentation](https://restcountries.com/docs/countries) ¬∑ [Plans](https://restcountries.com/plans)
- Nager.Date uses its current v4 endpoint. [API examples and version note](https://github.com/nager/Nager.Date/blob/main/doc/examples/rest-api.md)
- Groq tool calls are returned as typed data for an application service to validate and execute; the provider never executes tools itself. [Chat completion API](https://console.groq.com/docs/api-reference)
- SerpApi flight-price discovery is optional and depends on the configured account quota/plan. Its returned results are search estimates, not guaranteed fares or ticket availability. LiteAPI is optional and the adapter only submits rate searches using the configured sandbox key; it does not prebook or book.

Live provider terms, quotas, attribution rules, and availability can change. Review the linked provider policies before enabling a provider for a commercial product. Use a provider-specific implementation or self-hosted service when the public endpoint is unsuitable; all adapters can be replaced through the provider contracts.

## AI agent tool calling

`POST /api/v1/ai/agent/chat` is the authenticated Phase 5 agent endpoint. It shares the Phase 4 conversation and message tables, checks conversation ownership, and persists user, assistant, assistant tool-call, and tool-result messages. System instructions are supplied by server configuration and are never loaded from conversation history.

The agent sends only tools registered in `app.state.agent_tool_registry` to Groq. `ToolRegistry` validates unique tool names and JSON arguments models; `ToolExecutor` validates input, applies a timeout and output limit, and returns sanitized error results. `AgentOrchestrator` runs a bounded tool loop. No travel, booking, or payment tools are registered by default.

Register a tool from trusted application startup code with a Pydantic arguments model configured with `extra="forbid"`, and an async handler taking `(AgentContext, arguments)`. The authenticated `user_id` comes only from `AgentContext`; do not place ownership identity in model arguments. Tests should register fake handlers and mock Groq responses.

Example request:

```http
POST /api/v1/ai/agent/chat
Authorization: Bearer <access-token>
Content-Type: application/json
```

```json
{"message":"Plan a weekend in Kyoto"}
```

The response includes `conversation_id`, `response`, a `tool_calls` execution summary, and `execution_metadata` (iteration and call counts). Configure `AGENT_MAX_ITERATIONS`, `AGENT_ENABLE_TOOL_CALLING`, `AGENT_TOOL_TIMEOUT_SECONDS`, and `AGENT_SYSTEM_PROMPT` in the environment. The current registry is intentionally empty, so the agent can answer conversationally but cannot verify live travel availability or prices.

## Phase 6 provider architecture

`app/providers/contracts.py` defines provider-neutral async ports for flight search, hotel rates, weather, geocoding and attractions. The app-scoped `ProviderRegistry` is the composition root; domain services in `app/services/provider_search.py` validate requests and return normalized `ProviderResult` envelopes with UTC retrieval times, source attribution, currency where relevant, and warnings. HTTP dependencies expose override-friendly provider getters.

Each domain defaults to `mock` and can be selected independently with `FLIGHT_PROVIDER`, `HOTEL_PROVIDER`, `WEATHER_PROVIDER`, `GEOCODING_PROVIDER`, or `ATTRACTIONS_PROVIDER`. Implemented selectors are `serpapi`, `liteapi`, `open_meteo`, `nominatim`, and `opentripmap` for their matching domains. Selecting a live provider requires its existing key/contact and usage configuration. `USE_MOCK_PROVIDERS` remains the compatibility switch for the older provider set. Mock search returns empty/unavailable results and labels the source as mock; it does not invent flight or hotel inventory.

The shared HTTPX client is application-scoped and closed at shutdown. Request/connect timeouts and pool limits are configurable. The JSON adapter retries transient idempotent requests, respects bounded `Retry-After`, classifies timeouts, 429s, authentication failures and server failures, and avoids logging credentials or response payloads. POST is not retried unless an adapter explicitly marks its read-only operation safe to retry.

To add a provider, implement the domain Protocol using the normalized Pydantic result types, inject the shared HTTP client, register its explicit selection in the factory, and cover it with HTTPX `MockTransport` tests. Do not put vendor SDK calls in services or the agent orchestrator.

Current live discovery adapters are SerpApi/Google Flights, LiteAPI hotel rate search, Open-Meteo forecast, Nominatim geocoding and OpenTripMap attractions. They do not perform bookings or payments. Hotel rate payload normalization remains limited to the current adapter schema and should be completed against a credentialed account response before exposing it as a public API contract. Duffel configuration is reserved for a future adapter; Duffel is not currently selectable or called. No external API is needed for the default test suite.

## Phase 7 travel data APIs

The authenticated read-only endpoints are:

- `GET /api/v1/travel/weather?latitude=48.8&longitude=2.3&forecast_days=7`
- `GET /api/v1/travel/geocode?query=Paris&limit=5`
- `GET /api/v1/travel/reverse-geocode?latitude=48.8&longitude=2.3`
- `GET /api/v1/travel/attractions?latitude=48.8&longitude=2.3&radius=1000&limit=20&category=museums`
- `GET /api/v1/travel/holidays/FR/2027`

Use an authenticated bearer token. Responses use `ProviderResult`: source/provider, retrieved timestamp, normalized data, warnings, and currency when applicable. The defaults remain mock mode; select providers with `WEATHER_PROVIDER=open_meteo`, `GEOCODING_PROVIDER=nominatim`, `ATTRACTIONS_PROVIDER=opentripmap`, and `HOLIDAYS_PROVIDER=nager_date`. The OpenTripMap API key is required only when that provider is selected. Blank optional secret settings are treated as unset.

Open-Meteo returns hourly and daily forecasts for up to 16 days, with timezone and the supported temperature, apparent temperature, precipitation, probability, wind, and weather-code fields. The public endpoint is non-commercial and should be used only under its published terms and attribution requirements. [Official forecast documentation](https://open-meteo.com/en/docs) ∑ [Terms and attribution](https://open-meteo.com/en/terms).

Nominatim supports complete forward queries and reverse geocoding, never autocomplete. It sends the configured identifiable User-Agent and optional contact string, caches successful reads, and applies a shared one-request-per-second limiter. The in-process limiter applies per app process; configure the existing Redis limiter for multi-worker deployments. Show `© OpenStreetMap contributors` attribution and follow ODbL requirements. Do not submit confidential addresses or use the public service for bulk lookups. [Search API](https://nominatim.org/release-docs/latest/api/Search/) ∑ [Usage policy](https://operations.osmfoundation.org/policies/nominatim/).

OpenTripMap uses the documented `apikey` query parameter and Places radius/XID endpoints. Nearby results support category filtering on normalized categories; details are optional and may be absent. The key is a `SecretStr`, excluded from logs and response models. [Official product documentation](https://dev.opentripmap.org/product) ∑ [Official request examples](https://dev.opentripmap.org/examples).

Nager.Date uses Community API v4 at `/api/v4/Holidays/{countryCode}/{year}` and does not require a key. Results normalize national-holiday status, subdivision codes, and holiday types. [Official v4 response contract](https://github.com/nager/Nager.Date/blob/main/doc/examples/rest-api.md).

The agent registers `get_weather`, `geocode_location`, `reverse_geocode_location`, `search_attractions`, and `get_public_holidays` only when their corresponding real providers are selected. Tool arguments are schema-validated; user identity remains backend context. Mock mode registers no such tools and does not invent travel facts. Tools are read-only; no flight/hotel booking or payment operation is included.

All provider adapters and travel endpoints are covered with mocked HTTP responses. Run `pytest` and `ruff check app tests`; no live keys or network calls are required for tests.

### Flight search with Duffel sandbox

Flight search is read-only. It creates a Duffel offer request and returns the offers Duffel supplies; it does not create an order, book a ticket, or process payment. Start in Duffel Developer test mode and use a test token beginning with `duffel_test_`.

Configure the provider in `.env` (never commit credentials):

```env
FLIGHT_PROVIDER=duffel
DUFFEL_API_TOKEN=duffel_test_your_token
DUFFEL_BASE_URL=https://api.duffel.com
DUFFEL_API_VERSION=v2
DUFFEL_TIMEOUT_SECONDS=30
```

The authenticated endpoint is `POST /api/v1/flights/search`:

```json
{
  "origin": "LHR",
  "destination": "JFK",
  "departure_date": "2027-06-12",
  "return_date": "2027-06-20",
  "adults": 1,
  "children": 0,
  "infants": 0,
  "cabin_class": "economy",
  "currency": "USD",
  "maximum_results": 10
}
```

Responses identify `source_mode` as `sandbox`, preserve Duffel offer IDs and expiry when provided, and return an empty offer list when Duffel finds no results. Sandbox airlines may be unavailable and their schedules or prices may not be realistic; search results can expire and are not a booking or continuing availability guarantee. In offline mock mode, select `FLIGHT_PROVIDER=mock`; it returns an explicit empty result and never fabricates fares. `serpapi` remains available for legacy estimate searches and should not be represented as a bookable Duffel offer.
The optional `sort_by` field accepts `lowest_price` (default), `shortest_duration`, or `fewest_stops`. Offer currencies remain the values returned by Duffel; the API does not perform currency conversion.

### Hotel search with LiteAPI

Hotel discovery uses the LiteAPI `/v3.0/hotels/rates` endpoint. Create a LiteAPI account, obtain its sandbox API key, and configure the backend (never expose the key in frontend code):

```env
HOTEL_PROVIDER=liteapi
LITEAPI_API_KEY=your_sandbox_key
LITEAPI_BASE_URL=https://api.liteapi.travel/v3.0
LITEAPI_TIMEOUT_SECONDS=30
LITEAPI_MAX_RESULTS=50
LITEAPI_SOURCE_MODE=sandbox
```

The authenticated endpoint is `POST /api/v1/hotels/search`. Supply exactly one location method and room-by-room occupancies. Each occupancy has an `adults` count and a `children` array containing each child's age:

```json
{
  "city_name": "New York",
  "country_code": "US",
  "check_in_date": "2027-06-12",
  "check_out_date": "2027-06-15",
  "occupancies": [
    {"adults": 2, "children": [8]},
    {"adults": 1, "children": []}
  ],
  "currency": "USD",
  "guest_nationality": "US",
  "maximum_results": 20,
  "sort_by": "lowest_price"
}
```

Instead of `city_name` plus `country_code`, searches may use `hotel_ids`, `place_id`, `iata_code`, or `latitude` plus `longitude` and `radius`. Optional filters include `star_ratings`, `facilities`, and `refundable_rates_only`. The response contains normalized hotel content and room rates, including the provider `offer_id` needed for a future price verification flow. Offers are time-sensitive and do not reserve rooms; this phase does not prebook or book. Sandbox availability and content can differ from live inventory. LiteAPI can return `204` when no rates are available; that is returned as an empty hotel list. Use `HOTEL_PROVIDER=mock` for offline development; mock mode returns no fabricated hotels or rates.

A normalized response has this shape (the placeholders below are values LiteAPI supplies):

```json
{
  "provider": "liteapi",
  "source_mode": "sandbox",
  "retrieved_at": "<UTC timestamp>",
  "hotels": [
    {
      "hotel_id": "<LiteAPI hotel ID>",
      "hotel_name": "<provider hotel name>",
      "rates": [
        {
          "offer_id": "<LiteAPI offerId>",
          "total_price": "<Decimal amount>",
          "currency": "USD",
          "refundable": null
        }
      ]
    }
  ],
  "warnings": ["Results are sandbox rates and can change; verify the selected offer again before booking."]
}
```

The offer ID is retained for a later rate verification step. It is not a booking confirmation, and this implementation does not call LiteAPI prebook, booking, or cancellation endpoints.
