"""Shared test fixtures."""

import asyncio
import sys
from pathlib import Path

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from alembic import command
from app.core.config import Settings
from app.main import create_app


@pytest.fixture(scope="session")
def event_loop_policy():
    """Use psycopg-compatible selector loops for async tests on Windows."""
    if sys.platform == "win32":
        return asyncio.WindowsSelectorEventLoopPolicy()
    return asyncio.get_event_loop_policy()


@pytest.fixture
def client(migrated_test_database_url: str) -> TestClient:
    """Return a test client for an isolated testing configuration."""
    settings = Settings(_env_file=None)
    app = create_app(
        Settings(
            environment="testing",
            docs_enabled=True,
            cors_origins=[],
            debug=False,
            database_url=settings.test_database_url,
            auth_rate_limit_per_minute=1000,
            background_tasks_enabled=False,
            _env_file=None,
        )
    )
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def migrated_test_database_url() -> str:
    """Migrate only the dedicated test database; never fall back to DATABASE_URL."""
    settings = Settings(_env_file=None)
    test_url = make_url(settings.test_database_url)
    if not test_url.database or "test" not in test_url.database.casefold():
        raise RuntimeError(
            "TEST_DATABASE_URL must point to a dedicated database whose name includes 'test'"
        )

    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.attributes["database_url"] = test_url.render_as_string(hide_password=False)
    command.upgrade(config, "head")
    return test_url.render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def db_engine(migrated_test_database_url):
    """Share a NullPool async engine across database integration tests."""
    engine = create_async_engine(migrated_test_database_url, pool_pre_ping=True, poolclass=NullPool)
    yield engine
    asyncio.run(engine.dispose())


@pytest.fixture
async def db_session(db_engine):
    """Roll every integration test back to its isolated PostgreSQL baseline."""
    connection = await db_engine.connect()
    transaction = await connection.begin()
    factory = async_sessionmaker(
        bind=connection,
        class_=AsyncSession,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    async with factory() as session:
        yield session
    await transaction.rollback()
    await connection.close()
