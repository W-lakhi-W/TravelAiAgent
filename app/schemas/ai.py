"""Validated AI chat API contracts."""

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AIRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=20_000)
    conversation_id: uuid.UUID | None = None
    temperature: float = Field(default=0.7, ge=0, le=2)
    max_tokens: int = Field(default=800, ge=1, le=4096)

    @field_validator("message")
    @classmethod
    def require_non_whitespace_message(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Message must not be empty")
        return value


class TokenUsageResponse(BaseModel):
    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)


class AIResponse(BaseModel):
    response: str
    model: str
    conversation_id: uuid.UUID | None = None
    usage: TokenUsageResponse | None = None
    tool_calls: list["AgentToolCallSummary"] = Field(default_factory=list)
    execution_metadata: "AgentExecutionMetadata | None" = None
    execution_status: Literal["completed", "awaiting_approval", "failed"] | None = None
    execution_id: str | None = None


class AgentToolCallSummary(BaseModel):
    name: str
    success: bool
    duration_ms: int = Field(ge=0)


class AgentExecutionMetadata(BaseModel):
    iterations: int = Field(ge=1)
    tool_calls_executed: int = Field(ge=0)
