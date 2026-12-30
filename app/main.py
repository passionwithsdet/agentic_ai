import logging
from decimal import Decimal
from time import perf_counter
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.auth import get_current_customer
from app.database import get_db
from app.logging_config import reset_request_id, set_request_id
from app.models import (
    Cart,
    CartItem,
    CheckoutRequest,
    Customer,
    CustomerCredential,
    Order,
    OrderItem,
    OrderStatus,
    Product,
)
from app.schemas import (
    CartItemAdd,
    CartItemQuantity,
    CartItemRead,
    CartRead,
    CheckoutRequestBody,
    CustomerCreate,
    CustomerRead,
    OrderRead,
    ProductRead,
    TokenRead,
)
from app.security import (
    AuthConfigurationError,
    create_access_token,
    hash_password,
    verify_password,
)


app = FastAPI(
    title="Commerce Data API",
    description="Commerce data, customer-scoped carts, and simulated checkout for the agentic AI learning project.",
    version="0.1.0",
)
logger = logging.getLogger(__name__)


@app.middleware("http")
async def log_http_request(request: Request, call_next):
    request_id = uuid4().hex
    context_token = set_request_id(request_id)
    started_at = perf_counter()
    route = "unmatched"
    try:
        response = await call_next(request)
        route = getattr(request.scope.get("route"), "path", "unmatched")
        status_code = response.status_code
        log_level = (
            logging.INFO
            if status_code < 400
            else logging.WARNING
            if status_code < 500
            else logging.ERROR
        )
        logger.log(
            log_level,
            "HTTP request completed",
            extra={
                "event": "http_request",
                "method": request.method,
                "route": route,
                "status_code": status_code,
                "duration_ms": round((perf_counter() - started_at) * 1000, 2),
            },
        )
        response.headers["X-Request-ID"] = request_id
        return response
    except Exception as error:
        route = getattr(request.scope.get("route"), "path", route)
        logger.error(
            "HTTP request failed",
            extra={
                "event": "http_request",
                "method": request.method,
                "route": route,
                "status_code": 500,
                "duration_ms": round((perf_counter() - started_at) * 1000, 2),
                "error_category": type(error).__name__,
            },
        )
        raise
    finally:
        reset_request_id(context_token)


def _load_cart(db: Session, customer_id: int, *, for_update: bool = False) -> Cart | None:
    query = (
        select(Cart)
        .where(Cart.customer_id == customer_id)
        .options(selectinload(Cart.items).joinedload(CartItem.product))
    )
    if for_update:
        query = query.with_for_update()
    return db.scalar(query)


def _get_or_create_cart(db: Session, customer_id: int) -> Cart:
    cart = db.scalar(
        select(Cart)
        .where(Cart.customer_id == customer_id)
        .options(selectinload(Cart.items))
        .with_for_update()
    )
    if cart is None:
        cart = Cart(customer_id=customer_id)
        db.add(cart)
        db.flush()
    return cart


def _cart_response(cart: Cart | None) -> CartRead:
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


