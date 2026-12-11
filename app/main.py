"""FastAPI application factory and HTTP entry point."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from groq import AsyncGroq
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import text
from sqlalchemy.engine import make_url
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.agent.graph import build_agent_graph
from app.agent.itinerary_tools import register_itinerary_tools
from app.agent.registry import ToolRegistry
from app.agent.travel_tools import register_travel_tools
from app.api.v1.ai import router as ai_router
from app.api.v1.router import router as v1_router
from app.auth.router import router as auth_router
from app.core.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestSecurityMiddleware
from app.db.database import Database, default_database
from app.providers.cache import LocalRequestLimiter, MemoryCache, RedisCache, RedisRequestLimiter
from app.providers.redis_manager import RedisConnectionManager
from app.providers.registry import build_provider_registry
from app.services.itinerary_planner import ItineraryPlanningService, ItineraryWorkflow

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create a configured FastAPI application."""
    config = settings or get_settings()
    app_database = default_database if config is get_settings() else Database(config)
    configure_logging(config.log_level)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        logger.info("Application startup")
        redis_manager: RedisConnectionManager | None = None
        groq_client: AsyncGroq | None = None
        checkpoint_pool: AsyncConnectionPool | None = None
        try:
            if config.environment == "testing":
                checkpointer = InMemorySaver()
            else:
                checkpoint_url = make_url(config.database_url).set(drivername="postgresql")
                checkpoint_pool = AsyncConnectionPool(
                    conninfo=checkpoint_url.render_as_string(hide_password=False),
                    min_size=1,
                    max_size=config.db_pool_size,
                    kwargs={"autocommit": True, "prepare_threshold": 0},
                    open=False,
                )
                await checkpoint_pool.open(wait=True)
                checkpointer = AsyncPostgresSaver(
                    checkpoint_pool,
                    serde=JsonPlusSerializer(allowed_msgpack_modules=None),
                )
                await checkpointer.setup()
            provider_cache = MemoryCache()
            provider_limiter = LocalRequestLimiter()
            api_rate_limiter = LocalRequestLimiter()
            local_rate_limiter = LocalRequestLimiter()
            if config.environment != "testing":
                redis_manager = RedisConnectionManager(config)
                if await redis_manager.ping():
                    api_rate_limiter = RedisRequestLimiter(redis_manager.client)
                    provider_limiter = api_rate_limiter
                    if config.provider_use_redis_cache:
                        provider_cache = RedisCache(redis_manager.client)
                        provider_limiter = RedisRequestLimiter(redis_manager.client)
                else:
                    logger.info("Redis unavailable; using local provider cache and rate limiter")
            groq_key = (
                config.groq_api_key.get_secret_value().strip()
                if config.groq_api_key is not None
                else None
            )
            if not config.use_mock_providers and groq_key:
                groq_client = AsyncGroq(
                    api_key=groq_key,
                    timeout=config.groq_timeout_seconds,
                    max_retries=config.groq_max_retries,
                )
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(
                    config.provider_timeout_seconds,
                    connect=config.provider_connect_timeout_seconds,
                ),
                limits=httpx.Limits(
                    max_connections=config.provider_max_connections,
                    max_keepalive_connections=config.provider_max_keepalive_connections,
                ),
                headers={"Accept": "application/json", "User-Agent": "TravelAIBackend/0.1"},
                follow_redirects=False,
            ) as provider_http_client:
                app.state.providers = build_provider_registry(
                    config,
                    provider_http_client,
                    cache=provider_cache,
                    limiter=provider_limiter,
                    groq_client=groq_client,
                )
                register_travel_tools(
                    app.state.agent_tool_registry,
                    app.state.providers,
                    config,
                    app_database.session_factory,
                )
                app.state.agent_graph = build_agent_graph(
                    config,
                    app.state.agent_tool_registry,
                    checkpointer,
                    api_key=groq_key,
                    session_factory=app_database.session_factory,
                )
                itinerary_workflow = ItineraryWorkflow(
                    model=app.state.agent_graph.model,
                    providers=app.state.providers,
                    settings=config,
                    session_factory=app_database.session_factory,
                    checkpointer=checkpointer,
                    enable_llm=bool(not config.use_mock_providers and groq_key),
                )
                app.state.itinerary_planner = ItineraryPlanningService(
                    itinerary_workflow, app_database.session_factory
                )
                register_itinerary_tools(
                    app.state.agent_tool_registry,
                    app.state.itinerary_planner,
                    app_database.session_factory,
                )
                app.state.checkpointer = checkpointer
                app.state.auth_limiter = provider_limiter
                app.state.api_rate_limiter = api_rate_limiter
                app.state.local_rate_limiter = local_rate_limiter
                app.state.redis_manager = redis_manager
                yield
        finally:
            if groq_client is not None:
                await groq_client.close()
            if redis_manager is not None:
                await redis_manager.close()
            if checkpoint_pool is not None:
                await checkpoint_pool.close()
            await app_database.dispose()
            logger.info("Application shutdown")

    app = FastAPI(
        title=config.app_name,
        debug=config.debug,
        docs_url="/docs" if config.show_docs else None,
        redoc_url="/redoc" if config.show_docs else None,
        openapi_url="/openapi.json" if config.show_docs else None,
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID"],
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=config.allowed_hosts)
    app.add_middleware(RequestSecurityMiddleware, settings=config)
    app.state.database = app_database
    app.state.settings = config
    # Empty by default: real application tools are added explicitly by trusted code.
    app.state.agent_tool_registry = ToolRegistry()
    register_exception_handlers(app)

    @app.get("/", tags=["system"])
    async def root() -> dict[str, str]:
        """Return basic service information."""
        return {"app": config.app_name, "status": "ok", "version": config.api_version}

    @app.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        """Report process health without revealing infrastructure details."""
        return {"status": "ok"}

    @app.get("/health/live", tags=["system"])
    async def health_live() -> dict[str, str]:
        """Report whether this process can serve HTTP requests."""
        return {"status": "ok"}

    @app.get("/health/ready", tags=["system"], response_model=None)
    async def health_ready() -> JSONResponse | dict[str, object]:
        """Check PostgreSQL and enabled Redis dependencies without leaking details."""
        dependencies: dict[str, str] = {"postgres": "ok", "redis": "not_required"}
        try:
            async with app_database.session_factory() as session:
                await session.execute(text("SELECT 1"))
        except Exception as exc:
            dependencies["postgres"] = "unavailable"
            logger.warning("Readiness database check failed", extra={"failure": type(exc).__name__})

        if config.background_tasks_enabled:
            manager = getattr(app.state, "redis_manager", None)
            dependencies["redis"] = (
                "ok" if manager is not None and await manager.ping() else "unavailable"
            )

        ready = all(value in {"ok", "not_required"} for value in dependencies.values())
        body = {"status": "ok" if ready else "unavailable", "dependencies": dependencies}
        return body if ready else JSONResponse(status_code=503, content=body)

    @app.get("/health/redis", tags=["system"])
    async def redis_health() -> dict[str, str]:
        manager = getattr(app.state, "redis_manager", None)
        if manager is None:
            return {"status": "disabled" if config.environment == "testing" else "unavailable"}
        healthy = await manager.ping()
        return {"status": "ok" if healthy else "unavailable"}

    @app.get("/health/celery", tags=["system"])
    async def celery_health() -> dict[str, str]:
        if not config.background_tasks_enabled:
            return {"status": "disabled"}
        try:
            from app.background.celery_app import celery_app

            inspector = celery_app.control.inspect(timeout=1.0)
            workers = await asyncio.to_thread(inspector.ping)
            return {"status": "ok" if workers else "unavailable"}
        except Exception as exc:
            logger.info("Celery health check failed", extra={"failure": type(exc).__name__})
            return {"status": "unavailable"}

    app.include_router(v1_router, prefix=f"/api/{config.api_version}")
    app.include_router(auth_router, prefix=f"/api/{config.api_version}")
    app.include_router(ai_router, prefix=f"/api/{config.api_version}")
    return app


app = create_app()
