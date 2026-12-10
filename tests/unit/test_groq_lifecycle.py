"""Groq SDK lifecycle tests that do not make provider requests."""

from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.config import Settings
from app.main import create_app
from app.providers.groq import GroqProvider


def test_live_groq_sdk_client_is_created_and_app_starts() -> None:
    settings = Settings(
        environment="testing",
        use_mock_providers=False,
        groq_api_key=SecretStr("fake-test-key-not-used-for-network"),
        database_url=Settings(_env_file=None).test_database_url,
        _env_file=None,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert isinstance(app.state.providers.groq, GroqProvider)
        assert app.state.providers.groq.client is not None
