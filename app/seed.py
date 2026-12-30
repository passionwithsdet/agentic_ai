from decimal import Decimal
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Customer,
    CustomerCredential,
    Order,
    OrderItem,
    OrderStatus,
    Product,
)
from app.security import hash_password


DEMO_PASSWORD = "DemoCustomer2026!"
logger = logging.getLogger(__name__)


CUSTOMERS = [
    {
        "email": "maya.chen@example.com",
        "first_name": "Maya",
        "last_name": "Chen",
        "phone": "+1-415-555-0101",
    },
    {
        "email": "james.patel@example.com",
        "first_name": "James",
        "last_name": "Patel",
        "phone": "+1-212-555-0102",
    },
    {
        "email": "sofia.garcia@example.com",
        "first_name": "Sofia",
        "last_name": "Garcia",
        "phone": "+1-312-555-0103",
    },
    {
        "email": "liam.johnson@example.com",
        "first_name": "Liam",
        "last_name": "Johnson",
        "phone": "+1-206-555-0104",
    },
    {
        "email": "amara.okafor@example.com",
        "first_name": "Amara",
        "last_name": "Okafor",
        "phone": "+1-617-555-0105",
    },
]

PRODUCTS = [
    {
        "sku": "AUD-1001",
        "name": "Studio Wireless Headphones",
        "description": "Over-ear Bluetooth headphones with active noise cancellation.",
        "category": "Audio",
        "price": Decimal("149.99"),
        "stock_quantity": 24,
    },
    {
        "sku": "AUD-1002",
        "name": "Portable Bluetooth Speaker",
        "description": "Water-resistant portable speaker with 12-hour battery life.",
        "category": "Audio",
        "price": Decimal("79.50"),
        "stock_quantity": 38,
    },
    {
        "sku": "AUD-1003",
        "name": "Four-Speaker Home Audio System",
        "description": "Compact wired home audio system with four satellite speakers.",
        "category": "Audio",
        "price": Decimal("89.99"),
        "stock_quantity": 12,
        "speaker_count": 4,
    },
    {
        "sku": "CMP-2001",
        "name": "Everyday Laptop 14",
        "description": "14-inch laptop with 16 GB memory and 512 GB solid-state storage.",
        "category": "Computers",
        "price": Decimal("899.00"),
        "stock_quantity": 12,
    },
    {
        "sku": "CMP-2002",
        "name": "Compact Wireless Keyboard",
        "description": "Low-profile wireless keyboard with rechargeable battery.",
        "category": "Computers",
        "price": Decimal("59.95"),
        "stock_quantity": 46,
    },
    {
        "sku": "HME-3001",
        "name": "Smart LED Bulb 2-Pack",
        "description": "Dimmable color smart bulbs compatible with common home hubs.",
        "category": "Home",
        "price": Decimal("34.99"),
        "stock_quantity": 60,
    },
    {
        "sku": "HME-3002",
        "name": "Temperature-Controlled Mug",
        "description": "Insulated 12-ounce mug with adjustable temperature control.",
        "category": "Home",
        "price": Decimal("99.00"),
        "stock_quantity": 18,
    },
    {
        "sku": "FIT-4001",
        "name": "Activity Tracker Band",
        "description": "Fitness band with heart-rate monitoring and sleep tracking.",
        "category": "Fitness",
        "price": Decimal("69.00"),
        "stock_quantity": 31,
    },
    {
        "sku": "FIT-4002",
        "name": "Insulated Steel Water Bottle",
        "description": "Leak-resistant 750 ml stainless-steel water bottle.",
        "category": "Fitness",
        "price": Decimal("28.50"),
        "stock_quantity": 54,
    },
    {
        "sku": "ACC-5001",
        "name": "USB-C 65W Charger",
        "description": "Dual-port fast charger with a foldable plug.",
        "category": "Accessories",
        "price": Decimal("44.99"),
        "stock_quantity": 42,
    },
    {
        "sku": "ACC-5002",
        "name": "USB-C Braided Cable",
        "description": "Two-meter braided USB-C charging and data cable.",
        "category": "Accessories",
        "price": Decimal("16.99"),
        "stock_quantity": 75,
    },
]

ORDERS = [
    {
        "order_number": "ORD-2026-1001",
        "customer_email": "maya.chen@example.com",
        "status": OrderStatus.SHIPPED,
        "items": [("AUD-1001", 1), ("ACC-5002", 2)],
    },
    {
        "order_number": "ORD-2026-1002",
        "customer_email": "james.patel@example.com",
        "status": OrderStatus.PROCESSING,
        "items": [("CMP-2002", 1), ("ACC-5001", 1)],
    },
    {
        "order_number": "ORD-2026-1003",
        "customer_email": "sofia.garcia@example.com",
        "status": OrderStatus.DELIVERED,
        "items": [("HME-3001", 2)],
    },
    {
        "order_number": "ORD-2026-1004",
        "customer_email": "liam.johnson@example.com",
        "status": OrderStatus.PENDING,
        "items": [("FIT-4001", 1), ("FIT-4002", 1)],
    },
    {
        "order_number": "ORD-2026-1005",
        "customer_email": "amara.okafor@example.com",
        "status": OrderStatus.SHIPPED,
        "items": [("HME-3002", 1), ("ACC-5002", 1)],
    },
    {
        "order_number": "ORD-2026-1006",
        "customer_email": "maya.chen@example.com",
        "status": OrderStatus.DELIVERED,
        "items": [("CMP-2001", 1), ("ACC-5001", 1)],
    },
]


def seed_database(session: Session) -> None:
    customers_added = 0
    credentials_added = 0
    products_added = 0
    orders_added = 0
    customers = {
        customer.email: customer
        for customer in session.scalars(select(Customer)).all()
    }
    demo_password_hash = None
    for data in CUSTOMERS:
        if data["email"] not in customers:
            customer = Customer(**data)
            session.add(customer)
            customers[customer.email] = customer
            customers_added += 1
        customer = customers[data["email"]]
        if customer.credential is None:
            if demo_password_hash is None:
                demo_password_hash = hash_password(DEMO_PASSWORD)
            customer.credential = CustomerCredential(
                password_hash=demo_password_hash
            )
            credentials_added += 1

    products = {product.sku: product for product in session.scalars(select(Product)).all()}
    for data in PRODUCTS:
        if data["sku"] not in products:
            product = Product(**data)
            session.add(product)
            products[product.sku] = product
            products_added += 1

    session.flush()
    existing_orders = {
        order.order_number for order in session.scalars(select(Order)).all()
    }
    for data in ORDERS:
        if data["order_number"] in existing_orders:
            continue
        order_items = [
            (products[sku], quantity) for sku, quantity in data["items"]
        ]
        total = sum(
            (product.price * quantity for product, quantity in order_items),
            start=Decimal("0.00"),
        )
        order = Order(
            order_number=data["order_number"],
            customer=customers[data["customer_email"]],
            status=data["status"],
            total_amount=total,
        )
        order.items = [
            OrderItem(product=product, quantity=quantity, unit_price=product.price)
            for product, quantity in order_items
        ]
        session.add(order)
        orders_added += 1

    session.commit()
    logger.info(
        "sample data synchronized",
        extra={
            "event": "sample_data_synchronized",
            "customers_added": customers_added,
            "credentials_added": credentials_added,
            "products_added": products_added,
            "orders_added": orders_added,
        },
    )
