import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.agent.graph import build_agent_graph
from app.models import Customer, Order, Product
from app.services import cart as cart_service
from app.seed import DEMO_PASSWORD, seed_database
from app.tools.mcp import build_mcp_client, discover_mcp_tools


@pytest.fixture(autouse=True)
def configure_test_jwt_secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-value-with-at-least-32-characters")


def build_test_client():
    test_database_url = os.getenv("TEST_DATABASE_URL")
    if test_database_url:
        parsed_url = make_url(test_database_url)
        if (
            parsed_url.get_backend_name() != "postgresql"
            or not parsed_url.database
            or not parsed_url.database.endswith("_test")
        ):
            raise RuntimeError(
                "TEST_DATABASE_URL must point to a dedicated PostgreSQL database "
                "whose name ends with '_test'"
            )
        engine = create_engine(test_database_url, pool_pre_ping=True)
    else:
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, expire_on_commit=False)
    with TestingSession() as session:
        seed_database(session)

    def override_get_db():
        with TestingSession() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    return TestClient(app), engine


def login(client, email="maya.chen@example.com", password=DEMO_PASSWORD):
    response = client.post(
        "/api/auth/token",
        data={"username": email, "password": password},
    )
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _parallel_checkout(headers, idempotency_key, barrier):
    with TestClient(app) as client:
        barrier.wait(timeout=10)
        return client.post(
            "/api/checkout",
            headers={**headers, "Idempotency-Key": idempotency_key},
            json={"confirm": True},
        )


class ScriptedModel:
    def __init__(self, responses):
        self.responses = list(responses)
        self.seen_messages = []

    def bind_tools(self, _tools):
        return self

    async def ainvoke(self, _messages):
        self.seen_messages.append(_messages)
        return self.responses.pop(0)


def _checkout_call():
    return AIMessage(
        content="",
        tool_calls=[
            {
                "name": "checkout_my_cart",
                "args": {},
                "id": "checkout-call-1",
                "type": "tool_call",
            }
        ],
    )


def test_seeded_api_exposes_related_commerce_data():
    client, engine = build_test_client()
    try:
        products = client.get("/api/products", params={"category": "Audio", "max_price": 150})
        assert products.status_code == 200
        assert {product["sku"] for product in products.json()} == {
            "AUD-1001",
            "AUD-1002",
            "AUD-1003",
        }

        headers = login(client)
        customer = client.get(
            "/api/customers/maya.chen@example.com", headers=headers
        )
        assert customer.status_code == 200
        assert customer.json()["first_name"] == "Maya"

        order = client.get("/api/orders/ORD-2026-1001", headers=headers)
        assert order.status_code == 200
        assert order.json()["customer"]["email"] == "maya.chen@example.com"
        assert len(order.json()["items"]) == 2
        assert order.json()["items"][0]["product"]["sku"] == "AUD-1001"
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_speaker_count_filter_only_matches_verified_catalog_values():
    client, engine = build_test_client()
    try:
        response = client.get(
            "/api/products",
            params={
                "category": "Audio",
                "max_price": 100,
                "speaker_count": 4,
            },
        )
        assert response.status_code == 200
        assert [item["sku"] for item in response.json()] == ["AUD-1003"]
        assert response.json()[0]["speaker_count"] == 4
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_agent_chat_requires_authentication_and_openai_key(monkeypatch):
    client, engine = build_test_client()
    try:
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        assert client.post(
            "/api/agent/chat",
            json={"message": "Find audio products"},
        ).status_code == 401

        response = client.post(
            "/api/agent/chat",
            headers=login(client),
            json={"message": "Find audio products"},
        )
        assert response.status_code == 503
        assert "OPENAI_API_KEY" in response.json()["detail"]
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_missing_order_returns_not_found():
    client, engine = build_test_client()
    try:
        response = client.get(
            "/api/orders/ORD-NOT-FOUND", headers=login(client)
        )
        assert response.status_code == 404
        assert response.json()["detail"] == "Order not found"
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_seed_is_idempotent():
    client, engine = build_test_client()
    try:
        with sessionmaker(bind=engine, expire_on_commit=False)() as session:
            seed_database(session)
        assert len(client.get("/api/products").json()) == 11
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_health_response_includes_request_correlation_id():
    response = TestClient(app).get("/health")
    request_id = response.headers["X-Request-ID"]
    assert response.status_code == 200
    assert len(request_id) == 32
    assert all(character in "0123456789abcdef" for character in request_id)


