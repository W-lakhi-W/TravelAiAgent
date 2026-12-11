"""Authenticated memory inspection, approval, editing, and deletion APIs."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_auth_settings, require_authenticated_user
from app.core.config import Settings
from app.db.database import get_db_session
from app.db.models import User
from app.schemas.memory import MemoryPatch, MemorySettingsPatch
from app.services.conversation_memory import MemoryManagementService

router = APIRouter(prefix="/memory", tags=["conversation memory"])


@router.get("")
async def list_memories(
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
):
    items = await MemoryManagementService(settings).list_memories(session, user.id)
    await session.commit()
    return {"items": items}


@router.get("/candidates")
async def list_memory_candidates(
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
):
    items = await MemoryManagementService(settings).list_candidates(session, user.id)
    await session.commit()
    return {"items": items}


@router.get("/settings")
async def get_memory_settings(
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
):
    result = await MemoryManagementService(settings).get_settings(session, user.id)
    await session.commit()
    return result


@router.patch("/settings")
async def patch_memory_settings(
    body: MemorySettingsPatch,
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
):
    result = await MemoryManagementService(settings).patch_settings(session, user.id, body)
    await session.commit()
    return result


@router.post("/candidates/{candidate_id}/approve")
async def approve_memory_candidate(
    candidate_id: UUID,
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
):
    service = MemoryManagementService(settings)
    try:
        result = await service.review_candidate(session, user.id, candidate_id, approve=True)
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Memory candidate not found")
    await session.commit()
    return result


@router.post("/candidates/{candidate_id}/reject")
async def reject_memory_candidate(
    candidate_id: UUID,
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
):
    result = await MemoryManagementService(settings).review_candidate(
        session, user.id, candidate_id, approve=False
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Memory candidate not found")
    await session.commit()
    return result


@router.patch("/{memory_id}")
async def patch_memory(
    memory_id: UUID,
    body: MemoryPatch,
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
):
    service = MemoryManagementService(settings)
    try:
        result = await service.patch_memory(
            session,
            user.id,
            memory_id,
            body.memory_value,
            expires_at=body.expires_at,
            set_expiration="expires_at" in body.model_fields_set,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Memory not found")
    await session.commit()
    return result


@router.delete("/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_memory(
    memory_id: UUID,
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_auth_settings)],
) -> Response:
    deleted = await MemoryManagementService(settings).delete_memory(session, user.id, memory_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Memory not found")
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
