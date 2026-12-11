"""Authenticated durable background job status endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_authenticated_user
from app.db.database import get_db_session
from app.db.models import BackgroundJob, User

router = APIRouter(prefix="/jobs", tags=["background jobs"])


def _read(job: BackgroundJob) -> dict:
    return {
        "id": job.id,
        "task_type": job.task_type,
        "status": job.status,
        "resource_type": job.resource_type,
        "resource_id": job.resource_id,
        "progress": job.progress,
        "retry_count": job.retry_count,
        "error_code": job.error_code,
        "message": job.safe_error_message,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "completed_at": job.completed_at,
        "updated_at": job.updated_at,
    }


@router.get("")
async def list_jobs(
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    jobs = (
        await session.scalars(
            select(BackgroundJob)
            .where(BackgroundJob.user_id == user.id)
            .order_by(BackgroundJob.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
    ).all()
    return {"items": [_read(job) for job in jobs]}


@router.get("/{job_id}")
async def get_job(
    job_id: UUID,
    user: Annotated[User, Depends(require_authenticated_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
):
    job = await session.scalar(
        select(BackgroundJob).where(BackgroundJob.id == job_id, BackgroundJob.user_id == user.id)
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return _read(job)
