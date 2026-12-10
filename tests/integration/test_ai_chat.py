"""Authenticated chat route tests with a mocked Groq SDK object."""

import uuid
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient
from groq import APIConnectionError, APITimeoutError, AuthenticationError, RateLimitError
from pydantic import BaseModel, ConfigDict

from app.agent.registry import ToolDefinition
from app.providers.groq import GroqProvider


def _completion(text: str):
    return SimpleNamespace(
        model="openai/gpt-oss-120b",
        choices=[SimpleNamespace(message=SimpleNamespace(content=text, tool_calls=None))],
        usage=SimpleNamespace(prompt_tokens=22, completion_tokens=31, total_tokens=53),
    )


class FakeGroqCompletions:
    def __init__(self) -> None:
        self.requests = []

    async def create(self, **kwargs):
        self.requests.append(kwargs)
        return _completion("A practical answer with no booking claims.")


def _register_and_login(client: TestClient) -> tuple[str, str]:
    email = f"chat-{uuid.uuid4().hex}@example.com"
    payload = {
        "email": email,
        "password": "Travel-chat-test-52!",
        "full_name": "Chat Test",
    }
    assert client.post("/api/v1/auth/register", json=payload).status_code == 201
    response = client.post(
        "/api/v1/auth/login",
        data={"username": email, "password": payload["password"]},
    )
    assert response.status_code == 200
    return email, response.json()["access_token"]


def test_chat_requires_auth_uses_mocked_sdk_and_persists_owned_history(client) -> None:
    sdk = FakeGroqCompletions()
    client.app.state.providers.groq = GroqProvider(
        SimpleNamespace(chat=SimpleNamespace(completions=sdk))
    )
    assert client.post("/api/v1/ai/chat", json={"message": "Plan a short trip"}).status_code == 401

    email, access_token = _register_and_login(client)
    headers = {"Authorization": f"Bearer {access_token}"}
    first = client.post(
        "/api/v1/ai/chat",
        headers=headers,
        json={"message": "Plan a three-day trip", "temperature": 0.2, "max_tokens": 200},
    )
    assert first.status_code == 200
    payload = first.json()
    assert payload["response"] == "A practical answer with no booking claims."
    assert payload["model"] == "openai/gpt-oss-120b"
    assert payload["usage"] == {
        "prompt_tokens": 22,
        "completion_tokens": 31,
        "total_tokens": 53,
    }
    assert "travel planning assistant" in sdk.requests[0]["messages"][0]["content"]
    assert sdk.requests[0]["temperature"] == 0.2
    assert sdk.requests[0]["max_completion_tokens"] == 200
    assert "hashed_password" not in first.text

    second = client.post(
        "/api/v1/ai/chat",
        headers=headers,
        json={"message": "What did I ask?", "conversation_id": payload["conversation_id"]},
    )
    assert second.status_code == 200
    sent_messages = sdk.requests[1]["messages"]
    assert [item["role"] for item in sent_messages] == ["system", "user", "assistant", "user"]
    assert sent_messages[1]["content"] == "Plan a three-day trip"

    other_email, other_token = _register_and_login(client)
    assert other_email != email
    cross_user = client.post(
        "/api/v1/ai/chat",
        headers={"Authorization": f"Bearer {other_token}"},
        json={"message": "Read this", "conversation_id": payload["conversation_id"]},
    )
    assert cross_user.status_code == 404
    assert len(sdk.requests) == 2


def test_chat_schema_rejects_empty_and_out_of_range_values(client) -> None:
    _, access_token = _register_and_login(client)
    headers = {"Authorization": f"Bearer {access_token}"}
    for payload in (
        {"message": "  "},
        {"message": "hello", "temperature": 2.1},
        {"message": "hello", "max_tokens": 5000},
        {"message": "hello", "system_prompt": "override"},
    ):
        assert client.post("/api/v1/ai/chat", headers=headers, json=payload).status_code == 422


