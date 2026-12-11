"""Validated contracts for user-controlled conversational memory."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import AwareDatetime, Field, field_validator, model_validator

from app.schemas.travel import Schema


class MemorySettingsPatch(Schema):
    long_term_memory_enabled: bool | None = None
    conversation_summarization_enabled: bool | None = None
    memory_extraction_enabled: bool | None = None

    @model_validator(mode="after")
    def require_setting(self) -> MemorySettingsPatch:
        if all(value is None for value in self.model_dump().values()):
            raise ValueError("At least one memory setting is required")
        return self


class MemoryPatch(Schema):
    memory_value: str = Field(min_length=1, max_length=1000)
    expires_at: AwareDatetime | None = None

    @field_validator("memory_value")
    @classmethod
    def normalize_value(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Memory value cannot be blank")
        return value


class MemoryItem(Schema):
    id: UUID
    memory_type: str
    memory_key: str
    memory_value: str
    source_conversation_id: UUID | None = None
    status: str = "active"
    approved_at: datetime | None = None
    expires_at: datetime | None = None


class MemoryCandidateItem(Schema):
    id: UUID
    conversation_id: UUID
    memory_type: str
    memory_key: str
    proposed_value: str
    evidence: str
    status: str
    created_at: datetime


class MemorySettingsRead(Schema):
    long_term_memory_enabled: bool
    conversation_summarization_enabled: bool
    memory_extraction_enabled: bool


class MemoryCandidateReview(Schema):
    status: str
    reviewed_at: datetime
