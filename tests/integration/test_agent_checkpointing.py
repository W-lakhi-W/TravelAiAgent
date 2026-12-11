"""PostgreSQL checkpoint lifecycle and recovery tests."""

from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg_pool import AsyncConnectionPool
from sqlalchemy.engine import make_url

from app.agent.graph import TravelAgentGraph
from app.agent.registry import ToolRegistry
from app.core.config import Settings


class OneAnswerModel:
    def __init__(self, answer: str):
        self.answer = answer

    def bind(self, **_kwargs):
        return self

    def bind_tools(self, _tools):
        return self

    async def ainvoke(self, _messages):
        return AIMessage(content=self.answer)


@pytest.mark.asyncio
async def test_postgres_checkpoint_survives_graph_rebuild(migrated_test_database_url):
    connection_url = make_url(migrated_test_database_url).set(drivername="postgresql")
    connection_info = connection_url.render_as_string(hide_password=False)
    first_pool = AsyncConnectionPool(
        conninfo=connection_info,
        min_size=1,
        max_size=2,
        kwargs={"autocommit": True, "prepare_threshold": 0},
        open=False,
    )
    await first_pool.open(wait=True)
    conversation_id = uuid4()
    user_id = uuid4()
    thread_config = {"configurable": {"thread_id": str(conversation_id)}}

    try:
        first_saver = AsyncPostgresSaver(
            first_pool,
            serde=JsonPlusSerializer(allowed_msgpack_modules=None),
        )
        await first_saver.setup()
        first_graph = TravelAgentGraph(
            OneAnswerModel("Saved in PostgreSQL"),
            ToolRegistry(),
            Settings(_env_file=None),
            first_saver,
        )
        await first_graph.ainvoke(
            conversation_id=conversation_id,
            user_id=user_id,
            messages=[HumanMessage(content="Save this", id="first-message")],
            execution_id="first-execution",
        )
        saved = await first_saver.aget_tuple(thread_config)
        assert saved is not None
        assert saved.checkpoint["channel_values"]["messages"][-1].content == "Saved in PostgreSQL"
    finally:
        await first_pool.close()

    second_pool = AsyncConnectionPool(
        conninfo=connection_info,
        min_size=1,
        max_size=2,
        kwargs={"autocommit": True, "prepare_threshold": 0},
        open=False,
    )
    await second_pool.open(wait=True)
    try:
        recovered = await AsyncPostgresSaver(
            second_pool,
            serde=JsonPlusSerializer(allowed_msgpack_modules=None),
        ).aget_tuple(thread_config)
        assert recovered is not None
        assert recovered.checkpoint["channel_values"]["user_id"] == str(user_id)
    finally:
        await second_pool.close()
