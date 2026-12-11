"""PostgreSQL memory approval, context, summarization, and privacy tests."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.core.config import Settings
from app.db.models import (
    Conversation,
    ConversationSummary,
    MemoryCandidate,
    MemorySettings,
    Message,
    TravelPreference,
    User,
    UserMemory,
)
from app.schemas.memory import MemorySettingsPatch
from app.services.conversation_memory import (
    ConversationMemoryMaintenance,
    ConversationSummaryOutput,
    MemoryCandidateReview,
    MemoryContextService,
    MemoryExtraction,
    MemoryManagementService,
)
from app.services.security import hash_password


def _auth_headers(client):
    email = f"memory-api-{uuid4().hex}@example.test"
    password = "Memory-api-test-password-52!"
    assert (
        client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": password, "full_name": "Memory API"},
        ).status_code
        == 201
    )
    login = client.post("/api/v1/auth/login", data={"username": email, "password": password})
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


async def _user(session) -> User:
    user = User(
        email=f"memory-{uuid4().hex}@example.test",
        hashed_password=hash_password("Memory-test-password-52!"),
        full_name="Memory Test",
    )
    session.add(user)
    await session.flush()
    return user


async def _conversation(session, user_id):
    conversation = Conversation(user_id=user_id, title="Travel conversation")
    session.add(conversation)
    await session.flush()
    return conversation


class _StructuredInvoker:
    def __init__(self, schema, calls):
        self.schema = schema
        self.calls = calls

    async def ainvoke(self, prompt):
        self.calls.append(str(prompt))
        if self.schema is MemoryExtraction:
            return MemoryExtraction(
                candidates=[
                    {
                        "memory_type": "preference",
                        "memory_key": "travel_interests",
                        "proposed_value": "nature-focused destinations",
                        "evidence": "I prefer nature-focused trips",
                        "confidence": 0.96,
                    }
                ]
            )
        return ConversationSummaryOutput(
            summary="The user is planning travel and prefers nature-focused destinations.",
            important_requirements=["nature-focused destinations"],
            decisions=["Prefers nature-focused trips"],
            unresolved_questions=["Which destination?"],
            active_trip_context=[],
        )


class _StructuredModel:
    def __init__(self):
        self.calls = []

    def with_structured_output(self, schema):
        return _StructuredInvoker(schema, self.calls)


class _BrokenStructuredModel:
    def with_structured_output(self, _schema):
        return self

    async def ainvoke(self, _prompt):
        raise RuntimeError("mock structured-output failure")


@pytest.mark.asyncio
async def test_candidate_is_pending_until_user_approval_and_can_be_managed(db_session):
    owner = await _user(db_session)
    other = await _user(db_session)
    conversation = await _conversation(db_session, owner.id)
    settings = Settings(_env_file=None, environment="testing")
    management = MemoryManagementService(settings)
    model = _StructuredModel()
    maintenance = ConversationMemoryMaintenance(model, settings, enable_llm=True)

    await maintenance._extract_candidates(
        db_session,
        owner.id,
        conversation.id,
        "I prefer nature-focused trips",
    )
    await maintenance._extract_candidates(
        db_session,
        owner.id,
        conversation.id,
        "I prefer nature-focused trips",
    )
    candidates = await management.list_candidates(db_session, owner.id)
    assert len(candidates) == 1
    assert await management.list_memories(db_session, owner.id) == []

    assert (
        await management.review_candidate(db_session, other.id, candidates[0].id, approve=True)
        is None
    )
    reviewed = await management.review_candidate(
        db_session, owner.id, candidates[0].id, approve=True
    )
    assert isinstance(reviewed, MemoryCandidateReview)
    assert reviewed.status == "approved"
    memories = await management.list_memories(db_session, owner.id)
    assert memories[0].memory_value == "nature-focused destinations"
    # Unsupported preference keys use the approved-memory table, never pending candidates.
    active = await db_session.scalar(
        select(UserMemory).where(UserMemory.user_id == owner.id, UserMemory.status == "active")
    )
    assert active is not None

    edited = await management.patch_memory(
        db_session, owner.id, active.id, "national parks and hiking"
    )
    assert edited is not None and edited.memory_value == "national parks and hiking"
    expired = await management.patch_memory(
        db_session,
        owner.id,
        active.id,
        "national parks and hiking",
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
        set_expiration=True,
    )
    assert expired is not None and expired.expires_at is not None
    assert await management.list_memories(db_session, owner.id) == []
    assert await management.delete_memory(db_session, owner.id, active.id)
    assert await management.list_memories(db_session, owner.id) == []


@pytest.mark.asyncio
async def test_existing_travel_preferences_are_authoritative_and_memory_settings_gate_approval(
    db_session,
):
    owner = await _user(db_session)
    conversation = await _conversation(db_session, owner.id)
    candidate = MemoryCandidate(
        user_id=owner.id,
        conversation_id=conversation.id,
        memory_type="preference",
        memory_key="dietary_preferences",
        proposed_value="vegetarian",
        evidence="I am vegetarian when I travel",
        status="pending",
    )
    settings = Settings(_env_file=None, environment="testing")
    management = MemoryManagementService(settings)
    db_session.add(candidate)
    await db_session.flush()
    await management.patch_settings(
        db_session,
        owner.id,
        MemorySettingsPatch(long_term_memory_enabled=False),
    )
    with pytest.raises(ValueError, match="disabled"):
        await management.review_candidate(db_session, owner.id, candidate.id, approve=True)
    await management.patch_settings(
        db_session,
        owner.id,
        MemorySettingsPatch(long_term_memory_enabled=True),
    )
    await management.review_candidate(db_session, owner.id, candidate.id, approve=True)
    preference = await db_session.scalar(
        select(TravelPreference).where(TravelPreference.user_id == owner.id)
    )
    assert preference is not None
    assert preference.dietary_preferences == ["vegetarian"]
    # No duplicate UserMemory row is created for an existing TravelPreference field.
    assert (
        await db_session.scalar(select(UserMemory.id).where(UserMemory.user_id == owner.id)) is None
    )
    memory = (await management.list_memories(db_session, owner.id))[0]
    assert memory.memory_key == "dietary_preferences"
    assert await management.delete_memory(db_session, owner.id, memory.id)
    assert preference.dietary_preferences == []


@pytest.mark.asyncio
async def test_context_retrieval_filters_irrelevant_expired_pending_and_other_users(db_session):
    owner = await _user(db_session)
    other = await _user(db_session)
    conversation = await _conversation(db_session, owner.id)
    db_session.add_all(
        [
            UserMemory(
                user_id=owner.id,
                memory_type="preference",
                memory_key="accommodation_preferences",
                memory_value="quiet guesthouses",
                status="active",
            ),
            UserMemory(
                user_id=owner.id,
                memory_type="preference",
                memory_key="preferred_budget_range",
                memory_value="under 100 dollars",
                status="active",
                expires_at=datetime.now(UTC) - timedelta(days=1),
            ),
            UserMemory(
                user_id=owner.id,
                memory_type="preference",
                memory_key="transportation_preferences",
                memory_value="trains",
                status="active",
            ),
            MemoryCandidate(
                user_id=owner.id,
                conversation_id=conversation.id,
                memory_type="preference",
                memory_key="preferred_destinations",
                proposed_value="Japan",
                evidence="I prefer Japan",
                status="pending",
            ),
            Message(conversation_id=conversation.id, role="user", content="Where should I stay?"),
        ]
    )
    await db_session.flush()
    settings = Settings(
        _env_file=None,
        environment="testing",
        memory_context_token_budget=1200,
        memory_response_token_reserve=200,
        memory_recent_message_limit=4,
    )
    service = MemoryContextService(settings)
    context = await service.load(
        db_session,
        user_id=owner.id,
        conversation_id=conversation.id,
        current_request="Where should I stay?",
    )
    assert "quiet guesthouses" in context
    assert "under 100 dollars" not in context
    assert '"value": "trains"' not in context
    assert "Japan" not in context
    assert (
        len(context)
        <= (settings.memory_context_token_budget - settings.memory_response_token_reserve) * 4
    )
    unrelated = await service.load(
        db_session,
        user_id=owner.id,
        conversation_id=conversation.id,
        current_request="What is the weather forecast?",
    )
    assert "quiet guesthouses" not in unrelated

    wrong_owner = await service.load(
        db_session,
        user_id=other.id,
        conversation_id=conversation.id,
        current_request="Where should I stay?",
    )
    assert wrong_owner == ""

    db_session.add(MemorySettings(user_id=owner.id, long_term_memory_enabled=False))
    await db_session.flush()
    disabled = await service.load(
        db_session,
        user_id=owner.id,
        conversation_id=conversation.id,
        current_request="Where should I stay?",
    )
    assert "quiet guesthouses" not in disabled
    assert "Where should I stay?" in disabled


def test_sensitive_memory_candidate_values_are_rejected():
    from pydantic import ValidationError

    from app.services.conversation_memory import ExtractedPreference

    with pytest.raises(ValidationError):
        ExtractedPreference(
            memory_type="preference",
            memory_key="preferred_travel_style",
            proposed_value="password: super-secret-123",
            evidence="I prefer calm trips",
            confidence=0.99,
        )


@pytest.mark.asyncio
async def test_summary_is_incremental_and_original_messages_are_preserved(db_session):
    owner = await _user(db_session)
    conversation = await _conversation(db_session, owner.id)
    now = datetime.now(UTC)
    for index in range(4):
        db_session.add(
            Message(
                conversation_id=conversation.id,
                role="user" if index % 2 == 0 else "assistant",
                content=f"Travel detail {index}. " + "x" * 2300,
                created_at=now + timedelta(seconds=index),
            )
        )
    await db_session.flush()
    settings = Settings(
        _env_file=None,
        environment="testing",
        memory_recent_message_limit=2,
        memory_summarization_threshold=1000,
        conversation_summarization_enabled=True,
    )
    model = _StructuredModel()
    maintenance = ConversationMemoryMaintenance(model, settings, enable_llm=True)

    await maintenance._maybe_summarize(db_session, owner.id, conversation.id)
    summary = await db_session.scalar(
        select(ConversationSummary).where(ConversationSummary.conversation_id == conversation.id)
    )
    assert summary is not None and summary.version == 1
    count_before = await db_session.scalar(
        select(func.count(Message.id)).where(Message.conversation_id == conversation.id)
    )
    for index in range(4, 6):
        db_session.add(
            Message(
                conversation_id=conversation.id,
                role="user" if index % 2 == 0 else "assistant",
                content=f"More travel detail {index}. " + "y" * 2300,
                created_at=now + timedelta(seconds=index),
            )
        )
    await db_session.flush()
    await maintenance._maybe_summarize(db_session, owner.id, conversation.id)
    await maintenance._maybe_summarize(db_session, owner.id, conversation.id)
    assert summary.version == 2
    assert (
        await db_session.scalar(
            select(func.count(Message.id)).where(Message.conversation_id == conversation.id)
        )
        == count_before + 2
    )


def test_memory_api_requires_auth_and_user_can_disable_long_term_memory(client):
    assert client.get("/api/v1/memory").status_code == 401
    assert client.get("/api/v1/memory/candidates").status_code == 401
    assert client.get("/api/v1/memory/settings").status_code == 401
    headers = _auth_headers(client)

    initial = client.get("/api/v1/memory/settings", headers=headers)
    assert initial.status_code == 200
    assert initial.json()["long_term_memory_enabled"] is True

    changed = client.patch(
        "/api/v1/memory/settings",
        headers=headers,
        json={"long_term_memory_enabled": False, "memory_extraction_enabled": False},
    )
    assert changed.status_code == 200
    assert changed.json()["long_term_memory_enabled"] is False
    assert changed.json()["memory_extraction_enabled"] is False

    assert client.get("/api/v1/memory", headers=headers).json() == {"items": []}


@pytest.mark.asyncio
async def test_summarization_failure_keeps_source_messages(db_session):
    owner = await _user(db_session)
    conversation = await _conversation(db_session, owner.id)
    now = datetime.now(UTC)
    for index in range(4):
        db_session.add(
            Message(
                conversation_id=conversation.id,
                role="user",
                content="Travel details " + "x" * 2300,
                created_at=now + timedelta(seconds=index),
            )
        )
    await db_session.flush()
    settings = Settings(
        _env_file=None,
        environment="testing",
        memory_recent_message_limit=2,
        memory_summarization_threshold=1000,
    )
    maintenance = ConversationMemoryMaintenance(_BrokenStructuredModel(), settings, enable_llm=True)

    await maintenance._maybe_summarize(db_session, owner.id, conversation.id)

    assert (
        await db_session.scalar(
            select(ConversationSummary.id).where(
                ConversationSummary.conversation_id == conversation.id
            )
        )
        is None
    )
    assert (
        await db_session.scalar(
            select(func.count(Message.id)).where(Message.conversation_id == conversation.id)
        )
        == 4
    )