def _find_checkout(
    db: Session, customer_id: int, idempotency_key: str
) -> Order | None:
    return db.scalar(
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


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post(
    "/api/customers",
    response_model=CustomerRead,
    status_code=status.HTTP_201_CREATED,
)
def create_customer(payload: CustomerCreate, db: Session = Depends(get_db)) -> Customer:
    password = payload.password.get_secret_value()
    if not 12 <= len(password) <= 128:
        raise HTTPException(
            status_code=422,
            detail="Password must be between 12 and 128 characters",
        )

    customer = Customer(
        email=str(payload.email),
        first_name=payload.first_name,
        last_name=payload.last_name,
        phone=payload.phone,
        credential=CustomerCredential(password_hash=hash_password(password)),
    )
    db.add(customer)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        logger.warning(
            "customer registration rejected",
            extra={"event": "customer_registration", "result": "duplicate_email"},
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A customer with this email already exists",
        ) from error
    db.refresh(customer)
    logger.info(
        "customer registered",
        extra={"event": "customer_registration", "result": "created"},
    )
    return customer


@app.post("/api/auth/token", response_model=TokenRead)
def login(
    credentials: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
) -> TokenRead:
    email = credentials.username.strip().lower()
    customer = db.scalar(select(Customer).where(Customer.email == email))
    if (
        customer is None
        or customer.credential is None
        or not verify_password(credentials.password, customer.credential.password_hash)
    ):
        logger.warning(
            "customer login rejected",
            extra={"event": "customer_login", "result": "invalid_credentials"},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        token = create_access_token(customer.id)
    except AuthConfigurationError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication is not configured",
        ) from error
    logger.info(
        "customer login succeeded",
        extra={"event": "customer_login", "result": "token_issued"},
    )
    return TokenRead(access_token=token)


@app.get("/api/products", response_model=list[ProductRead])
def list_products(
    category: str | None = None,
    max_price: float | None = Query(default=None, ge=0),
    db: Session = Depends(get_db),
) -> list[Product]:
    query = select(Product).order_by(Product.id)
    if category:
        query = query.where(Product.category.ilike(category))
    if max_price is not None:
        query = query.where(Product.price <= max_price)
    return list(db.scalars(query).all())


@app.get("/api/cart", response_model=CartRead)
def get_cart(
    current_customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> CartRead:
    return _cart_response(_load_cart(db, current_customer.id))


@app.post("/api/cart/items", response_model=CartRead)
def add_cart_item(
    payload: CartItemAdd,
    current_customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> CartRead:
    cart = _get_or_create_cart(db, current_customer.id)
    product = db.scalar(
        select(Product)
        .where(Product.id == payload.product_id)
        .with_for_update()
    )
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")

    item = next(
        (item for item in cart.items if item.product_id == product.id),
        None,
    )
    new_quantity = payload.quantity + (item.quantity if item is not None else 0)
    if new_quantity > product.stock_quantity:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Requested quantity exceeds available inventory",
        )

    if item is None:
        db.add(CartItem(cart=cart, product=product, quantity=payload.quantity))
    else:
        item.quantity = new_quantity
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cart changed concurrently; retry the request",
        ) from error
    logger.info(
        "cart item added",
        extra={
            "event": "cart_item_added",
            "product_id": product.id,
            "quantity": new_quantity,
        },
    )
    return _cart_response(_load_cart(db, current_customer.id))


@app.put("/api/cart/items/{product_id}", response_model=CartRead)
def set_cart_item_quantity(
    product_id: int,
    payload: CartItemQuantity,
    current_customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> CartRead:
    cart = _load_cart(db, current_customer.id, for_update=True)
    if cart is None:
        raise HTTPException(status_code=404, detail="Cart item not found")
    item = next(
        (item for item in cart.items if item.product_id == product_id),
        None,
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Cart item not found")

    product = db.scalar(
        select(Product).where(Product.id == product_id).with_for_update()
    )
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    if payload.quantity > product.stock_quantity:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Requested quantity exceeds available inventory",
        )

    item.quantity = payload.quantity
    db.commit()
    logger.info(
        "cart item quantity changed",
        extra={
            "event": "cart_item_quantity_changed",
            "product_id": product.id,
            "quantity": item.quantity,
        },
    )
    return _cart_response(_load_cart(db, current_customer.id))


@app.delete(
    "/api/cart/items/{product_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_cart_item(
    product_id: int,
    current_customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> Response:
    cart = _load_cart(db, current_customer.id, for_update=True)
    if cart is None:
        raise HTTPException(status_code=404, detail="Cart item not found")
    item = next(
        (item for item in cart.items if item.product_id == product_id),
        None,
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Cart item not found")
    db.delete(item)
    db.commit()
    logger.info(
        "cart item removed",
        extra={"event": "cart_item_removed", "product_id": product_id},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.post("/api/checkout", response_model=OrderRead, status_code=status.HTTP_201_CREATED)
def checkout(
    payload: CheckoutRequestBody,
    idempotency_key: str = Header(
        alias="Idempotency-Key", min_length=1, max_length=64
    ),
    current_customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> Order:
    existing_order = _find_checkout(db, current_customer.id, idempotency_key)
    if existing_order is not None:
        logger.info(
            "checkout retry returned existing order",
            extra={"event": "checkout_replayed", "result": "existing_order"},
        )
        return existing_order
    if not payload.confirm:
        logger.warning(
            "checkout rejected without explicit confirmation",
            extra={"event": "checkout_rejected", "result": "confirmation_required"},
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Set confirm=true to place this order",
        )

    cart = db.scalar(
        select(Cart)
        .where(Cart.customer_id == current_customer.id)
        .options(selectinload(Cart.items))
        .with_for_update()
    )
    # A previous request may have completed while this request waited for the cart lock.
    existing_order = _find_checkout(db, current_customer.id, idempotency_key)
    if existing_order is not None:
        logger.info(
            "concurrent checkout retry returned existing order",
            extra={"event": "checkout_replayed", "result": "existing_order"},
        )
        return existing_order
    if cart is None or not cart.items:
        logger.warning(
            "checkout rejected for empty cart",
            extra={"event": "checkout_rejected", "result": "empty_cart"},
        )
        raise HTTPException(status_code=409, detail="Cart is empty")

    product_ids = sorted(item.product_id for item in cart.items)
    products = db.scalars(
        select(Product)
        .where(Product.id.in_(product_ids))
        .order_by(Product.id)
        .with_for_update()
    ).all()
    products_by_id = {product.id: product for product in products}
    for item in cart.items:
        product = products_by_id.get(item.product_id)
        if product is None:
            logger.warning(
                "checkout rejected for unavailable product",
                extra={
                    "event": "checkout_rejected",
                    "result": "product_unavailable",
                },
            )
            raise HTTPException(status_code=409, detail="A cart product is unavailable")
        if item.quantity > product.stock_quantity:
            logger.warning(
                "checkout rejected for insufficient inventory",
                extra={
                    "event": "checkout_rejected",
                    "result": "insufficient_inventory",
                    "product_id": product.id,
                },
            )
            raise HTTPException(
                status_code=409,
                detail=f"Insufficient inventory for product {product.sku}",
            )

    if payload.simulate_payment_failure:
        logger.warning(
            "simulated payment declined",
            extra={"event": "checkout_payment", "result": "declined"},
        )
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="Simulated payment was declined; the cart was not changed",
        )

    total_amount = sum(
        (
            products_by_id[item.product_id].price * item.quantity
            for item in cart.items
        ),
        start=Decimal("0.00"),
    )
    order = Order(
        order_number=f"ORD-{uuid4().hex[:12].upper()}",
        customer=current_customer,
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
    db.add(order)
    db.flush()
    db.add(
        CheckoutRequest(
            customer_id=current_customer.id,
            idempotency_key=idempotency_key,
            order_id=order.id,
        )
    )
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        existing_order = _find_checkout(db, current_customer.id, idempotency_key)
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
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Checkout conflicted with another update; retry with the same idempotency key",
        ) from error

    order = _find_checkout(db, current_customer.id, idempotency_key)
    if order is None:
        raise RuntimeError("Checkout committed without an associated order")
    logger.info(
        "checkout completed",
        extra={
            "event": "checkout_completed",
            "result": "order_created",
            "item_count": len(order.items),
        },
    )
    return order


@app.get("/api/customers/{email}", response_model=CustomerRead)
def get_customer(
    email: str,
    current_customer: Customer = Depends(get_current_customer),
) -> Customer:
    if current_customer.email != email.strip().lower():
        raise HTTPException(status_code=404, detail="Customer not found")
    return current_customer


@app.get("/api/orders/{order_number}", response_model=OrderRead)
def get_order(
    order_number: str,
    current_customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> Order:
    order = db.scalar(
        select(Order)
        .where(
            Order.order_number == order_number,
            Order.customer_id == current_customer.id,
        )
        .options(
            joinedload(Order.customer),
            selectinload(Order.items).joinedload(OrderItem.product),
        )
    )
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return order
