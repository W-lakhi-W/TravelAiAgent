"""Travel chat orchestration, including user-owned conversation history."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.orchestrator import AgentOrchestrator
from app.agent.registry import AgentContext, ToolRegistry
from app.core.config import Settings
from app.db.models import User
from app.db.repositories import ConversationRepository, MessageRepository
from app.providers.contracts import LlmPort
from app.providers.errors import ProviderResponseError
from app.providers.schemas import ChatMessage, ToolCall
from app.schemas.ai import (
    AgentExecutionMetadata,
    AgentToolCallSummary,
    AIRequest,
    AIResponse,
    TokenUsageResponse,
)

TRAVEL_SYSTEM_PROMPT = (
    "You are a helpful travel planning assistant. Give clear, practical guidance. "
    "Do not claim that flights, hotels, prices, or bookings have been checked or confirmed. "
    "Do not claim to make bookings or payments. State when current availability or pricing "
    "would need to be verified by a travel provider."
)
MAX_HISTORY_MESSAGES = 20


class ConversationNotFound(LookupError):
    """A conversation is missing or does not belong to the authenticated user."""


class AIChatService:
    """Combine fixed system guidance, owned history, and one user message."""

    def __init__(self, provider: LlmPort, settings: Settings) -> None:
        self.provider = provider
        self.settings = settings
        self.conversations = ConversationRepository()
        self.messages = MessageRepository()

    async def chat(
        self,
        session: AsyncSession,
        *,
        user: User,
        request: AIRequest,
    ) -> AIResponse:
        conversation_id = request.conversation_id
        history: list[ChatMessage] = []
        if conversation_id is not None:
            conversation = await self.conversations.get_for_user(session, user.id, conversation_id)
            if conversation is None:
                raise ConversationNotFound
            recent = await self.messages.list_recent_for_conversation(
                session,
                user_id=user.id,
                conversation_id=conversation_id,
                limit=MAX_HISTORY_MESSAGES,
            )
            history = [
                ChatMessage(role=message.role, content=message.content)
                for message in recent
                if message.role in {"user", "assistant"}
            ]
            # Release the read transaction before waiting for the remote model.
            await session.commit()

        messages = [ChatMessage(role="system", content=TRAVEL_SYSTEM_PROMPT), *history]
        messages.append(ChatMessage(role="user", content=request.message))
        completion = await self.provider.complete(
            messages,
            model=self.settings.groq_model,
            temperature=request.temperature,
            max_tokens=request.max_tokens,
        )
        answer = (completion.content or "").strip()
        if not answer or completion.tool_calls:
            raise ProviderResponseError("groq", "Groq returned an empty or unsupported response")

        if conversation_id is None:
            conversation = await self.conversations.create_for_user(
                session, user_id=user.id, title=request.message[:200]
            )
            conversation_id = conversation.id
        saved_user_message = await self.messages.create_for_conversation(
            session,
            user_id=user.id,
            conversation_id=conversation_id,
            role="user",
            content=request.message,
            created_at=datetime.now(UTC),
        )
        saved_assistant_message = await self.messages.create_for_conversation(
            session,
            user_id=user.id,
            conversation_id=conversation_id,
            role="assistant",
            content=answer,
            created_at=datetime.now(UTC) + timedelta(microseconds=1),
        )
        if saved_user_message is None or saved_assistant_message is None:
            raise ConversationNotFound

        usage = completion.usage
        return AIResponse(
            response=answer,
            model=completion.model or self.settings.groq_model,
            conversation_id=conversation_id,
            usage=(
                TokenUsageResponse(
                    prompt_tokens=usage.prompt_tokens,
                    completion_tokens=usage.completion_tokens,
                    total_tokens=usage.total_tokens,
                )
                if usage is not None
                else None
            ),
        )

    async def agent_chat(
        self, session: AsyncSession, *, user: User, request: AIRequest, registry: ToolRegistry
    ) -> AIResponse:
        """Run the bounded agent loop and persist its complete tool-call protocol."""
        conversation_id = request.conversation_id
        history: list[ChatMessage] = []
        if conversation_id is not None:
            conversation = await self.conversations.get_for_user(session, user.id, conversation_id)
            if conversation is None:
                raise ConversationNotFound
            recent = await self.messages.list_recent_for_conversation(
                session,
                user_id=user.id,
                conversation_id=conversation_id,
                limit=MAX_HISTORY_MESSAGES,
            )
            history = [self._message_from_record(record) for record in recent]
            history = [message for message in history if message is not None]
            await session.commit()

        system = ChatMessage(role="system", content=self.settings.agent_system_prompt)
        user_message = ChatMessage(role="user", content=request.message)
        result = await AgentOrchestrator(self.provider, registry, self.settings).run(
            [system, *history, user_message],
            context=AgentContext(user_id=user.id),
            temperature=request.temperature,
            max_tokens=request.max_tokens,
        )

        if conversation_id is None:
            conversation = await self.conversations.create_for_user(
                session, user_id=user.id, title=request.message[:200]
            )
            conversation_id = conversation.id
        now = datetime.now(UTC)
        records = [user_message, *result.messages]
        for index, message in enumerate(records):
            metadata: dict[str, object] = {}
            if message.tool_calls:
                metadata["tool_calls"] = [call.model_dump() for call in message.tool_calls]
            if message.tool_call_id:
                metadata.update(tool_call_id=message.tool_call_id, tool_name=message.name)
            saved = await self.messages.create_for_conversation(
                session,
                user_id=user.id,
                conversation_id=conversation_id,
                role=message.role,
                content=message.content or "",
                provider_metadata=metadata,
                created_at=now + timedelta(microseconds=index),
            )
            if saved is None:
                raise ConversationNotFound

        usage = result.usage
        return AIResponse(
            response=result.response,
            model=result.model,
            conversation_id=conversation_id,
            usage=(
                TokenUsageResponse(
                    prompt_tokens=usage.prompt_tokens,
                    completion_tokens=usage.completion_tokens,
                    total_tokens=usage.total_tokens,
                )
                if usage is not None
                else None
            ),
            tool_calls=[
                AgentToolCallSummary(
                    name=item.name, success=item.success, duration_ms=item.duration_ms
                )
                for item in result.executions
            ],
            execution_metadata=AgentExecutionMetadata(
                iterations=result.iterations, tool_calls_executed=len(result.executions)
            ),
        )

    @staticmethod
    def _message_from_record(record: object) -> ChatMessage | None:
        role = getattr(record, "role", None)
        if role == "assistant":
            meta = getattr(record, "provider_metadata", {}) or {}
            calls = [ToolCall.model_validate(item) for item in meta.get("tool_calls", [])]
            return ChatMessage(
                role="assistant", content=getattr(record, "content", ""), tool_calls=calls
            )
        if role == "tool":
            meta = getattr(record, "provider_metadata", {}) or {}
            return ChatMessage(
                role="tool",
                content=getattr(record, "content", ""),
                tool_call_id=meta.get("tool_call_id"),
                name=meta.get("tool_name"),
            )
        if role == "user":
            return ChatMessage(role="user", content=getattr(record, "content", ""))
        return None
