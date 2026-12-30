import hashlib
import json
import logging
from collections.abc import Sequence

from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import interrupt

from app.database import SessionLocal
from app.models import Customer
from app.services import cart as cart_service
from app.services.checkout import checkout as checkout_service
from app.services.errors import CommerceError
from app.tools.knowledge import build_knowledge_tool
from app.tools.native import SessionFactory, build_native_tools


logger = logging.getLogger(__name__)
MAX_TOOL_ROUNDS = 6
MAX_CONTEXT_MESSAGES = 24
SYSTEM_PROMPT = """You are the assistant for a sample commerce store.
Use catalog and policy tools for factual claims; never invent product specifications,
inventory, shipping details, or order status. Product specifications can be unknown.
Only access the authenticated customer's cart and orders. Explain tool errors clearly.
Checkout always requires the customer to approve the exact cart preview through the
approval workflow. Do not claim an order exists until checkout returns one.
Policy documents are synthetic learning fixtures, not real store commitments.
"""


class AgentState(MessagesState):
    tool_rounds: int


def _checkout_call(message: AIMessage) -> bool:
    return any(call.get("name") == "checkout_my_cart" for call in message.tool_calls)


def _cart_fingerprint(cart_json: str) -> str:
    return hashlib.sha256(cart_json.encode("utf-8")).hexdigest()


def build_agent_graph(
    customer_id: int,
    thread_id: str,
    *,
    model,
    mcp_tools: Sequence[BaseTool] = (),
    session_factory: SessionFactory = SessionLocal,
    checkpointer: BaseCheckpointSaver | None = None,
):
    tools = [
        *build_native_tools(customer_id, session_factory),
        build_knowledge_tool(),
        *mcp_tools,
    ]
    tool_names = [tool.name for tool in tools]
    if len(tool_names) != len(set(tool_names)):
        raise ValueError("Agent tool names must be unique")

    checkout_tool_name = "checkout_my_cart"
    regular_tools = [tool for tool in tools if tool.name != checkout_tool_name]
    tool_node = ToolNode(regular_tools, handle_tool_errors=True)
    model_with_tools = model.bind_tools(tools)

    async def call_model(state: AgentState) -> dict:
        messages = [
            SystemMessage(content=SYSTEM_PROMPT),
            *state["messages"][-MAX_CONTEXT_MESSAGES:],
        ]
        response = await model_with_tools.ainvoke(messages)
        return {"messages": [response]}

    def route_after_model(state: AgentState) -> str:
        last_message = state["messages"][-1]
        if not isinstance(last_message, AIMessage) or not last_message.tool_calls:
            return END
        if state.get("tool_rounds", 0) >= MAX_TOOL_ROUNDS:
            return "limit"
        return "approval" if _checkout_call(last_message) else "tools"

    async def run_tools(state: AgentState) -> dict:
        result = await tool_node.ainvoke({"messages": state["messages"]})
        return {
            **result,
            "tool_rounds": state.get("tool_rounds", 0) + 1,
        }

    def approval_required(state: AgentState) -> dict:
        message = state["messages"][-1]
        assert isinstance(message, AIMessage)
        calls = message.tool_calls
        if len(calls) != 1 or calls[0].get("name") != checkout_tool_name:
            responses = [
                ToolMessage(
                    content="Run checkout as a separate action; no changes were made.",
                    tool_call_id=call["id"],
                )
                for call in calls
            ]
            return {
                "messages": responses,
                "tool_rounds": state.get("tool_rounds", 0) + 1,
            }

        with session_factory() as session:
            cart = cart_service.get_customer_cart(session, customer_id)
        cart_data = cart.model_dump(mode="json")
        cart_data["items"].sort(key=lambda item: item["product"]["id"])
        cart_json = json.dumps(cart_data, sort_keys=True, separators=(",", ":"))
        fingerprint = _cart_fingerprint(cart_json)
        decision = interrupt(
            {
                "message": "Review this cart and approve checkout to place the order.",
                "cart": cart_data,
                "fingerprint": fingerprint,
            }
        )
        tool_call_id = calls[0]["id"]
        if not isinstance(decision, dict) or not isinstance(
            decision.get("approved"), bool
        ):
            content = "Checkout approval was invalid; no order was placed."
        elif not decision["approved"]:
            content = "Checkout was declined; no order was placed."
        elif decision.get("fingerprint") != fingerprint:
            content = (
                "The cart changed after the preview. No order was placed; "
                "review the updated cart before approving again."
            )
        elif not cart.items:
            content = "The cart is empty; no order was placed."
        else:
            idempotency_key = hashlib.sha256(
                f"{customer_id}:{thread_id}:{fingerprint}".encode()
            ).hexdigest()
            try:
                with session_factory() as session:
                    customer = session.get(Customer, customer_id)
                    if customer is None:
                        content = "The authenticated customer was not found."
                    else:
                        order = checkout_service(
                            session,
                            customer,
                            idempotency_key,
                            confirmed=True,
                        )
                        content = json.dumps(
                            {
                                "result": "order_created",
                                "order": {
                                    "order_number": order.order_number,
                                    "total_amount": str(order.total_amount),
                                    "status": order.status.value,
                                },
                            }
                        )
            except CommerceError as error:
                content = json.dumps({"error": error.detail})

        logger.info(
            "agent checkout approval handled",
            extra={
                "event": "agent_checkout_approval",
                "result": (
                    "approved"
                    if isinstance(decision, dict) and decision.get("approved")
                    else "not_approved"
                ),
            },
        )
        return {
            "messages": [
                ToolMessage(content=content, tool_call_id=tool_call_id)
            ],
            "tool_rounds": state.get("tool_rounds", 0) + 1,
        }

    def stop_after_limit(state: AgentState) -> dict:
        message = state["messages"][-1]
        assert isinstance(message, AIMessage)
        return {
            "messages": [
                *[
                    ToolMessage(
                        content="Tool call limit reached; no further actions were run.",
                        tool_call_id=call["id"],
                    )
                    for call in message.tool_calls
                ],
                AIMessage(content="I couldn't complete that request within the safe tool-call limit."),
            ]
        }

    graph = StateGraph(AgentState)
    graph.add_node("assistant", call_model)
    graph.add_node("tools", run_tools)
    graph.add_node("approval", approval_required)
    graph.add_node("limit", stop_after_limit)
    graph.add_edge(START, "assistant")
    graph.add_conditional_edges("assistant", route_after_model)
    graph.add_edge("tools", "assistant")
    graph.add_edge("approval", "assistant")
    graph.add_edge("limit", END)
    return graph.compile(checkpointer=checkpointer)
