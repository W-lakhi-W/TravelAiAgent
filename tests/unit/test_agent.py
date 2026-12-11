"""Shared registry and executor safety tests used by the LangGraph tool node."""

import json
from uuid import uuid4

import pytest
from pydantic import BaseModel, ConfigDict

from app.agent.executor import ToolExecutor
from app.agent.registry import AgentContext, ToolDefinition, ToolRegistry
from app.core.config import Settings
from app.providers.schemas import ToolCall


class CityArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    city: str


@pytest.mark.asyncio
async def test_executor_validates_unknown_tools_and_arguments():
    async def lookup(_context, _args):
        raise AssertionError("invalid tool call must not execute")

    registry = ToolRegistry()
    registry.register(ToolDefinition("lookup_city", "Lookup city", CityArgs, lookup))
    executor = ToolExecutor(registry, Settings(_env_file=None))

    unknown = await executor.execute(
        ToolCall(id="unknown", name="shell", arguments_json="{}"),
        AgentContext(uuid4()),
    )
    invalid = await executor.execute(
        ToolCall(
            id="invalid",
            name="lookup_city",
            arguments_json='{"city":"Oslo","user_id":"forged"}',
        ),
        AgentContext(uuid4()),
    )

    assert json.loads(unknown.content)["error"]["code"] == "unknown_tool"
    assert json.loads(invalid.content)["error"]["code"] == "invalid_arguments"
    assert not unknown.success and not invalid.success


@pytest.mark.asyncio
async def test_executor_sanitizes_handler_failures():
    async def broken(_context, _args):
        raise RuntimeError("private provider response")

    registry = ToolRegistry()
    registry.register(ToolDefinition("lookup_city", "Lookup city", CityArgs, broken))
    execution = await ToolExecutor(registry, Settings(_env_file=None)).execute(
        ToolCall(id="error", name="lookup_city", arguments_json='{"city":"Oslo"}'),
        AgentContext(uuid4()),
    )

    assert not execution.success
    assert json.loads(execution.content)["error"]["code"] == "tool_error"
    assert "private provider response" not in execution.content


def test_registry_rejects_user_id_argument():
    class UnsafeArgs(BaseModel):
        model_config = ConfigDict(extra="forbid")
        user_id: str

    async def handler(_context, _args):
        return None

    with pytest.raises(ValueError, match="trusted user identity"):
        ToolRegistry().register(ToolDefinition("unsafe", "Unsafe", UnsafeArgs, handler))
