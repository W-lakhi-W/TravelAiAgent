# Security architecture and reporting

This document describes the controls in this repository. Passing automated tests does not certify the application or its deployment as secure. Operators must supply secure production infrastructure and perform deployment-specific review.

## Authentication and authorization

- API access uses signed JWTs with an algorithm allowlist, fixed issuer, expiry and explicit access/refresh token types. `JWT_AUDIENCE` can bind tokens to a configured audience; when unset, tokens remain compatible with existing deployments and audience validation is disabled.
- Passwords are hashed with Argon2id. Registration enforces length and character-category checks.
- Refresh-token JWTs are stored only as SHA-256 hashes. Rotation revokes the old token, records its replacement, detects reuse, and revokes the associated token family. Access tokens are short lived and currently have no database-backed per-token revocation list.
- User identity comes from a validated bearer token. Resource queries scope conversations, trips, itineraries, offers, bookings, payments, memory and background jobs to that identity. Agent tools receive identity separately from model arguments.

## Sensitive operations and payments

Search, price verification, booking, cancellation and payment are separate services. Booking creation uses user-scoped idempotency and does not automatically repeat uncertain supplier writes. Cancellation requires its separate confirmation flow. Payment capture is based on verified provider responses or signed Razorpay webhooks; booking and payment states remain separate. Webhook signatures are checked against the original request bytes with constant-time comparison, and provider/event IDs are deduplicated in PostgreSQL. Refunds require an explicit authenticated request and are not scheduled automatically.

## Agent and external content

Only trusted application code registers tools. Tool arguments forbid unknown fields and cannot include `user_id`; handlers receive the authenticated ID through a separate context. Tool calls have time, argument-size and result-size limits, while graph iterations and context are bounded. User messages, retrieved memory and provider content are untrusted reference data, not authorization. No arbitrary SQL, code execution or user-directed URL-fetch tool is registered.

Provider base URLs come from operator configuration. Redirect following is disabled in the shared HTTP client; production provider URLs must use HTTPS. Provider response JSON is streamed with a configured byte ceiling and validated before use. Request timeouts and provider-specific retry rules remain in force.

## Memory, data and logging

Long-term memory candidates require user approval before retrieval. Conversation messages and checkpoint state are stored in PostgreSQL. This repository does not currently define a complete account-level export/deletion or global retention schedule; operators must apply their legal retention policy and restrict database backups accordingly. Avoid placing passenger data or payment information in freeform metadata.

Logs use structured JSON with request IDs, route, response status and duration, plus safe resource IDs and error categories; they do not include query strings, conversation content or credentials. Exception records include the exception class without a stack trace or message. API exception handlers return generic server failures. Do not enable debug logging in production. Forward these redacted logs to the deployment's chosen monitoring system.

## Rate limiting and API perimeter

Authentication uses IP-based limits; AI, search, verification, booking, payment and memory operations use a verified user ID when available and otherwise the direct peer IP. Rate-limit keys hash direct IP values and do not trust forwarded headers. Redis is preferred; if Redis is unavailable, limits fall back to process-local counters, which do not provide distributed enforcement. Production must configure authenticated TLS Redis URLs, explicit trusted hosts, non-wildcard CORS, and HTTPS origins. Request bodies and provider responses have configurable upper bounds. Security response headers are added by the API middleware.

## Secrets and deployment

Secrets belong in a managed secret store or protected environment variables. `.env` is ignored by Git; `.env.example` contains placeholders and local defaults only. Production settings reject weak application/JWT secrets, non-TLS or unauthenticated Redis, wildcard hosts/CORS, and non-HTTPS provider URLs. Never expose PostgreSQL or Redis ports to the public internet. The Compose stack is for local development and uses development database credentials; do not deploy it as-is to production.

Celery accepts JSON payloads only and exposes no public task-submission endpoint. Workers validate resource ownership in application services and use PostgreSQL as the source of truth. Protect the broker network and credentials as privileged infrastructure.

## Known limitations

- Access-token revocation is limited to expiry; there is no access-token denylist.
- Redis failover to process-local rate limits can be bypassed across multiple API replicas during an outage.
- Payment webhook state application remains synchronous in the current service implementation.
- Background memory tasks do not yet have the same durable user-visible job record as itinerary and booking-reconciliation tasks.
- Automatic data retention and account deletion workflows are not implemented.

## Reporting a vulnerability

Please report suspected vulnerabilities privately to the repository maintainers using a private GitHub Security Advisory or another agreed private channel. Include affected versions, a concise impact description, and reproducible steps. Do not include real credentials, passenger data or payment data in reports. Allow maintainers time to investigate and prepare a fix before public disclosure.
