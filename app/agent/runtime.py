import json
import logging
import os
from dataclasses import dataclass
from uuid import uuid4

from langchain_core.messages import AIMessage, ToolMessage
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from mcp.shared.exceptions import McpError
from openai import OpenAIError
from sqlalchemy import make_url
from sqlalchemy.exc import SQLAlchemyError

from app.agent.graph import build_agent_graph
from app.database import DATABASE_URL
from app.tools.mcp import build_mcp_client, discover_mcp_tools


logger = logging.getLogger(__name__)


class AgentConfigurationError(RuntimeError):
    pass


class AgentUnavailable(RuntimeError):
    pass


class AgentApprovalNotPending(RuntimeError):
    pass


@dataclass(frozen=True)
class AgentTurn:
    thread_id: str
    message: str
    approval_required: bool = False
    approval: dict | None = None
    trace: dict | None = None


def _build_model() -> ChatOpenAI:
    if not os.getenv("OPENAI_API_KEY"):
        raise AgentConfigurationError("OPENAI_API_KEY is required for agent chat")
    return ChatOpenAI(
        model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
        temperature=0,
        max_retries=1,
    )


def _message_text(message: AIMessage) -> str:
    if isinstance(message.content, str):
        return message.content
    return "\n".join(
        block["text"]
        for block in message.content
        if isinstance(block, dict) and isinstance(block.get("text"), str)
    )


def _trace_result(messages: list, approval_required: bool) -> dict:
    calls = [
        {
            "name": call["name"],
            "args": call.get("args", {}),
        }
        for message in messages
        if isinstance(message, AIMessage)
        for call in message.tool_calls
    ]
    responses = {
        message.tool_call_id: message.content
        for message in messages
        if isinstance(message, ToolMessage)
    }
    sources: set[str] = set()
    order_created = False
    tool_error = False
    no_products = False
    products_found = False
    for message in messages:
        if not isinstance(message, AIMessage):
            continue
        for call in message.tool_calls:
            content = responses.get(call["id"])
            if not isinstance(content, str):
                continue
            try:
                data = json.loads(content)
            except ValueError:
                continue
            if call["name"] == "search_business_knowledge" and isinstance(data, dict):
                sources.update(
                    item["source"]
                    for item in data.get("sources", [])
                    if isinstance(item, dict) and isinstance(item.get("source"), str)
                )
            if isinstance(data, dict) and data.get("result") == "order_created":
                order_created = True
            if isinstance(data, dict) and "error" in data:
                tool_error = True
            if call["name"] == "search_products" and data == []:
                no_products = True
            elif call["name"] == "search_products" and isinstance(data, list) and data:
                products_found = True

    outcome = (
        "awaiting_approval"
        if approval_required
        else "order_created"
        if order_created
        else "products_found"
        if products_found
        else "no_matching_products"
        if no_products
        else "tool_error"
        if tool_error
        else "answered"
    )
    return {
        "tool_calls": calls,
        "sources": sorted(sources),
        "outcome": outcome,
        "approval_required": approval_required,
        "order_created": order_created,
    }


async def run_agent_turn(
    customer_id: int,
    thread_id: str | None,
    *,
    message: str | None = None,
    approval: dict | None = None,
) -> AgentTurn:
    thread_id = thread_id or uuid4().hex
    client = build_mcp_client()
    model = _build_model()
    try:
        mcp_tools = await discover_mcp_tools(client)
        database_uri = make_url(DATABASE_URL).set(drivername="postgresql").render_as_string(
            hide_password=False
        )
        async with AsyncPostgresSaver.from_conn_string(database_uri) as checkpointer:
            await checkpointer.setup()
            graph = build_agent_graph(
                customer_id,
                thread_id,
                model=model,
                mcp_tools=mcp_tools,
                checkpointer=checkpointer,
            )
            config = {
                "configurable": {
                    "thread_id": f"customer:{customer_id}:{thread_id}",
                },
                "recursion_limit": 40,
            }
            if approval is not None:
                snapshot = await graph.aget_state(config)
                if not any(task.interrupts for task in snapshot.tasks):
                    raise AgentApprovalNotPending(
                        "This conversation has no pending checkout approval"
                    )
                result = await graph.ainvoke(
                    Command(resume=approval),
                    config=config,
                )
            else:
                if message is None:
                    raise ValueError("A chat message is required for a new agent turn")
                result = await graph.ainvoke(
                    {"messages": [("user", message)], "tool_rounds": 0},
                    config=config,
                )
    except (McpError, OpenAIError, SQLAlchemyError, OSError) as error:
        logger.error(
            "agent dependency failed",
            extra={
                "event": "agent_dependency_failure",
                "error_category": type(error).__name__,
            },
        )
        raise AgentUnavailable("Agent dependencies are temporarily unavailable") from error

    pending = result.get("__interrupt__", ())
    if pending:
        value = pending[0].value
        return AgentTurn(
            thread_id=thread_id,
            message=value["message"],
            approval_required=True,
            approval={
                "fingerprint": value["fingerprint"],
                "cart": value["cart"],
            },
            trace=_trace_result(result["messages"], True),
        )
    last_message = result["messages"][-1]
    if not isinstance(last_message, AIMessage):
        raise RuntimeError("Agent completed without an assistant response")
    return AgentTurn(
        thread_id=thread_id,
        message=_message_text(last_message),
        trace=_trace_result(result["messages"], False),
    )
