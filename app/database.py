import logging
import os
from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.logging_config import configure_logging


configure_logging()
logger = logging.getLogger(__name__)


DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+psycopg://commerce:commerce@localhost:5432/commerce",
)


class Base(DeclarativeBase):
    pass


engine = create_engine(DATABASE_URL, pool_pre_ping=True)
logger.info(
    "database engine configured",
    extra={"event": "database_engine_configured", "dialect": engine.dialect.name},
)
if engine.dialect.name == "sqlite":
    @event.listens_for(engine, "connect")
    def enable_sqlite_foreign_keys(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


@event.listens_for(engine, "handle_error")
def log_database_error(exception_context):
    logger.error(
        "database operation failed",
        extra={
            "event": "database_operation_failed",
            "error_category": type(exception_context.original_exception).__name__,
        },
    )


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    with SessionLocal() as session:
        yield session
