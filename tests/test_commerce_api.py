from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models import Order, Product
from app.seed import DEMO_PASSWORD, seed_database


@pytest.fixture(autouse=True)
def configure_test_jwt_secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-value-with-at-least-32-characters")


def build_test_client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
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


def test_seeded_api_exposes_related_commerce_data():
    client, engine = build_test_client()
    try:
        products = client.get("/api/products", params={"category": "Audio", "max_price": 150})
        assert products.status_code == 200
        assert {product["sku"] for product in products.json()} == {"AUD-1001", "AUD-1002"}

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
        assert len(client.get("/api/products").json()) == 10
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
