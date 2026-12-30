from decimal import Decimal

from sqlalchemy.orm import Session

from app.models import Product
from app.repositories.commerce import search_products as repository_search_products


def search_products(
    session: Session,
    *,
    category: str | None = None,
    max_price: Decimal | float | None = None,
    speaker_count: int | None = None,
    keywords: str | None = None,
    limit: int = 20,
) -> list[Product]:
    return repository_search_products(
        session,
        category=category,
        max_price=max_price,
        speaker_count=speaker_count,
        keywords=keywords,
        limit=limit,
    )
