import json
from collections.abc import Callable
from typing import Annotated

from langchain_core.tools import BaseTool, tool
from pydantic import Field
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.repositories.commerce import find_customer_order
from app.schemas import OrderRead, ProductRead
from app.services import cart as cart_service
from app.services.errors import CommerceError
from app.services.products import search_products as search_products_service


SessionFactory = Callable[[], Session]


def build_native_tools(
    customer_id: int,
    session_factory: SessionFactory = SessionLocal,
) -> list[BaseTool]:
    @tool
    def search_products(
        category: Annotated[str | None, Field(max_length=100)] = None,
        max_price: Annotated[float | None, Field(ge=0)] = None,
        speaker_count: Annotated[int | None, Field(ge=0)] = None,
        keywords: Annotated[str | None, Field(max_length=120)] = None,
    ) -> str:
        """Search the product catalog using supported filters. Unknown specifications remain null."""
        with session_factory() as session:
            products = search_products_service(
                session,
                category=category,
                max_price=max_price,
                speaker_count=speaker_count,
                keywords=keywords,
            )
            return json.dumps(
                [ProductRead.model_validate(item).model_dump(mode="json") for item in products]
            )

    @tool
    def get_my_order(order_number: Annotated[str, Field(min_length=1, max_length=30)]) -> str:
        """Look up an order belonging to the authenticated customer."""
        with session_factory() as session:
            order = find_customer_order(session, customer_id, order_number)
            if order is None:
                return "Order not found."
            return OrderRead.model_validate(order).model_dump_json()

    @tool
    def get_my_cart() -> str:
        """Read the authenticated customer's current cart and total."""
        with session_factory() as session:
            cart = cart_service.get_customer_cart(session, customer_id)
            return cart.model_dump_json()

    @tool
    def add_to_my_cart(
        product_id: Annotated[int, Field(gt=0)],
        quantity: Annotated[int, Field(gt=0)],
    ) -> str:
        """Add a product quantity to the authenticated customer's cart."""
        try:
            with session_factory() as session:
                cart = cart_service.add_item(
                    session, customer_id, product_id, quantity
                )
                return cart.model_dump_json()
        except CommerceError as error:
            return json.dumps({"error": error.detail})

    @tool
    def set_my_cart_quantity(
        product_id: Annotated[int, Field(gt=0)],
        quantity: Annotated[int, Field(gt=0)],
    ) -> str:
        """Set a product's quantity in the authenticated customer's cart."""
        try:
            with session_factory() as session:
                cart = cart_service.set_item_quantity(
                    session, customer_id, product_id, quantity
                )
                return cart.model_dump_json()
        except CommerceError as error:
            return json.dumps({"error": error.detail})

    @tool
    def remove_from_my_cart(product_id: Annotated[int, Field(gt=0)]) -> str:
        """Remove a product from the authenticated customer's cart."""
        try:
            with session_factory() as session:
                cart_service.remove_item(session, customer_id, product_id)
                return "Product removed from cart."
        except CommerceError as error:
            return json.dumps({"error": error.detail})

    @tool
    def checkout_my_cart() -> str:
        """Request checkout. The workflow must pause and get explicit customer approval before placing the order."""
        return "Checkout requires explicit customer approval; no order has been placed."

    return [
        search_products,
        get_my_order,
        get_my_cart,
        add_to_my_cart,
        set_my_cart_quantity,
        remove_from_my_cart,
        checkout_my_cart,
    ]
