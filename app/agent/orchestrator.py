"""Bounded LLM/tool orchestration loop."""

from dataclasses import dataclass

from app.agent.executor import ToolExecution, ToolExecutor
from app.agent.registry import AgentContext, ToolRegistry
from app.core.config import Settings
from app.providers.contracts import LlmPort
from app.providers.errors import ProviderResponseError
from app.providers.schemas import ChatMessage, TokenUsage


class AgentIterationLimit(RuntimeError):
    """The model kept requesting tools until the configured limit."""


@dataclass
class AgentResult:
    response: str
    model: str
    usage: TokenUsage | None
    messages: list[ChatMessage]
    executions: list[ToolExecution]
    iterations: int


class AgentOrchestrator:
    def __init__(self, provider: LlmPort, registry: ToolRegistry, settings: Settings) -> None:
        self.provider = provider
        self.registry = registry
        self.settings = settings
        self.executor = ToolExecutor(registry, settings)

    async def run(
        self,
        messages: list[ChatMessage],
        *,
        context: AgentContext,
        temperature: float,
        max_tokens: int,
    ) -> AgentResult:
        additions: list[ChatMessage] = []
        executions: list[ToolExecution] = []
        enabled_tools = (
            self.registry.definitions() if self.settings.agent_enable_tool_calling else []
        )
        for iteration in range(1, self.settings.agent_max_iterations + 1):
            completion = await self.provider.complete(
                [*messages, *additions],
                model=self.settings.groq_model,
                tools=enabled_tools or None,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            calls = completion.tool_calls
            if not calls:
                answer = (completion.content or "").strip()
                if not answer:
                    raise ProviderResponseError("groq", "Groq returned an empty response")
                additions.append(ChatMessage(role="assistant", content=answer))
                return AgentResult(
                    answer, completion.model, completion.usage, additions, executions, iteration
                )
            if not enabled_tools or not self.settings.agent_enable_tool_calling:
                raise ProviderResponseError("groq", "Tool calling is not available")
            if iteration == self.settings.agent_max_iterations:
                raise AgentIterationLimit
            if any(not call.id or not call.name for call in calls) or len(
                {c.id for c in calls}
            ) != len(calls):
                raise ProviderResponseError("groq", "Groq returned malformed tool calls")
            additions.append(
                ChatMessage(role="assistant", content=completion.content, tool_calls=calls)
            )
            for call in calls:
                execution = await self.executor.execute(call, context)
                executions.append(execution)
                additions.append(
                    ChatMessage(
                        role="tool", name=call.name, tool_call_id=call.id, content=execution.content
                    )
                )
        raise AgentIterationLimit
