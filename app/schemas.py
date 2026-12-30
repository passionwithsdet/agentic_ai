from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, field_validator

from app.models import OrderStatus


class ProductRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    sku: str
    name: str
    description: str
    category: str
    price: Decimal
    stock_quantity: int
    speaker_count: int | None


class CustomerRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    first_name: str
    last_name: str
    phone: str | None


class CustomerCreate(BaseModel):
    email: EmailStr
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    phone: str | None = Field(default=None, max_length=30)
    password: SecretStr = Field(repr=False)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value


class TokenRead(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = 1800


class OrderItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    product_id: int
    quantity: int
    unit_price: Decimal
    product: ProductRead


class OrderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    order_number: str
    status: OrderStatus
    total_amount: Decimal
    created_at: datetime
    customer: CustomerRead
    items: list[OrderItemRead]


class CartItemAdd(BaseModel):
    product_id: int = Field(gt=0)
    quantity: int = Field(gt=0)


class CartItemQuantity(BaseModel):
    quantity: int = Field(gt=0)


class CartItemRead(BaseModel):
    product: ProductRead
    quantity: int
    unit_price: Decimal
    line_total: Decimal


class CartRead(BaseModel):
    items: list[CartItemRead]
    total_amount: Decimal


class AgentChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    thread_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[a-zA-Z0-9_-]+$",
    )


class AgentApprovalRequest(BaseModel):
    thread_id: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    approved: bool
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")


class AgentApprovalPreview(BaseModel):
    fingerprint: str
    cart: CartRead


class AgentTurnRead(BaseModel):
    thread_id: str
    message: str
    approval_required: bool = False
    approval: AgentApprovalPreview | None = None


class CheckoutRequestBody(BaseModel):
    confirm: bool
    simulate_payment_failure: bool = False
