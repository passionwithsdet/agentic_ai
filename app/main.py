import logging
from time import perf_counter
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import get_current_customer
from app.agent.runtime import (
    AgentApprovalNotPending,
    AgentConfigurationError,
    AgentUnavailable,
    run_agent_turn,
)
from app.database import get_db
from app.logging_config import reset_request_id, set_request_id
from app.models import (
    Customer,
    CustomerCredential,
    Order,
    Product,
)
from app.repositories.commerce import find_customer_order
from app.schemas import (
    CartItemAdd,
    CartItemQuantity,
    CartItemRead,
    CartRead,
    AgentApprovalRequest,
    AgentChatRequest,
    AgentTurnRead,
    CheckoutRequestBody,
    CustomerCreate,
    CustomerRead,
    OrderRead,
    ProductRead,
    TokenRead,
)
from app.services import cart as cart_service
from app.services.checkout import checkout as checkout_service
from app.services.errors import CommerceError
from app.services.products import search_products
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


@app.exception_handler(CommerceError)
async def handle_commerce_error(_request: Request, error: CommerceError) -> JSONResponse:
    return JSONResponse(
        status_code=error.status_code,
        content={"detail": error.detail},
    )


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


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/agent/chat", response_model=AgentTurnRead)
async def agent_chat(
    payload: AgentChatRequest,
    current_customer: Customer = Depends(get_current_customer),
) -> AgentTurnRead:
    try:
        turn = await run_agent_turn(
            current_customer.id,
            payload.thread_id,
            message=payload.message,
        )
    except AgentConfigurationError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error
    except AgentUnavailable as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error
    return AgentTurnRead(
        thread_id=turn.thread_id,
        message=turn.message,
        approval_required=turn.approval_required,
        approval=turn.approval,
    )


@app.post("/api/agent/approve", response_model=AgentTurnRead)
async def agent_approve(
    payload: AgentApprovalRequest,
    current_customer: Customer = Depends(get_current_customer),
) -> AgentTurnRead:
    try:
        turn = await run_agent_turn(
            current_customer.id,
            payload.thread_id,
            approval={
                "approved": payload.approved,
                "fingerprint": payload.fingerprint,
            },
        )
    except AgentConfigurationError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error
    except AgentUnavailable as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error
    except AgentApprovalNotPending as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from error
    return AgentTurnRead(
        thread_id=turn.thread_id,
        message=turn.message,
        approval_required=turn.approval_required,
        approval=turn.approval,
    )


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
    speaker_count: int | None = Query(default=None, ge=0),
    keywords: str | None = None,
    limit: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
) -> list[Product]:
    return search_products(
        db,
        category=category,
        max_price=max_price,
        speaker_count=speaker_count,
        keywords=keywords,
        limit=limit,
    )


@app.get("/api/cart", response_model=CartRead)
def get_cart(
    current_customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> CartRead:
    return cart_service.get_customer_cart(db, current_customer.id)


@app.post("/api/cart/items", response_model=CartRead)
def add_cart_item(
    payload: CartItemAdd,
    current_customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> CartRead:
    return cart_service.add_item(
        db, current_customer.id, payload.product_id, payload.quantity
    )


@app.put("/api/cart/items/{product_id}", response_model=CartRead)
def set_cart_item_quantity(
    product_id: int,
    payload: CartItemQuantity,
    current_customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> CartRead:
    return cart_service.set_item_quantity(
        db, current_customer.id, product_id, payload.quantity
    )


@app.delete(
    "/api/cart/items/{product_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_cart_item(
    product_id: int,
    current_customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> Response:
    cart_service.remove_item(db, current_customer.id, product_id)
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
    return checkout_service(
        db,
        current_customer,
        idempotency_key,
        confirmed=payload.confirm,
        simulate_payment_failure=payload.simulate_payment_failure,
    )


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
    order = find_customer_order(db, current_customer.id, order_number)
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return order
