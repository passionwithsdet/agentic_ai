import json
import logging
import os
from contextvars import ContextVar, Token
from datetime import datetime, timezone


request_id_context: ContextVar[str] = ContextVar("request_id", default="-")

STRUCTURED_FIELDS = (
    "event",
    "method",
    "route",
    "status_code",
    "duration_ms",
    "result",
    "error_category",
    "dialect",
    "operation",
    "customers_added",
    "credentials_added",
    "products_added",
    "orders_added",
    "product_id",
    "quantity",
    "item_count",
)


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(
                record.created, timezone.utc
            ).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": request_id_context.get(),
        }
        for field in STRUCTURED_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                entry[field] = value
        return json.dumps(entry, separators=(",", ":"), default=str)


def configure_logging() -> None:
    root_logger = logging.getLogger()
    if not any(getattr(handler, "_commerce_json", False) for handler in root_logger.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(JsonLogFormatter())
        handler._commerce_json = True
        root_logger.addHandler(handler)

    level_name = os.getenv("LOG_LEVEL", "INFO").upper()
    root_logger.setLevel(getattr(logging, level_name, logging.INFO))
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def set_request_id(request_id: str) -> Token:
    return request_id_context.set(request_id)


def reset_request_id(token: Token) -> None:
    request_id_context.reset(token)
