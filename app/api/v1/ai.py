"""Authenticated AI chat endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.orchestrator import AgentIterationLimit
from app.auth.dependencies import get_auth_settings, require_authenticated_user
from app.core.config import Settings
from app.db.database import get_db_session
from app.db.models import User
from app.providers.dependencies import get_provider_registry
from app.providers.registry import ProviderRegistry
from app.schemas.ai import AIRequest, AIResponse
from app.services.ai_chat import AIChatService, ConversationNotFound

router = APIRouter(prefix="/ai", tags=["ai"])


@router.post("/chat", response_model=AIResponse)
async def chat(
    payload: AIRequest,
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    providers: Annotated[ProviderRegistry, Depends(get_provider_registry)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
) -> AIResponse:
    """Generate a travel response using only this user's conversation history."""
    try:
        return await AIChatService(providers.groq, settings).chat(
            session, user=user, request=payload
        )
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
) -> AIResponse:
    """Run an authenticated agent turn using only explicitly registered tools."""
    registry = request.app.state.agent_tool_registry
    try:
        return await AIChatService(providers.groq, settings).agent_chat(
            session, user=user, request=payload, registry=registry
        )
    except ConversationNotFound as exc:
        raise HTTPException(status_code=404, detail="Conversation not found") from exc
    except AgentIterationLimit as exc:
        raise HTTPException(
            status_code=502, detail="The assistant could not complete this request"
        ) from exc