def test_provider_failures_are_mapped_and_secrets_are_not_exposed(client, caplog) -> None:
    _, access_token = _register_and_login(client)
    headers = {"Authorization": f"Bearer {access_token}"}

    def call_with_error(error):
        async def create(**_kwargs):
            raise error

        client.app.state.providers.groq = GroqProvider(
            SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        )
        return client.post("/api/v1/ai/chat", headers=headers, json={"message": "Help"})

    missing = GroqProvider(None)
    client.app.state.providers.groq = missing
    missing_response = client.post("/api/v1/ai/chat", headers=headers, json={"message": "Help"})
    assert missing_response.status_code == 503

    secret = "mocked-groq-key-never-log"
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    invalid_response = httpx.Response(401, request=request)
    invalid_error = AuthenticationError(
        f"Invalid key {secret}", response=invalid_response, body=None
    )
    sdk_invalid = call_with_error(invalid_error)
    assert sdk_invalid.status_code == 503
    assert secret not in sdk_invalid.text
    assert secret not in caplog.text

    rate_error = RateLimitError(
        "rate limited", response=httpx.Response(429, request=request), body=None
    )
    timed_out = APITimeoutError(request=request)
    disconnected = APIConnectionError(request=request)
    assert call_with_error(rate_error).status_code == 429
    assert call_with_error(timed_out).status_code == 504
    assert call_with_error(disconnected).status_code == 503

    async def empty_choices(**_kwargs):
        return SimpleNamespace(model="mock-model", choices=[], usage=None)

    client.app.state.providers.groq = GroqProvider(
        SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=empty_choices)))
    )
    invalid_payload = client.post("/api/v1/ai/chat", headers=headers, json={"message": "Help"})
    assert invalid_payload.status_code == 502


def test_agent_chat_executes_registered_tool_and_persists_tool_protocol(client) -> None:
    class CityArgs(BaseModel):
        model_config = ConfigDict(extra="forbid")
        city: str

    class ScriptedGroq:
        def __init__(self):
            self.requests = []

        async def create(self, **kwargs):
            self.requests.append(kwargs)
            if len(self.requests) == 1:
                call = SimpleNamespace(
                    id="call-1",
                    function=SimpleNamespace(name="lookup_city", arguments='{"city":"Oslo"}'),
                )
                message = SimpleNamespace(content=None, tool_calls=[call])
            else:
                message = SimpleNamespace(content="Oslo lookup complete.", tool_calls=None)
            return SimpleNamespace(
                model="openai/gpt-oss-120b",
                choices=[SimpleNamespace(message=message)],
                usage=None,
            )

    _, access_token = _register_and_login(client)
    seen = []

    async def lookup(context, args):
        seen.append((context.user_id, args.city))
        return {"requested_city": args.city}

    registry = client.app.state.agent_tool_registry
    registry.register(ToolDefinition("lookup_city", "Lookup city information", CityArgs, lookup))
    sdk = ScriptedGroq()
    client.app.state.providers.groq = GroqProvider(
        SimpleNamespace(chat=SimpleNamespace(completions=sdk))
    )
    headers = {"Authorization": f"Bearer {access_token}"}

    assert client.post("/api/v1/ai/agent/chat", json={"message": "Check Oslo"}).status_code == 401
    response = client.post("/api/v1/ai/agent/chat", headers=headers, json={"message": "Check Oslo"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["response"] == "Oslo lookup complete."
    assert body["tool_calls"] == [
        {
            "name": "lookup_city",
            "success": True,
            "duration_ms": body["tool_calls"][0]["duration_ms"],
        }
    ]
    assert body["execution_metadata"] == {"iterations": 2, "tool_calls_executed": 1}
    assert seen[0][1] == "Oslo"
    first_request_messages = sdk.requests[0]["messages"]
    assert first_request_messages[0]["role"] == "system"
    registered_tool_names = {tool["function"]["name"] for tool in sdk.requests[0]["tools"]}
    assert "lookup_city" in registered_tool_names
    assert sdk.requests[1]["messages"][-1]["role"] == "tool"
    assert sdk.requests[1]["messages"][-1]["tool_call_id"] == "call-1"

    # Existing conversation history restores the assistant call and tool result protocol.
    continued = client.post(
        "/api/v1/ai/agent/chat",
        headers=headers,
        json={"message": "Continue", "conversation_id": body["conversation_id"]},
    )
    assert continued.status_code == 200
    roles = [item["role"] for item in sdk.requests[2]["messages"]]
    assert roles == ["system", "user", "assistant", "tool", "assistant", "user"]
