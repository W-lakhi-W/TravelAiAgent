# Travel AI Agent Backend

A modular FastAPI backend foundation for an AI travel assistant. It includes authenticated travel search, offer verification, carefully gated booking workflows, provider integrations, and PostgreSQL persistence for users, trips, offers, bookings, passengers, guests, payments, and status history.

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

- Open-Meteo's public API is for non-commercial use and requires CC BY 4.0 attribution. The adapter enforces its published free request windows; use an appropriately licensed endpoint for commercial workloads. [Terms](https://open-meteo.com/en/terms) Â· [Attribution](https://open-meteo.com/en/license)
- OpenTripMap's free plan is non-commercial and documents 5,000 requests per day and 10 requests per second. Its results can carry ODbL or source-specific licensing. [Plans](https://dev.opentripmap.org/price) Â· [API and data terms](https://dev.opentripmap.org/product)
- Public Nominatim is limited to one request per second across the application, requires an identifying User-Agent, caching, and visible OSM attribution. This adapter supports complete user queries and reverse geocoding; do not use it for autocomplete or systematic/bulk lookups. The public Nominatim service must not be automatically invoked by an LLM tool. [Usage policy](https://operations.osmfoundation.org/policies/nominatim/)
- OpenStreetMap data is ODbL. Show â€œÂ© OpenStreetMap contributorsâ€ where the data appears. The adapter queries named nearby features via Overpass; it does not proxy map tiles. [Attribution and licence](https://www.openstreetmap.org/copyright)
- The public OSRM demo is best-effort, non-commercial, and asks clients not to exceed one request per second. Point `OSRM_BASE_URL` at an appropriately operated service for production traffic. [Demo server policy](https://github.com/Project-OSRM/osrm-backend/wiki/Demo-server)
- OpenSky access limits depend on authentication and may change. OAuth client credentials are optional; the adapter honors `429` and does not promise coverage or availability. [REST API](https://openskynetwork.github.io/opensky-api/rest.html) Â· [Access FAQ](https://dev.opensky-network.org/about/faq)
- REST Countries currently uses v5 bearer authentication and has a free monthly request quota. Its adapter is disabled until a key is configured. [API documentation](https://restcountries.com/docs/countries) Â· [Plans](https://restcountries.com/plans)
- Nager.Date uses its current v4 endpoint. [API examples and version note](https://github.com/nager/Nager.Date/blob/main/doc/examples/rest-api.md)
- Groq tool calls are returned as typed data for an application service to validate and execute; the provider never executes tools itself. [Chat completion API](https://console.groq.com/docs/api-reference)
- SerpApi flight-price discovery is optional and depends on the configured account quota/plan. Its returned results are search estimates, not guaranteed fares or ticket availability. LiteAPI is optional and the adapter only submits rate searches using the configured sandbox key; it does not prebook or book.

Live provider terms, quotas, attribution rules, and availability can change. Review the linked provider policies before enabling a provider for a commercial product. Use a provider-specific implementation or self-hosted service when the public endpoint is unsuitable; all adapters can be replaced through the provider contracts.

## AI agent tool calling

`POST /api/v1/ai/agent/chat` is the authenticated agent endpoint. It checks conversation ownership before using the conversation ID as a LangGraph thread ID, reads bounded history from the application conversation tables, and persists only the user message and final assistant response. Internal tool messages remain in LangGraph checkpoints and are not stored as ordinary visible chat messages. System instructions come from server configuration.

The agent sends only tools registered in `app.state.agent_tool_registry` to Groq through LangGraph. `ToolRegistry` validates unique tool names and JSON argument models; the existing `ToolExecutor` validates input, applies a timeout and output limit, and returns sanitized error results. LangGraph owns the bounded reasoning/tool routing loop. Flight booking, hotel booking, payment capture, cancellation, and modification are not exposed as agent tools; those operations remain behind their existing authenticated service workflows and explicit confirmation boundaries.

The async PostgreSQL checkpointer uses the same `DATABASE_URL` as the application (converted to a psycopg connection URL) and a separate bounded psycopg pool. On startup, `AsyncPostgresSaver.setup()` safely creates or checks its own checkpoint tables; no Alembic migration is needed for those package-managed tables. Checkpoint deserialization uses LangGraph's safe message allowlist. The explicit `testing` environment uses an in-memory saver so unit and API tests do not need an extra live checkpoint service; production and development use PostgreSQL. Checkpoints contain bounded recent conversation content and tool results, but no API credentials. `ChatGroq` reads its model, API key, timeout, and retry settings from the existing Groq configuration. LangSmith is not required.

Clients may send `Idempotency-Key` to `/api/v1/ai/agent/chat`. A completed turn is replayed for a matching key and request; reusing a key for different request content returns `409`.

Register a tool from trusted application startup code with a Pydantic arguments model configured with `extra="forbid"`, and an async handler taking `(AgentContext, arguments)`. The authenticated `user_id` comes only from `AgentContext`; do not place ownership identity in model arguments. Tests should register fake handlers and use a scripted LangChain chat model.

Example request:

```http
POST /api/v1/ai/agent/chat
Authorization: Bearer <access-token>
Content-Type: application/json
```

```json
{"message":"Plan a weekend in Kyoto"}
```

The response includes `conversation_id`, `response`, `execution_status` (`completed`, `awaiting_approval`, or `failed`), `execution_id`, a `tool_calls` execution summary, and `execution_metadata` (iteration and call counts). `awaiting_approval` is reserved for an interrupted approval workflow; the current graph only has read-only tools and cannot enter that state. Booking, payment, cancellation, and modification remain on their existing authenticated endpoints and are not agent actions. Configure `AGENT_MAX_ITERATIONS`, `AGENT_ENABLE_TOOL_CALLING`, `AGENT_TOOL_TIMEOUT_SECONDS`, and `AGENT_SYSTEM_PROMPT` in the environment. The current registry is intentionally empty by default, so the agent can answer conversationally but cannot verify live travel availability or prices.

## Phase 6 provider architecture

`app/providers/contracts.py` defines provider-neutral async ports for flight search, hotel rates, weather, geocoding and attractions. The app-scoped `ProviderRegistry` is the composition root; domain services in `app/services/provider_search.py` validate requests and return normalized `ProviderResult` envelopes with UTC retrieval times, source attribution, currency where relevant, and warnings. HTTP dependencies expose override-friendly provider getters.

Each domain defaults to `mock` and can be selected independently with `FLIGHT_PROVIDER`, `HOTEL_PROVIDER`, `WEATHER_PROVIDER`, `GEOCODING_PROVIDER`, or `ATTRACTIONS_PROVIDER`. Implemented selectors are `serpapi`, `liteapi`, `open_meteo`, `nominatim`, and `opentripmap` for their matching domains. Selecting a live provider requires its existing key/contact and usage configuration. `USE_MOCK_PROVIDERS` remains the compatibility switch for the older provider set. Mock search returns empty/unavailable results and labels the source as mock; it does not invent flight or hotel inventory.

The shared HTTPX client is application-scoped and closed at shutdown. Request/connect timeouts and pool limits are configurable. The JSON adapter retries transient idempotent requests, respects bounded `Retry-After`, classifies timeouts, 429s, authentication failures and server failures, and avoids logging credentials or response payloads. POST is not retried unless an adapter explicitly marks its read-only operation safe to retry.

To add a provider, implement the domain Protocol using the normalized Pydantic result types, inject the shared HTTP client, register its explicit selection in the factory, and cover it with HTTPX `MockTransport` tests. Do not put vendor SDK calls in services or the agent orchestrator.

Current adapters include Duffel sandbox flight offers, LiteAPI hotel rate search, Open-Meteo forecast, Nominatim geocoding, and OpenTripMap attractions. Flight and hotel offers can be refreshed before a later booking phase. Verification and LiteAPI prebook do not confirm bookings or process payments. No external API is needed for the default test suite.

## Phase 7 travel data APIs

The authenticated read-only endpoints are:

- `GET /api/v1/travel/weather?latitude=48.8&longitude=2.3&forecast_days=7`
- `GET /api/v1/travel/geocode?query=Paris&limit=5`
- `GET /api/v1/travel/reverse-geocode?latitude=48.8&longitude=2.3`
- `GET /api/v1/travel/attractions?latitude=48.8&longitude=2.3&radius=1000&limit=20&category=museums`
- `GET /api/v1/travel/holidays/FR/2027`

Use an authenticated bearer token. Responses use `ProviderResult`: source/provider, retrieved timestamp, normalized data, warnings, and currency when applicable. The defaults remain mock mode; select providers with `WEATHER_PROVIDER=open_meteo`, `GEOCODING_PROVIDER=nominatim`, `ATTRACTIONS_PROVIDER=opentripmap`, and `HOLIDAYS_PROVIDER=nager_date`. The OpenTripMap API key is required only when that provider is selected. Blank optional secret settings are treated as unset.

Open-Meteo returns hourly and daily forecasts for up to 16 days, with timezone and the supported temperature, apparent temperature, precipitation, probability, wind, and weather-code fields. The public endpoint is non-commercial and should be used only under its published terms and attribution requirements. [Official forecast documentation](https://open-meteo.com/en/docs) · [Terms and attribution](https://open-meteo.com/en/terms).

Nominatim supports complete forward queries and reverse geocoding, never autocomplete. It sends the configured identifiable User-Agent and optional contact string, caches successful reads, and applies a shared one-request-per-second limiter. The in-process limiter applies per app process; configure the existing Redis limiter for multi-worker deployments. Show `© OpenStreetMap contributors` attribution and follow ODbL requirements. Do not submit confidential addresses or use the public service for bulk lookups. [Search API](https://nominatim.org/release-docs/latest/api/Search/) · [Usage policy](https://operations.osmfoundation.org/policies/nominatim/).

OpenTripMap uses the documented `apikey` query parameter and Places radius/XID endpoints. Nearby results support category filtering on normalized categories; details are optional and may be absent. The key is a `SecretStr`, excluded from logs and response models. [Official product documentation](https://dev.opentripmap.org/product) · [Official request examples](https://dev.opentripmap.org/examples).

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

The response includes `verification_offer_id`, an opaque application ID bound to the authenticated owner. Keep it for the verification endpoint; do not send the supplier ID from a client. Search IDs, dates, occupancy, room mapping, original price, and currency are saved for audit. It is not a booking confirmation. LiteAPI sandbox data may not reflect live prices or inventory.


### Flight and hotel price verification

Searches made through the authenticated API or AI tools save each selectable Duffel flight or LiteAPI room rate with its source offer ID, original price/currency, search context, and authenticated owner. Each result includes an opaque `verification_offer_id`; use that value as `{offer_id}` in the endpoint paths below. Previously saved rows without an owner cannot be verified.

```http
POST /api/v1/flights/offers/{offer_id}/verify
POST /api/v1/hotels/offers/{offer_id}/verify
GET  /api/v1/price-verifications/{verification_id}
POST /api/v1/price-verifications/{verification_id}/approve
```

The flight operation calls Duffel `GET /air/offers/{offer_id}` with the configured `Duffel-Version` and requests available services. Duffel sandbox mode is required by the current provider configuration. A refreshed offer is not guaranteed to remain available at final booking.

The hotel operation calls LiteAPI `POST https://book.liteapi.travel/v3.0/rates/prebook` with `offerId` and `usePaymentSdk: false`. LiteAPI prebook is not a confirmed room reservation. Booking requires the separate sandbox-only flow documented below. This operation is a non-idempotent supplier POST and is never retried automatically. Repeated application verification requests within the five-minute freshness window return the audited result instead of creating another prebook.

Prices are compared with `Decimal`. A currency mismatch fails verification because no exchange-rate conversion is configured. Any price difference, increase or decrease, requires explicit approval. Submit the exact returned amount and currency:

```json
{
  "verified_price": "13500.00",
  "currency": "INR"
}
```

The approval is authenticated, owner-checked, time-limited to the verification freshness window, and bound to that exact verification and amount. A later verification supersedes prior approvals. Approval only records consent to the changed offer; it does not start booking or payment. The verification response distinguishes `verified`, `price_changed`, `unavailable`, `expired`, and `failed`; no failed state is presented as verified. `GET` returns only the authenticated user's verification history.

Example unchanged-price response:

```json
{
  "verification_id": "<UUID>",
  "offer_id": "<owned offer UUID>",
  "provider": "duffel",
  "offer_type": "flight",
  "verification_status": "verified",
  "original_price": "12000.00",
  "verified_price": "12000.00",
  "currency": "INR",
  "price_difference": "0.00",
  "price_difference_percentage": "0.000000",
  "price_changed": false,
  "requires_user_approval": false,
  "availability_status": "available"
}
```

A changed-price response uses `verification_status: "price_changed"`, includes the updated amount and difference, and sets `requires_user_approval: true`. Expired or unavailable offers block approval. A supplier timeout or malformed response is recorded as `failed`; mocked tests do not demonstrate live provider connectivity.

### Phase 11: controlled booking workflows

Booking creation is an authenticated, explicit API action. The caller must submit the exact offer, fresh Phase 10 `verification_id`, verified price and currency, and an `Idempotency-Key` of 8–160 characters. Changed prices require the existing owner-bound approval first. Passenger profiles are stored under the authenticated account via `POST /api/v1/passengers`; flight booking requests reference only those profile IDs. Each profile needs a date of birth, title, gender, email, and phone. Required passenger count and type must match the original offer. The implementation does not persist passport document numbers.

Duffel order creation is hold-only. If the verified offer requires instant payment, the request stops before supplier order creation because this application does not implement a payment intent. A Duffel order response is never treated as ticketed or payment-complete: the local state is `payment_pending` unless supplier evidence establishes otherwise. Flight booking requests use the original stored Duffel offer ID.

Hotel booking is disabled by default and can only be enabled for explicit LiteAPI sandbox testing with `LITEAPI_SANDBOX_BOOKING_ENABLED=true`; production configuration rejects that setting. Booking requires a valid prebook ID, `ACC_CREDIT_CARD` sandbox method from the provider, exact approved price, guest names/contact, and the literal `confirm_booking: true`. It uses LiteAPI's sandbox account-card method and stores no card details. A supplier response must contain a booking ID, sandbox marker, and confirmed status before the local booking is marked confirmed. Live hotel booking and unsupported payment methods are blocked.

Both workflows persist a local request before calling the supplier, scope idempotency keys to the account, compare request fingerprints, and do not retry supplier booking POSTs. Reusing the same key and payload returns the existing record; changing the payload returns HTTP 409. Timeouts and malformed/uncertain supplier responses remain marked for reconciliation. `POST /api/v1/bookings/{id}/reconcile` queries the supplier when a reference or documented LiteAPI `clientReference` lookup is available; it never creates another booking. Where a supplier lookup cannot resolve the outcome, the record remains uncertain for manual investigation.

Booking reads and cancellation operations enforce ownership. Cancellation is a two-step flow: `POST /api/v1/bookings/{id}/cancel` returns fresh provider conditions, then `/cancel/confirm` requires the exact Duffel quote and refund terms or a fingerprint of LiteAPI's current cancellation policy. A provider-confirmed cancellation is recorded separately from payment/refund status; charges may apply and refunds can be processed later. No refund completion is implied. The AI agent exposes read-only booking status only; it cannot approve, create, or cancel a booking.

Provider documentation: [Duffel create order](https://duffel.com/docs/api/v2/orders/create-order), [Duffel cancellation](https://duffel.com/docs/guides/cancelling-an-order), [LiteAPI rate booking](https://docs.nuitee.com/reference/post_rates-book), [LiteAPI booking lookup](https://docs.nuitee.com/reference/listbookings), and [LiteAPI cancellation](https://docs.nuitee.com/reference/put_bookings-bookingid).

### Phase 12: Razorpay payment primitives and current limitation

Payment credentials use `SecretStr` settings. Development defaults to `PAYMENT_PROVIDER=mock`; set `PAYMENT_PROVIDER=razorpay`, `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, and `RAZORPAY_WEBHOOK_SECRET` to configure Razorpay. `RAZORPAY_TEST_MODE=true` is the default and requires an `rzp_test_` key ID. `RAZORPAY_BASE_URL` must use HTTPS and defaults to `https://api.razorpay.com/v1`; `RAZORPAY_CURRENCY` defaults to `INR`. Keep the API key secret and webhook secret in the deployment secret store, not source control. `.env.example` contains blank placeholders only.

The payment API surface is `POST /api/v1/payments/orders`, `POST /api/v1/payments/verify`, `POST /api/v1/payments/webhooks/razorpay`, `GET /api/v1/payments/{payment_id}`, and `POST /api/v1/payments/{payment_id}/refund`. User endpoints require authentication and owner checks; order/refund requests require `Idempotency-Key`. The order endpoint accepts only a booking ID and derives amount/currency from the stored booking. Razorpay amounts are converted to integer subunits without float arithmetic (INR 100.00 becomes 10000 paise). The checkout signature is verified against the stored Razorpay order ID and secret, then the backend fetches the payment to verify the order, exact amount, currency, and provider state. A browser callback alone never marks a payment captured.

Webhook handling validates `X-Razorpay-Signature` against the exact raw request bytes with HMAC-SHA256 and requires `x-razorpay-event-id`. Event IDs are durably deduplicated; signed events update payment state transactionally and protect captured/refunded states from late pending, authorized, or failed events. Payment status history and refund records are separate from booking status. Refunds require captured payments, owner authorization, exact currency subunits, idempotency, and provider confirmation; a Razorpay refund does not cancel or refund the airline/hotel supplier reservation.

**Customer checkout is currently blocked intentionally.** Duffel creates an unpaid hold and this application has no Duffel payment/capture operation. LiteAPI currently uses its sandbox `ACC_CREDIT_CARD` simulation and cannot consume a Razorpay transaction. Therefore neither Phase 11 supplier has an end-to-end customer-charge and supplier-settlement sequence. `POST /payments/orders` returns `409 supplier_payment_coordination_unavailable` before creating a Razorpay order unless a future trusted supplier integration explicitly marks the booking payable. This phase implements gateway primitives, verification, webhook processing, refunds, and reconciliation, but does not claim that travelers can currently pay for these bookings. Live gateway transactions and supplier settlement remain unverified and disabled by the active booking workflows.

Razorpay references: [Create an Order](https://razorpay.com/docs/api/orders/create/), [payment signature verification](https://razorpay.com/docs/payments/payment-gateway/web-integration/standard/integration-steps/), [webhooks and event deduplication](https://razorpay.com/docs/webhooks/), and [refunds](https://razorpay.com/docs/api/refunds/).

### Phase 14: conversation memory and context controls

The agent uses three separate memory layers. Recent, visible user and assistant messages stay in the existing `messages` table; LangGraph checkpoints retain only execution state. Older conversation context is kept in one versioned `conversation_summaries` row per owned conversation. Reusable preferences are read from the existing `travel_preferences` row where fields already exist, and from `user_memories` for additional travel preferences. `memory_candidates` stores suggestions that remain pending until the user approves them. There is no vector database.

Memory extraction is a post-turn Groq structured-output step. It only considers the user's current message, requires explicit stable-preference language and evidence found in that message, screens sensitive content, deduplicates candidates, and never approves a candidate. A user's approval is required before retrieval. Existing preference fields are updated in `travel_preferences` rather than duplicated in `user_memories`. Summaries update incrementally after the configured history threshold; original messages remain in PostgreSQL if summarization fails.

Context retrieval checks conversation and user ownership, includes only category-relevant approved preferences, filters expired memories, and limits complete recent messages, summary, preferences, and active trips to a configurable approximate token budget. Retrieved content is supplied as explicitly untrusted reference data; it cannot change authorization or approve bookings or payments. Memory features can be disabled globally through environment settings and individually by each account.

Authenticated endpoints:

- `GET /api/v1/memory` and `GET /api/v1/memory/candidates`
- `GET /api/v1/memory/settings` and `PATCH /api/v1/memory/settings`
- `POST /api/v1/memory/candidates/{candidate_id}/approve` or `/reject`
- `PATCH /api/v1/memory/{memory_id}` and `DELETE /api/v1/memory/{memory_id}`

Configuration is in `.env.example`: `CONVERSATION_MEMORY_ENABLED`, `LONG_TERM_MEMORY_ENABLED`, `CONVERSATION_SUMMARIZATION_ENABLED`, `MEMORY_EXTRACTION_ENABLED`, `MEMORY_RECENT_MESSAGE_LIMIT`, `MEMORY_MAX_RETRIEVED_ITEMS`, `MEMORY_CONTEXT_TOKEN_BUDGET`, `MEMORY_RESPONSE_TOKEN_RESERVE`, and `MEMORY_SUMMARIZATION_THRESHOLD`. Context token counting uses a conservative configurable character estimate because tokenization varies by Groq model; it does not truncate messages mid-content. Memory work is skipped when Groq-backed structured output is not configured. Run `alembic upgrade head`, `pytest`, and `ruff check app tests alembic` to validate the service.

### Phase 15: Redis and background processing

PostgreSQL remains authoritative for trips, bookings, payments, memory, background job state, and the transactional outbox. Redis database 0 is reserved for temporary provider cache/rate-limit keys (`travel:cache:v1:*`); Celery uses database 1 as its broker. Celery payloads use JSON only and result storage is disabled. Cache failures fall back to provider requests and local rate limiting.

The itinerary generation endpoint `POST /api/v1/trips/{trip_id}/itinerary/generate` accepts an optional `Idempotency-Key`, requires an owned trip with saved planning requirements, and returns HTTP 202 with a durable `job_id`. The outbox dispatcher publishes committed events; Beat retries pending dispatches after restart. Poll `GET /api/v1/jobs` or `GET /api/v1/jobs/{job_id}` for queued/running/retrying/completed/failed state. Job errors expose only a safe category and message. Duplicate task deliveries are guarded by a PostgreSQL atomic job claim. Itinerary generation and conversation memory maintenance call their existing service implementations.

The existing booking reconciliation endpoint continues to use the existing provider lookup service. A Celery reconciliation task is also registered for trusted internal scheduling; it only invokes supplier-state lookup and never retries a booking creation. Razorpay webhook signatures are verified over the raw body before their event is persisted and processed by the existing idempotent state-transition service. No automated refund or cancellation is scheduled. Cached provider data is only used for read-only GET requests and never as current flight/hotel availability or authoritative booking/payment state.

For local development, start Redis and PostgreSQL with `docker compose up -d redis postgres`, then apply migrations with `alembic upgrade head`. On Windows, run the API with `python -m app.run_windows`; this uses the selector loop required by psycopg's async checkpoint pool. In another terminal, start a Windows-compatible worker with `celery -A app.background.celery_app:celery_app worker --pool=solo --loglevel=INFO`; start Beat with `celery -A app.background.celery_app:celery_app beat --loglevel=INFO`. Celery's prefork pool is not supported on Windows. On Linux, `uvicorn app.main:app --host 0.0.0.0 --port 8000` and `docker compose up -d worker beat` run the production-style services, which use the configured bounded worker concurrency. `BACKGROUND_TASKS_ENABLED=false` disables queue-backed memory and itinerary work (memory maintenance then uses its existing inline path).

Configuration includes `CELERY_BROKER_URL`, optional `CELERY_RESULT_BACKEND`, `CELERY_TASK_DEFAULT_QUEUE`, `CELERY_WORKER_CONCURRENCY`, `BACKGROUND_TASKS_ENABLED`, `BACKGROUND_TASK_SOFT_TIME_LIMIT`, `BACKGROUND_TASK_HARD_TIME_LIMIT`, `REDIS_SOCKET_TIMEOUT`, and `REDIS_MAX_CONNECTIONS`. Redis health is reported at `/health/redis` and worker availability at `/health/celery`, without exposing connection details. This phase does not add queue dashboards or Prometheus infrastructure.

## Phase 17: container and deployment operations

### Architecture and health endpoints

The production image uses Python 3.12 slim, a builder stage, a non-root `app` user, read-only application files, Uvicorn, and configurable `WEB_CONCURRENCY`. API, worker, Beat, and migrations use the same image. PostgreSQL remains authoritative for business state and LangGraph checkpoints. Redis database 0 is expendable cache/rate-limit data; database 1 is the Celery broker. Production Compose enables Redis TLS and authentication, AOF persistence, a `noeviction` memory policy, private service networking, and named volumes. It publishes only the API, bound to host loopback for a host-level HTTPS proxy.

`GET /health/live` checks only the process. `GET /health/ready` checks PostgreSQL and Redis when background processing is enabled, returning 503 with safe dependency status when required infrastructure is unavailable. `/health/celery` remains a separate worker availability check. Docker API and Celery worker health checks use these process checks; Beat's health check confirms its container process is alive.

### Local development (PowerShell)

```powershell
Copy-Item .env.example .env
docker compose up -d postgres redis
python -m alembic upgrade head
python -m app.run_windows
```

Build the production image locally and inspect its layers:

```powershell
docker build --tag travel-ai-agent:local .
docker image inspect travel-ai-agent:local --format '{{.Size}}'
docker history --no-trunc travel-ai-agent:local
```

The `.dockerignore` excludes environment files, Git history, virtual environments, tests, and local data. Build and CI use no `.env` file. CI smoke-tests the image with `ENVIRONMENT=testing`, which does not open database or provider connections.

### Single Linux VPS with Docker Compose

This stack terminates HTTPS in a host-installed reverse proxy such as Caddy or Nginx. Obtain a Redis server certificate/key and CA certificate from your certificate authority with a `redis` DNS subject alternative name; the repository does not generate production secrets or certificates. Store the private key and production environment file with restrictive permissions outside Git. The Compose secrets feature mounts the Redis TLS files read-only; for standalone Docker Compose these host files are not encrypted at rest, so protect the host filesystem and backups.

Create a production env file from the template and replace every placeholder using a secret manager or securely generated values. Use URI-safe hex credentials for PostgreSQL and Redis passwords because the database/broker URLs are assembled from them. `ALLOWED_HOSTS` must be JSON and include the public hostname plus `127.0.0.1` and `localhost` for the container health probe; set `CORS_ORIGINS` to the exact HTTPS frontend origins. Configure only provider credentials needed for the selected providers. Do not put real values into Git.

```bash
cp .env.production.example .env.production
chmod 600 .env.production
# Edit .env.production and provide REDIS_TLS_CA_FILE, REDIS_TLS_CERT_FILE,
# REDIS_TLS_KEY_FILE, all required secrets, hosts, origins, and provider choices.
docker compose --env-file .env.production -f docker-compose.production.yml build
docker compose --env-file .env.production -f docker-compose.production.yml --profile migrate run --rm migrate
docker compose --env-file .env.production -f docker-compose.production.yml up -d postgres redis api celery_worker celery_beat
docker compose --env-file .env.production -f docker-compose.production.yml ps
curl --fail http://127.0.0.1:8000/health/live
curl --fail http://127.0.0.1:8000/health/ready
```

For an update, pull or build the immutable image tag first, take/verify a database backup before schema changes, run the one-off migration service, then recreate API and worker processes. Never scale `celery_beat` above one instance: it has a persistent local schedule file, but the scheduler is not distributed or leader-elected. To roll back application code, restore the prior image tag only if its code is compatible with the already-applied schema. A downgrade is not automatically safe; forward-fix or restore a verified backup for incompatible changes.

The API binds to `127.0.0.1` on the host, so it is not directly public. Configure the host proxy to terminate HTTPS and proxy to `127.0.0.1:8000`, apply HTTP-to-HTTPS redirect, request body limits, and timeouts there. The app trusts forwarded headers only from `FORWARDED_ALLOW_IPS`; keep the default restrictive and set it to the actual proxy source address/network after checking the Docker network gateway. Do not set it to `*` on a public interface. Supply the public hostname in `ALLOWED_HOSTS` and proxy forwarded host consistently.

### Managed platforms and container registry

Build `Dockerfile` and publish a versioned image (prefer a commit SHA or immutable digest) to the registry configured by your platform. Set the image through `APP_IMAGE`; deploy API and Celery worker as separate process types using the same image and their Compose commands. Run `alembic upgrade head` as a single pre-deploy release/migration job. Use managed PostgreSQL with backups/PITR and managed Redis with TLS, authentication, persistence appropriate for a broker, and private networking. Inject secrets through the platform's secret manager, not image build arguments. Configure the platform proxy as the only trusted forwarded-header source and provide its exact IP range. No deployment credentials or cloud-specific provider are assumed by this repository.

### Migrations, connection budgets, and scaling

Migrations are explicit and must finish successfully before replacing application instances. Alembic takes a PostgreSQL transaction-scoped advisory lock, so concurrent deploy migration jobs serialize. The app also initializes LangGraph's runtime checkpoint tables during startup; this is idempotent setup, not a replacement for Alembic. PostgreSQL connection limits in Compose are 100. With the supplied 2 API workers, pool size 3, overflow 2, and checkpoint pool size 3, allow up to 16 API connections. Two concurrent Celery tasks can each create an app/database/checkpoint pool (up to about 16 more); Beat/migration and operational reserve bring the planned single-host budget to about 40. Recalculate as `(API processes × (pool size + overflow + checkpoint pool)) + (concurrent DB-using tasks × per-task pools) + Beat + migrations + reserve`; tune `WEB_CONCURRENCY`, `CELERY_WORKER_CONCURRENCY`, `DB_POOL_SIZE`, and `DB_MAX_OVERFLOW` together. Do not scale beyond Postgres capacity without pooling or adjusting limits.

Scale API instances horizontally behind the proxy after sizing aggregate database pools. Scale workers separately with `CELERY_QUEUES` to dedicate capacity to `ai_tasks`, `booking_tasks`, `payment_tasks`, or `maintenance_tasks`; preserve task idempotency and monitor queue depth and oldest-message age. Keep Beat at exactly one active instance. Monitor PostgreSQL connections, slow queries/indexes, disk and backup age; Redis memory, evictions (expected zero with `noeviction`), AOF health, and queue depth; and API/worker health plus structured stdout logs. The image uses Docker's `local` log driver with rotation. Add an external log/metrics/error-monitoring service at deployment time if needed; none is required locally.

### Backup and recovery

Schedule and retain PostgreSQL backups off-host. The Compose volume is persistence, not a backup. For a custom-format dump on a VPS:

```bash
container=$(docker compose --env-file .env.production -f docker-compose.production.yml ps -q postgres)
docker exec "$container" sh -ec 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f /tmp/travel.dump'
docker cp "$container":/tmp/travel.dump ./travel-$(date -u +%Y%m%dT%H%M%SZ).dump
```

Restore only into a deliberately selected database after stopping API, worker, and Beat and confirming the target. Copy the dump into the database container, then run `pg_restore --clean --if-exists --no-owner -U "$POSTGRES_USER" -d "$POSTGRES_DB" /tmp/travel.dump`; test restore procedures on a separate database regularly. For point-in-time recovery, use a PostgreSQL provider or separately operated WAL archiving; this Compose file does not configure PITR. Back up the deployment configuration and secret recovery instructions separately in an approved secret manager. Do not store private keys or production `.env` backups in the repo.

Redis AOF and its named volume protect broker data across ordinary container restarts, with the normal `appendfsync everysec` crash-loss window. Cache keys in DB 0 can be rebuilt. Redis loss can drop queued or in-flight Celery messages; task acknowledgements, retries, and the PostgreSQL outbox recover supported workflows, but not every transient task enqueue is guaranteed recoverable. Booking, payment, and job state remain in PostgreSQL; Redis is never authoritative for these records. The repository does not claim backups or restore have been exercised until you run and verify them on your deployment.

### CI/CD and operational boundaries

GitHub Actions runs Ruff, the full test suite against disposable PostgreSQL, Alembic drift checks, `pip-audit`, a Docker build, and an HTTP container smoke test. It has read-only repository permissions and does not publish or deploy; registry credentials, staging/production environments, and production approvals must be configured by the repository owner. Pull requests never receive deployment secrets. To avoid schema/data hazards, CI does not run against production databases or payment endpoints.

Local Docker Compose and managed-platform workflows are documented, but neither is a production deployment. Before launch, operators still need to provision real TLS certificates and secrets, configure a public HTTPS proxy/platform, choose and verify provider integrations, set resource budgets for their workload, establish off-host backup/restore tests and monitoring, and rehearse migration and recovery procedures. Resource limits are Compose deploy limits; confirm the target engine enforces them as expected.
