"""Agent loop tests with a local fake provider and fake tools."""

import json
from uuid import uuid4

import pytest
from pydantic import BaseModel, ConfigDict

from app.agent.orchestrator import AgentIterationLimit, AgentOrchestrator
from app.agent.registry import AgentContext, ToolDefinition, ToolRegistry
from app.core.config import Settings
from app.providers.errors import ProviderResponseError
from app.providers.schemas import ChatCompletion, SourceInfo, ToolCall


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")
    city: str


class FakeProvider:
    def __init__(self, completions):
        self.completions = iter(completions)
        self.requests = []

    async def complete(self, messages, **kwargs):
        self.requests.append((messages, kwargs))
        return next(self.completions)


def completion(*, content=None, calls=None):
    return ChatCompletion(
        content=content,
        tool_calls=calls or [],
        model="mock-model",
        source=SourceInfo(provider="mock"),
    )


def test_normal_response_without_tools():
    async def run():
        provider = FakeProvider([completion(content="Hello")])
        result = await AgentOrchestrator(provider, ToolRegistry(), Settings(_env_file=None)).run(
            [], context=AgentContext(uuid4()), temperature=0.2, max_tokens=100
        )
        assert result.response == "Hello"
        assert result.executions == []

    import asyncio

    asyncio.run(run())


@pytest.mark.asyncio
async def test_multiple_calls_are_validated_and_user_identity_is_trusted_context():
    seen = []

    async def handler(context, args):
        seen.append((context.user_id, args.city))
        return {"city": args.city}

    registry = ToolRegistry()
    registry.register(ToolDefinition("lookup", "Look up a city", Args, handler))
    provider = FakeProvider(
        [
            completion(
                calls=[
                    ToolCall(id="1", name="lookup", arguments_json='{"city":"Oslo"}'),
                    ToolCall(id="2", name="lookup", arguments_json='{"city":"Lima"}'),
                ]
            ),
            completion(content="Done"),
        ]
    )
    user_id = uuid4()
    result = await AgentOrchestrator(provider, registry, Settings(_env_file=None)).run(
        [], context=AgentContext(user_id), temperature=0.2, max_tokens=100
    )
    assert result.response == "Done"
    assert seen == [(user_id, "Oslo"), (user_id, "Lima")]
    assert [m.role for m in result.messages] == ["assistant", "tool", "tool", "assistant"]
    payload = provider.requests[1][0]
    assert payload[0].tool_calls[1].id == "2"
    assert payload[2].tool_call_id == "2"


@pytest.mark.asyncio
async def test_unknown_tool_and_invalid_arguments_return_safe_error_results():
    registry = ToolRegistry()

    async def handler(context, args):
        raise AssertionError("not registered")

    registry.register(ToolDefinition("lookup", "Look up a city", Args, handler))
    provider = FakeProvider(
        [
            completion(calls=[ToolCall(id="1", name="evil", arguments_json="{}")]),
            completion(
                calls=[ToolCall(id="2", name="lookup", arguments_json='{"city":"X","user_id":"x"}')]
            ),
            completion(content="Could not verify"),
        ]
    )
    result = await AgentOrchestrator(provider, registry, Settings(_env_file=None)).run(
        [], context=AgentContext(uuid4()), temperature=0.2, max_tokens=100
    )
    assert result.response == "Could not verify"
    errors = [json.loads(message.content) for message in result.messages if message.role == "tool"]
    assert errors[0]["error"]["code"] == "unknown_tool"
    assert errors[1]["error"]["code"] == "invalid_arguments"


@pytest.mark.asyncio
async def test_iteration_limit_does_not_execute_unfinished_calls():
    runs = 0

    async def handler(context, args):
        nonlocal runs
        runs += 1

    registry = ToolRegistry()
    registry.register(ToolDefinition("lookup", "Look up a city", Args, handler))
    settings = Settings(_env_file=None, agent_max_iterations=1)
    provider = FakeProvider(
        [completion(calls=[ToolCall(id="1", name="lookup", arguments_json='{"city":"X"}')])]
    )
    with pytest.raises(AgentIterationLimit):
        await AgentOrchestrator(provider, registry, settings).run(
            [], context=AgentContext(uuid4()), temperature=0.2, max_tokens=100
        )
    assert runs == 0


@pytest.mark.asyncio
async def test_sequential_tool_rounds_and_tool_exception_are_safe():
    async def failing_handler(context, args):
        raise RuntimeError("sensitive internal details")

    registry = ToolRegistry()
    registry.register(ToolDefinition("lookup", "Look up a city", Args, failing_handler))
    provider = FakeProvider(
        [
            completion(calls=[ToolCall(id="1", name="lookup", arguments_json='{"city":"A"}')]),
            completion(calls=[ToolCall(id="2", name="lookup", arguments_json='{"city":"B"}')]),
            completion(content="The lookup could not be completed."),
        ]
    )
    result = await AgentOrchestrator(provider, registry, Settings(_env_file=None)).run(
        [], context=AgentContext(uuid4()), temperature=0.2, max_tokens=100
    )
    assert result.iterations == 3
    assert len(result.executions) == 2
    assert all(not item.success for item in result.executions)
    contents = " ".join(item.content or "" for item in result.messages)
    assert "sensitive internal details" not in contents


@pytest.mark.asyncio
async def test_duplicate_malformed_tool_call_ids_are_rejected():
    registry = ToolRegistry()

    async def handler(context, args):
        return None

    registry.register(ToolDefinition("lookup", "Look up a city", Args, handler))
    duplicate = ToolCall(id="same", name="lookup", arguments_json='{"city":"A"}')
    provider = FakeProvider([completion(calls=[duplicate, duplicate])])
    with pytest.raises(ProviderResponseError):
        await AgentOrchestrator(provider, registry, Settings(_env_file=None)).run(
            [], context=AgentContext(uuid4()), temperature=0.2, max_tokens=100
        )


def test_registry_rejects_user_id_argument():
    class UnsafeArgs(BaseModel):
        user_id: str

    registry = ToolRegistry()
    with pytest.raises(ValueError):
        registry.register(ToolDefinition("unsafe", "Unsafe", UnsafeArgs, lambda *_: None))