def test_customer_registration_and_login():
    client, engine = build_test_client()
    try:
        response = client.post(
            "/api/customers",
            json={
                "email": "new.customer@example.com",
                "first_name": "New",
                "last_name": "Customer",
                "password": "ChooseAStrongPass2026!",
            },
        )
        assert response.status_code == 201
        assert response.json()["email"] == "new.customer@example.com"
        assert "password_hash" not in response.json()

        headers = login(
            client,
            email="new.customer@example.com",
            password="ChooseAStrongPass2026!",
        )
        profile = client.get(
            "/api/customers/new.customer@example.com", headers=headers
        )
        assert profile.status_code == 200

        duplicate = client.post(
            "/api/customers",
            json={
                "email": "new.customer@example.com",
                "first_name": "New",
                "last_name": "Customer",
                "password": "ChooseAStrongPass2026!",
            },
        )
        assert duplicate.status_code == 409
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_customer_and_order_access_is_scoped_to_authenticated_customer():
    client, engine = build_test_client()
    try:
        headers = login(client)
        assert client.get(
            "/api/orders/ORD-2026-1001", headers=headers
        ).status_code == 200
        assert client.get(
            "/api/orders/ORD-2026-1002", headers=headers
        ).status_code == 404
        assert client.get(
            "/api/customers/james.patel@example.com", headers=headers
        ).status_code == 404
        assert client.get("/api/orders/ORD-2026-1001").status_code == 401
        assert client.get(
            "/api/orders/ORD-2026-1001",
            headers={"Authorization": "Bearer tampered-token"},
        ).status_code == 401
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_login_rejects_incorrect_password():
    client, engine = build_test_client()
    try:
        response = client.post(
            "/api/auth/token",
            data={
                "username": "maya.chen@example.com",
                "password": "incorrect-password",
            },
        )
        assert response.status_code == 401
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_registration_rejects_short_password_without_echoing_it():
    client, engine = build_test_client()
    try:
        response = client.post(
            "/api/customers",
            json={
                "email": "short.password@example.com",
                "first_name": "Short",
                "last_name": "Password",
                "password": "short-pass",
            },
        )
        assert response.status_code == 422
        assert "short-pass" not in response.text
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_cart_crud_validates_inventory_and_is_customer_scoped():
    client, engine = build_test_client()
    try:
        assert client.get("/api/cart").status_code == 401
        maya_headers = login(client)
        james_headers = login(client, email="james.patel@example.com")
        product = next(
            item
            for item in client.get("/api/products").json()
            if item["sku"] == "AUD-1001"
        )
        product_id = product["id"]

        assert client.get("/api/cart", headers=maya_headers).json() == {
            "items": [],
            "total_amount": "0.00",
        }
        added = client.post(
            "/api/cart/items",
            headers=maya_headers,
            json={"product_id": product_id, "quantity": 2},
        )
        assert added.status_code == 200
        assert added.json()["items"][0]["quantity"] == 2
        assert added.json()["total_amount"] == "299.98"

        added_again = client.post(
            "/api/cart/items",
            headers=maya_headers,
            json={"product_id": product_id, "quantity": 1},
        )
        assert added_again.json()["items"][0]["quantity"] == 3

        changed = client.put(
            f"/api/cart/items/{product_id}",
            headers=maya_headers,
            json={"quantity": 4},
        )
        assert changed.json()["items"][0]["quantity"] == 4
        too_many = client.post(
            "/api/cart/items",
            headers=maya_headers,
            json={"product_id": product_id, "quantity": 21},
        )
        assert too_many.status_code == 409

        assert client.get("/api/cart", headers=james_headers).json()["items"] == []
        assert client.delete(
            f"/api/cart/items/{product_id}", headers=james_headers
        ).status_code == 404
        removed = client.delete(
            f"/api/cart/items/{product_id}", headers=maya_headers
        )
        assert removed.status_code == 204
        assert client.get("/api/cart", headers=maya_headers).json()["items"] == []
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_checkout_requires_confirmation_simulates_payment_and_is_idempotent():
    client, engine = build_test_client()
    try:
        headers = login(client)
        product = next(
            item
            for item in client.get("/api/products").json()
            if item["sku"] == "AUD-1001"
        )
        product_id = product["id"]
        client.post(
            "/api/cart/items",
            headers=headers,
            json={"product_id": product_id, "quantity": 2},
        )

        unconfirmed = client.post(
            "/api/checkout",
            headers={**headers, "Idempotency-Key": "checkout-confirm-001"},
            json={"confirm": False},
        )
        assert unconfirmed.status_code == 409
        assert len(client.get("/api/cart", headers=headers).json()["items"]) == 1

        declined = client.post(
            "/api/checkout",
            headers={**headers, "Idempotency-Key": "checkout-decline-001"},
            json={"confirm": True, "simulate_payment_failure": True},
        )
        assert declined.status_code == 402
        assert len(client.get("/api/cart", headers=headers).json()["items"]) == 1

        order_request = {
            "confirm": True,
            "simulate_payment_failure": False,
        }
        idempotency_headers = {
            **headers,
            "Idempotency-Key": "checkout-success-001",
        }
        completed = client.post(
            "/api/checkout",
            headers=idempotency_headers,
            json=order_request,
        )
        assert completed.status_code == 201
        order = completed.json()
        assert order["status"] == "processing"
        assert order["total_amount"] == "299.98"
        assert order["items"][0]["unit_price"] == "149.99"
        assert client.get("/api/cart", headers=headers).json()["items"] == []

        product_after_checkout = next(
            item
            for item in client.get("/api/products").json()
            if item["id"] == product_id
        )
        assert product_after_checkout["stock_quantity"] == product["stock_quantity"] - 2

        retry = client.post(
            "/api/checkout",
            headers=idempotency_headers,
            json=order_request,
        )
        assert retry.status_code == 201
        assert retry.json()["order_number"] == order["order_number"]
        with sessionmaker(bind=engine)() as session:
            assert session.scalar(select(func.count()).select_from(Order)) == 7
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_checkout_rechecks_stock_and_preserves_cart_when_inventory_changed():
    client, engine = build_test_client()
    try:
        headers = login(client)
        product = next(
            item
            for item in client.get("/api/products").json()
            if item["sku"] == "AUD-1001"
        )
        client.post(
            "/api/cart/items",
            headers=headers,
            json={"product_id": product["id"], "quantity": 2},
        )
        with sessionmaker(bind=engine)() as session:
            inventory_product = session.scalar(
                select(Product).where(Product.id == product["id"])
            )
            inventory_product.stock_quantity = 1
            session.commit()

        response = client.post(
            "/api/checkout",
            headers={**headers, "Idempotency-Key": "checkout-stale-stock-001"},
            json={"confirm": True},
        )
        assert response.status_code == 409
        assert "Insufficient inventory" in response.json()["detail"]
        assert client.get("/api/cart", headers=headers).json()["items"][0][
            "quantity"
        ] == 2
        with sessionmaker(bind=engine)() as session:
            assert session.scalar(select(func.count()).select_from(Order)) == 6
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="concurrency test requires the dedicated PostgreSQL test database",
)
def test_postgres_simultaneous_checkout_retries_create_one_order():
    client, engine = build_test_client()
    try:
        headers = login(client)
        product = next(
            item
            for item in client.get("/api/products").json()
            if item["sku"] == "AUD-1001"
        )
        client.post(
            "/api/cart/items",
            headers=headers,
            json={"product_id": product["id"], "quantity": 1},
        )

        barrier = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as executor:
            requests = [
                executor.submit(
                    _parallel_checkout, headers, "parallel-same-key-001", barrier
                )
                for _ in range(2)
            ]
            responses = [request.result(timeout=30) for request in requests]

        assert [response.status_code for response in responses] == [201, 201]
        assert (
            responses[0].json()["order_number"]
            == responses[1].json()["order_number"]
        )
        product_after = next(
            item
            for item in client.get("/api/products").json()
            if item["id"] == product["id"]
        )
        assert product_after["stock_quantity"] == product["stock_quantity"] - 1
        with sessionmaker(bind=engine)() as session:
            assert session.scalar(select(func.count()).select_from(Order)) == 7
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="concurrency test requires the dedicated PostgreSQL test database",
)
def test_postgres_concurrent_customers_cannot_oversell_inventory():
    client, engine = build_test_client()
    try:
        maya_headers = login(client)
        james_headers = login(client, email="james.patel@example.com")
        product = next(
            item
            for item in client.get("/api/products").json()
            if item["sku"] == "AUD-1001"
        )
        with sessionmaker(bind=engine)() as session:
            inventory_product = session.scalar(
                select(Product).where(Product.id == product["id"])
            )
            inventory_product.stock_quantity = 1
            session.commit()

        for headers in (maya_headers, james_headers):
            added = client.post(
                "/api/cart/items",
                headers=headers,
                json={"product_id": product["id"], "quantity": 1},
            )
            assert added.status_code == 200

        barrier = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as executor:
            requests = [
                executor.submit(
                    _parallel_checkout,
                    headers,
                    f"inventory-race-{index}",
                    barrier,
                )
                for index, headers in enumerate((maya_headers, james_headers))
            ]
            responses = [request.result(timeout=30) for request in requests]

        assert sorted(response.status_code for response in responses) == [201, 409]
        product_after = next(
            item
            for item in client.get("/api/products").json()
            if item["id"] == product["id"]
        )
        assert product_after["stock_quantity"] == 0
        with sessionmaker(bind=engine)() as session:
            assert session.scalar(select(func.count()).select_from(Order)) == 7
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_agent_checkout_requires_approval_and_places_one_order():
    client, engine = build_test_client()
    try:
        testing_session = sessionmaker(bind=engine, expire_on_commit=False)
        with testing_session() as session:
            customer = session.scalar(
                select(Customer).where(Customer.email == "maya.chen@example.com")
            )
            product = session.scalar(
                select(Product).where(Product.sku == "AUD-1001")
            )
            customer_id = customer.id
            product_id = product.id
            starting_stock = product.stock_quantity
            cart_service.add_item(session, customer_id, product_id, 1)

        model = ScriptedModel([_checkout_call(), AIMessage(content="Order placed.")])
        checkpointer = MemorySaver()
        graph = build_agent_graph(
            customer_id,
            "checkout-approval-test",
            model=model,
            session_factory=testing_session,
            checkpointer=checkpointer,
        )
        config = {"configurable": {"thread_id": "checkout-approval-test"}}
        pending = asyncio.run(
            graph.ainvoke(
                {"messages": [("user", "Check out my cart")], "tool_rounds": 0},
                config=config,
            )
        )
        approval_preview = pending["__interrupt__"][0].value
        checkpoint = asyncio.run(graph.aget_state(config))
        assert any(task.interrupts for task in checkpoint.tasks)
        assert approval_preview["cart"]["items"][0]["product"]["sku"] == "AUD-1001"

        completed = asyncio.run(
            graph.ainvoke(
                Command(
                    resume={
                        "approved": True,
                        "fingerprint": approval_preview["fingerprint"],
                    }
                ),
                config=config,
            )
        )
        assert completed["messages"][-1].content == "Order placed."
        with testing_session() as session:
            assert session.scalar(select(func.count()).select_from(Order)) == 7
            assert session.get(Product, product_id).stock_quantity == starting_stock - 1
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_agent_checkout_rejects_approval_for_changed_cart():
    client, engine = build_test_client()
    try:
        testing_session = sessionmaker(bind=engine, expire_on_commit=False)
        with testing_session() as session:
            customer = session.scalar(
                select(Customer).where(Customer.email == "maya.chen@example.com")
            )
            product = session.scalar(
                select(Product).where(Product.sku == "AUD-1001")
            )
            customer_id = customer.id
            product_id = product.id
            cart_service.add_item(session, customer_id, product_id, 1)

        model = ScriptedModel([_checkout_call(), AIMessage(content="Cart needs review.")])
        checkpointer = MemorySaver()
        graph = build_agent_graph(
            customer_id,
            "checkout-cart-changed-test",
            model=model,
            session_factory=testing_session,
            checkpointer=checkpointer,
        )
        config = {"configurable": {"thread_id": "checkout-cart-changed-test"}}
        pending = asyncio.run(
            graph.ainvoke(
                {"messages": [("user", "Check out my cart")], "tool_rounds": 0},
                config=config,
            )
        )
        fingerprint = pending["__interrupt__"][0].value["fingerprint"]
        with testing_session() as session:
            cart_service.set_item_quantity(session, customer_id, product_id, 2)

        completed = asyncio.run(
            graph.ainvoke(
                Command(
                    resume={"approved": True, "fingerprint": fingerprint}
                ),
                config=config,
            )
        )
        tool_response = next(
            message
            for message in completed["messages"]
            if getattr(message, "tool_call_id", None) == "checkout-call-1"
        )
        assert "cart changed" in tool_response.content
        with testing_session() as session:
            assert session.scalar(select(func.count()).select_from(Order)) == 6
            assert session.get(Product, product_id).stock_quantity == 24
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="MCP subprocess test requires the dedicated PostgreSQL test database",
)
def test_mcp_tools_resource_and_prompt_are_available():
    client, engine = build_test_client()
    try:
        async def exercise_mcp():
            mcp_client = build_mcp_client(database_url=os.environ["TEST_DATABASE_URL"])
            tools = await discover_mcp_tools(mcp_client)
            product_tool = next(
                tool for tool in tools if tool.name == "commerce_get_product_details"
            )
            product_result = await product_tool.ainvoke({"sku": "AUD-1001"})
            resources = await mcp_client.get_resources(
                "commerce", uris="commerce://policies/shipping"
            )
            prompts = await mcp_client.get_prompt(
                "commerce",
                "product_finder",
                arguments={"request": "Audio below $100"},
            )
            return product_result, resources, prompts

        product_result, resources, prompts = asyncio.run(exercise_mcp())
        assert "AUD-1001" in str(product_result)
        assert len(resources) == 1
        assert "synthetic policy" in resources[0].as_string()
        assert "Audio below $100" in prompts[0].content
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="PostgreSQL checkpointer test requires the dedicated test database",
)
def test_agent_conversation_state_persists_in_postgres():
    client, engine = build_test_client()
    persisted_thread_id = f"agent-test-{uuid4().hex}"
    try:
        database_uri = make_url(os.environ["TEST_DATABASE_URL"]).set(
            drivername="postgresql"
        ).render_as_string(hide_password=False)
        testing_session = sessionmaker(bind=engine, expire_on_commit=False)
        model = ScriptedModel(
            [AIMessage(content="First answer."), AIMessage(content="Second answer.")]
        )

        async def exercise_checkpointer():
            async with AsyncPostgresSaver.from_conn_string(database_uri) as saver:
                await saver.setup()
                graph = build_agent_graph(
                    1,
                    persisted_thread_id,
                    model=model,
                    session_factory=testing_session,
                    checkpointer=saver,
                )
                config = {
                    "configurable": {
                        "thread_id": f"customer:1:{persisted_thread_id}",
                    }
                }
                await graph.ainvoke(
                    {"messages": [("user", "First question")], "tool_rounds": 0},
                    config=config,
                )
                await graph.ainvoke(
                    {"messages": [("user", "Follow-up question")], "tool_rounds": 0},
                    config=config,
                )
                await saver.adelete_thread(config["configurable"]["thread_id"])

        asyncio.run(exercise_checkpointer())
        second_turn_contents = [message.content for message in model.seen_messages[1]]
        assert "First question" in second_turn_contents
        assert "First answer." in second_turn_contents
        assert "Follow-up question" in second_turn_contents
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()
