import logging
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Cart, CartItem, Customer, Product
from app.repositories.commerce import load_cart, load_cart_for_update, load_product
from app.schemas import CartItemRead, CartRead, ProductRead
from app.services.errors import CommerceError


logger = logging.getLogger(__name__)


def _read_model(cart: Cart | None) -> CartRead:
    items = [
        CartItemRead(
            product=ProductRead.model_validate(item.product),
            quantity=item.quantity,
            unit_price=item.product.price,
            line_total=item.product.price * item.quantity,
        )
        for item in (cart.items if cart is not None else [])
    ]
    return CartRead(
        items=items,
        total_amount=sum((item.line_total for item in items), start=Decimal("0.00")),
    )


def get_customer_cart(session: Session, customer_id: int) -> CartRead:
    return _read_model(load_cart(session, customer_id))


def _get_or_create_cart(session: Session, customer_id: int) -> Cart:
    cart = load_cart_for_update(session, customer_id)
    if cart is not None:
        return cart

    cart = Cart(customer_id=customer_id)
    session.add(cart)
    try:
        session.flush()
    except IntegrityError as error:
        session.rollback()
        cart = load_cart_for_update(session, customer_id)
        if cart is None:
            raise CommerceError(409, "Cart changed concurrently; retry the request") from error
    return cart


def add_item(
    session: Session, customer_id: int, product_id: int, quantity: int
) -> CartRead:
    cart = _get_or_create_cart(session, customer_id)
    product = load_product(session, product_id, for_update=True)
    if product is None:
        session.rollback()
        raise CommerceError(404, "Product not found")

    item = next((line for line in cart.items if line.product_id == product.id), None)
    new_quantity = quantity + (item.quantity if item is not None else 0)
    if new_quantity > product.stock_quantity:
        session.rollback()
        raise CommerceError(409, "Requested quantity exceeds available inventory")

    if item is None:
        session.add(CartItem(cart=cart, product=product, quantity=quantity))
    else:
        item.quantity = new_quantity
    try:
        session.commit()
    except IntegrityError as error:
        session.rollback()
        raise CommerceError(409, "Cart changed concurrently; retry the request") from error

    logger.info(
        "cart item added",
        extra={
            "event": "cart_item_added",
            "product_id": product.id,
            "quantity": new_quantity,
        },
    )
    return _read_model(load_cart(session, customer_id))


def set_item_quantity(
    session: Session, customer_id: int, product_id: int, quantity: int
) -> CartRead:
    cart = load_cart(session, customer_id, for_update=True)
    if cart is None:
        raise CommerceError(404, "Cart item not found")
    item = next((line for line in cart.items if line.product_id == product_id), None)
    if item is None:
        raise CommerceError(404, "Cart item not found")

    product = load_product(session, product_id, for_update=True)
    if product is None:
        raise CommerceError(404, "Product not found")
    if quantity > product.stock_quantity:
        raise CommerceError(409, "Requested quantity exceeds available inventory")

    item.quantity = quantity
    session.commit()
    logger.info(
        "cart item quantity changed",
        extra={
            "event": "cart_item_quantity_changed",
            "product_id": product.id,
            "quantity": quantity,
        },
    )
    return _read_model(load_cart(session, customer_id))


def remove_item(session: Session, customer_id: int, product_id: int) -> None:
    cart = load_cart(session, customer_id, for_update=True)
    if cart is None:
        raise CommerceError(404, "Cart item not found")
    item = next((line for line in cart.items if line.product_id == product_id), None)
    if item is None:
        raise CommerceError(404, "Cart item not found")

    session.delete(item)
    session.commit()
    logger.info(
        "cart item removed",
        extra={"event": "cart_item_removed", "product_id": product_id},
    )
