"""Authenticated AI chat endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_auth_settings, require_authenticated_user
from app.core.config import Settings
from app.db.database import get_db_session
from app.db.models import User
from app.providers.dependencies import get_provider_registry
from app.providers.registry import ProviderRegistry
from app.schemas.ai import AIRequest, AIResponse
from app.services.ai_chat import AIChatService, ConversationNotFound, IdempotencyConflict

router = APIRouter(prefix="/ai", tags=["ai"])


@router.post("/chat", response_model=AIResponse)
async def chat(
    payload: AIRequest,
    request: Request,
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
) -> AIResponse:
    """Generate a travel response using only this user's conversation history."""
    graph = request.app.state.agent_graph
    try:
        return await AIChatService(
            providers.groq,
            settings,
            memory_context=graph.memory_context,
            memory_maintenance=graph.memory_maintenance,
        ).chat(session, user=user, request=payload)
    except ConversationNotFound as exc:
        raise HTTPException(status_code=404, detail="Conversation not found") from exc


@router.post("/agent/chat", response_model=AIResponse)
async def agent_chat(
    payload: AIRequest,
    request: Request,
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
    idempotency_key: Annotated[
        str | None, Header(alias="Idempotency-Key", min_length=1, max_length=160)
    ] = None,
) -> AIResponse:
    """Run an authenticated agent turn using only explicitly registered tools."""
    registry = request.app.state.agent_tool_registry
    try:
        return await AIChatService(providers.groq, settings).agent_chat(
            session,
            user=user,
            request=payload,
            registry=registry,
            graph=request.app.state.agent_graph,
            idempotency_key=idempotency_key,
        )
    except ConversationNotFound as exc:
        raise HTTPException(status_code=404, detail="Conversation not found") from exc
    except IdempotencyConflict as exc:
        raise HTTPException(
            status_code=409, detail="Idempotency-Key was already used for another request"
        ) from exc
