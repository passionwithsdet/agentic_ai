from pathlib import Path
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from app.database import SessionLocal
from app.repositories.commerce import find_product_by_sku
from app.schemas import ProductRead


POLICY_DIRECTORY = Path(__file__).resolve().parent.parent / "knowledge"
mcp = FastMCP(
    "commerce-learning-server",
    instructions="Exposes validated public product details and approved policy content.",
)


@mcp.tool()
def get_product_details(sku: Annotated[str, Field(min_length=1, max_length=50)]) -> dict:
    """Return catalog details for one product SKU, including known specifications."""
    with SessionLocal() as session:
        product = find_product_by_sku(session, sku)
        if product is None:
            return {"error": "Product not found"}
        return ProductRead.model_validate(product).model_dump(mode="json")


@mcp.resource(
    "commerce://policies/shipping",
    name="Shipping policy",
    description="Approved shipping methods and delivery estimates for this learning store.",
    mime_type="text/markdown",
)
def shipping_policy() -> str:
    return (POLICY_DIRECTORY / "shipping.md").read_text(encoding="utf-8")


@mcp.prompt(
    name="product_finder",
    description="Help a customer search the verified product catalog without inventing specifications.",
)
def product_finder(request: str) -> str:
    return (
        "Help with this product request using catalog tools: "
        f"{request}\nOnly claim specifications present in tool results. "
        "Ask a clarifying question when a required constraint is ambiguous."
    )


if __name__ == "__main__":
    mcp.run(transport="stdio")
