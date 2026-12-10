"""Explicit, validated registry of callable application tools."""

import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from pydantic import BaseModel


@dataclass(frozen=True)
class AgentContext:
    """Trusted request identity, supplied by authentication middleware."""

    user_id: UUID


ToolHandler = Callable[[AgentContext, BaseModel], Awaitable[Any]]


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    arguments_model: type[BaseModel]
    handler: ToolHandler


class ToolRegistry:
    """Tools are registered by trusted application code; model output only selects names."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, tool: ToolDefinition) -> None:
        if not tool.name.isidentifier() or tool.name.startswith("__"):
            raise ValueError("Tool name must be a safe identifier")
        if tool.name in self._tools:
            raise ValueError("Tool names must be unique")
        if tool.arguments_model.model_config.get("extra") != "forbid":
            raise ValueError("Tool arguments models must forbid unknown fields")
        schema = tool.arguments_model.model_json_schema()

        def has_user_id(value: Any) -> bool:
            if isinstance(value, dict):
                return "user_id" in value.get("properties", {}) or any(
                    has_user_id(item) for item in value.values()
                )
            if isinstance(value, list):
                return any(has_user_id(item) for item in value)
            return False

        if has_user_id(schema):
            raise ValueError("Tool arguments cannot accept trusted user identity")
        if not inspect.iscoroutinefunction(tool.handler):
            raise ValueError("Tool handlers must be async")
        self._tools[tool.name] = tool

    def get(self, name: str) -> ToolDefinition | None:
        return self._tools.get(name)

    def definitions(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.arguments_model.model_json_schema(),
                },
            }
            for tool in self._tools.values()
        ]

    def __bool__(self) -> bool:
        return bool(self._tools)
