import logging
from decimal import Decimal
from typing import NoReturn
from uuid import uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import CheckoutRequest, Customer, Order, OrderItem, OrderStatus
from app.repositories.commerce import (
    find_checkout_order,
    load_cart_for_update,
    load_products_for_update,
)
from app.services.errors import CommerceError


logger = logging.getLogger(__name__)


def _reject(
    session: Session,
    status_code: int,
    detail: str,
    result: str,
    *,
    product_id: int | None = None,
) -> NoReturn:
    session.rollback()
    fields: dict[str, object] = {"event": "checkout_rejected", "result": result}
    if product_id is not None:
        fields["product_id"] = product_id
    logger.warning("checkout rejected", extra=fields)
    raise CommerceError(status_code, detail)


def checkout(
    session: Session,
    customer: Customer,
    idempotency_key: str,
    *,
    confirmed: bool,
    simulate_payment_failure: bool = False,
) -> Order:
    existing_order = find_checkout_order(session, customer.id, idempotency_key)
    if existing_order is not None:
        logger.info(
            "checkout retry returned existing order",
            extra={"event": "checkout_replayed", "result": "existing_order"},
        )
        return existing_order
    if not confirmed:
        _reject(
            session,
            409,
            "Set confirm=true to place this order",
            "confirmation_required",
        )

    cart = load_cart_for_update(session, customer.id)
    existing_order = find_checkout_order(session, customer.id, idempotency_key)
    if existing_order is not None:
        logger.info(
            "concurrent checkout retry returned existing order",
            extra={"event": "checkout_replayed", "result": "existing_order"},
        )
        return existing_order
    if cart is None or not cart.items:
        _reject(session, 409, "Cart is empty", "empty_cart")

    products = load_products_for_update(
        session, sorted(item.product_id for item in cart.items)
    )
    products_by_id = {product.id: product for product in products}
    for item in cart.items:
        product = products_by_id.get(item.product_id)
        if product is None:
            _reject(
                session,
                409,
                "A cart product is unavailable",
                "product_unavailable",
            )
        if item.quantity > product.stock_quantity:
            _reject(
                session,
                409,
                f"Insufficient inventory for product {product.sku}",
                "insufficient_inventory",
                product_id=product.id,
            )

    if simulate_payment_failure:
        session.rollback()
        logger.warning(
            "simulated payment declined",
            extra={"event": "checkout_payment", "result": "declined"},
        )
        raise CommerceError(
            402,
            "Simulated payment was declined; the cart was not changed",
        )

    total_amount = sum(
        (
            products_by_id[item.product_id].price * item.quantity
            for item in cart.items
        ),
        start=Decimal("0.00"),
    )
    item_count = len(cart.items)
    order = Order(
        order_number=f"ORD-{uuid4().hex[:12].upper()}",
        customer=customer,
        status=OrderStatus.PROCESSING,
        total_amount=total_amount,
        items=[
            OrderItem(
                product=products_by_id[item.product_id],
                quantity=item.quantity,
                unit_price=products_by_id[item.product_id].price,
            )
            for item in cart.items
        ],
    )
    for item in cart.items:
        products_by_id[item.product_id].stock_quantity -= item.quantity
    cart.items.clear()
    session.add(order)
    session.flush()
    session.add(
        CheckoutRequest(
            customer_id=customer.id,
            idempotency_key=idempotency_key,
            order_id=order.id,
        )
    )

    try:
        session.commit()
    except IntegrityError as error:
        session.rollback()
        existing_order = find_checkout_order(session, customer.id, idempotency_key)
        if existing_order is not None:
            logger.info(
                "checkout retry returned existing order",
                extra={"event": "checkout_replayed", "result": "existing_order"},
            )
            return existing_order
        logger.warning(
            "checkout transaction conflicted",
            extra={"event": "checkout_rejected", "result": "transaction_conflict"},
        )
        raise CommerceError(
            409,
            "Checkout conflicted with another update; retry with the same idempotency key",
        ) from error

    order = find_checkout_order(session, customer.id, idempotency_key)
    if order is None:
        raise RuntimeError("Checkout committed without an associated order")
    logger.info(
        "checkout completed",
        extra={
            "event": "checkout_completed",
            "result": "order_created",
            "item_count": item_count,
        },
    )
    return order
