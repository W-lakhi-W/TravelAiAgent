"""Safe execution of registered agent tools."""

import asyncio
import json
import logging
from dataclasses import dataclass
from time import perf_counter
from typing import Any

from pydantic import ValidationError

from app.agent.registry import AgentContext, ToolRegistry
from app.core.config import Settings
from app.providers.schemas import ToolCall

logger = logging.getLogger(__name__)
MAX_ARGUMENT_BYTES = 16_384
MAX_RESULT_BYTES = 20_000


class _UnknownTool(Exception):
    """Internal sentinel used only for registry misses."""


class _InvalidToolArguments(Exception):
    """Internal sentinel used only for rejected model arguments."""


@dataclass
class ToolExecution:
    call_id: str
    name: str
    content: str
    success: bool
    duration_ms: int


class ToolExecutor:
    def __init__(self, registry: ToolRegistry, settings: Settings) -> None:
        self.registry = registry
        self.settings = settings

    async def execute(self, call: ToolCall, context: AgentContext) -> ToolExecution:
        started = perf_counter()
        tool = self.registry.get(call.name)
        code, message = "unknown_tool", "This tool is not available."
        result: Any = None
        ok = False
        try:
            if tool is None:
                raise _UnknownTool
            if len(call.arguments_json.encode("utf-8")) > MAX_ARGUMENT_BYTES:
                code, message = "invalid_arguments", "Tool arguments are too large."
                raise _InvalidToolArguments
            try:
                parsed = json.loads(call.arguments_json)
            except (json.JSONDecodeError, UnicodeDecodeError):
                code, message = "invalid_arguments", "Tool arguments must contain valid JSON."
                raise _InvalidToolArguments from None
            if not isinstance(parsed, dict):
                code, message = "invalid_arguments", "Tool arguments must be an object."
                raise _InvalidToolArguments
            try:
                arguments = tool.arguments_model.model_validate(parsed)
            except ValidationError:
                code, message = "invalid_arguments", "Tool arguments did not pass validation."
                raise _InvalidToolArguments from None
            result = await asyncio.wait_for(
                tool.handler(context, arguments), timeout=self.settings.agent_tool_timeout_seconds
            )
            ok = True
        except _UnknownTool:
            pass
        except _InvalidToolArguments:
            pass
        except TimeoutError:
            code, message = "tool_timeout", "The tool did not finish in time."
        except Exception as exc:  # tool failures are deliberately not propagated to the model
            code, message = "tool_error", "The tool could not complete the request."
            logger.warning(
                "Agent tool failed", extra={"tool": call.name, "failure": type(exc).__name__}
            )

        duration = max(0, round((perf_counter() - started) * 1000))
        payload = (
            {"ok": True, "data": result}
            if ok
            else {"ok": False, "error": {"code": code, "message": message}}
        )
        try:
            content = json.dumps(payload, default=str, ensure_ascii=False)
        except (TypeError, ValueError):
            content = json.dumps(
                {
                    "ok": False,
                    "error": {
                        "code": "tool_error",
                        "message": "The tool returned an invalid result.",
                    },
                }
            )
            ok = False
        if len(content.encode("utf-8")) > MAX_RESULT_BYTES:
            content = json.dumps(
                {
                    "ok": False,
                    "error": {
                        "code": "result_too_large",
                        "message": "The tool result was too large.",
                    },
                }
            )
            ok = False
        return ToolExecution(call.id, call.name, content, ok, duration)
