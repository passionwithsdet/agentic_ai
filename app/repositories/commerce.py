from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models import Cart, CartItem, CheckoutRequest, Order, OrderItem, Product


def load_cart(
    session: Session, customer_id: int, *, for_update: bool = False
) -> Cart | None:
    query = (
        select(Cart)
        .where(Cart.customer_id == customer_id)
        .options(selectinload(Cart.items).joinedload(CartItem.product))
    )
    if for_update:
        query = query.with_for_update()
    return session.scalar(query)


def load_cart_for_update(session: Session, customer_id: int) -> Cart | None:
    return session.scalar(
        select(Cart)
        .where(Cart.customer_id == customer_id)
        .options(selectinload(Cart.items))
        .with_for_update()
    )


def load_product(
    session: Session, product_id: int, *, for_update: bool = False
) -> Product | None:
    query = select(Product).where(Product.id == product_id)
    if for_update:
        query = query.with_for_update()
    return session.scalar(query)


def find_product_by_sku(session: Session, sku: str) -> Product | None:
    return session.scalar(select(Product).where(Product.sku == sku))


def search_products(
    session: Session,
    *,
    category: str | None = None,
    max_price: Decimal | float | None = None,
    speaker_count: int | None = None,
    keywords: str | None = None,
    limit: int = 20,
) -> list[Product]:
    query = select(Product).order_by(Product.id)
    if category:
        query = query.where(Product.category.ilike(category))
    if max_price is not None:
        query = query.where(Product.price <= max_price)
    if speaker_count is not None:
        query = query.where(Product.speaker_count == speaker_count)
    if keywords:
        pattern = f"%{keywords.strip()}%"
        query = query.where(
            Product.name.ilike(pattern)
            | Product.description.ilike(pattern)
            | Product.sku.ilike(pattern)
        )
    return list(session.scalars(query.limit(limit)).all())


def load_products_for_update(
    session: Session, product_ids: list[int]
) -> list[Product]:
    return list(
        session.scalars(
            select(Product)
            .where(Product.id.in_(product_ids))
            .order_by(Product.id)
            .with_for_update()
        ).all()
    )


def find_checkout_order(
    session: Session, customer_id: int, idempotency_key: str
) -> Order | None:
    return session.scalar(
        select(Order)
        .join(CheckoutRequest, CheckoutRequest.order_id == Order.id)
        .where(
            CheckoutRequest.customer_id == customer_id,
            CheckoutRequest.idempotency_key == idempotency_key,
        )
        .options(
            joinedload(Order.customer),
            selectinload(Order.items).joinedload(OrderItem.product),
        )
    )


def find_customer_order(
    session: Session, customer_id: int, order_number: str
) -> Order | None:
    return session.scalar(
        select(Order)
        .where(
            Order.order_number == order_number,
            Order.customer_id == customer_id,
        )
        .options(
            joinedload(Order.customer),
            selectinload(Order.items).joinedload(OrderItem.product),
        )
    )
