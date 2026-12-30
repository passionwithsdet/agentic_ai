import argparse
import logging

from sqlalchemy import inspect, text

from app.logging_config import configure_logging
from app.database import Base, SessionLocal, engine
from app import models  # noqa: F401
from app.seed import seed_database


configure_logging()
logger = logging.getLogger(__name__)

AGENT_TABLES = (
    "checkpoint_writes",
    "checkpoint_blobs",
    "checkpoints",
    "checkpoint_migrations",
    "langchain_pg_embedding",
    "langchain_pg_collection",
)


def ensure_existing_schema_compatibility() -> None:
    additions = {"products": {"speaker_count": "INTEGER"}}
    inspector = inspect(engine)
    for table_name, columns in additions.items():
        if table_name not in inspector.get_table_names():
            continue
        existing_columns = {column["name"] for column in inspector.get_columns(table_name)}
        for column_name, column_type in columns.items():
            if column_name in existing_columns:
                continue
            with engine.begin() as connection:
                connection.execute(
                    text(
                        f"ALTER TABLE {table_name} "
                        f"ADD COLUMN {column_name} {column_type}"
                    )
                )
            logger.info(
                "existing database schema upgraded",
                extra={
                    "event": "database_schema_upgraded",
                    "operation": f"add_{table_name}_{column_name}",
                },
            )


def drop_agent_state() -> None:
    with engine.begin() as connection:
        for table_name in AGENT_TABLES:
            connection.execute(
                text(f'DROP TABLE IF EXISTS "{table_name}" CASCADE')
            )
    logger.info(
        "agent state tables removed",
        extra={"event": "database_agent_state_removed"},
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Create, seed, or reset the commerce database.")
    parser.add_argument("command", choices=("init", "seed", "reset"))
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Confirm destructive database reset.",
    )
    args = parser.parse_args()

    if args.command == "reset" and not args.yes:
        parser.error("reset drops all tables; rerun with --yes to confirm.")

    logger.info(
        "database command started",
        extra={"event": "database_command_started", "operation": args.command},
    )
    if args.command == "reset":
        drop_agent_state()
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
    else:
        ensure_existing_schema_compatibility()

    if args.command == "init":
        Base.metadata.create_all(bind=engine)

    if args.command in ("init", "reset"):
        with SessionLocal() as session:
            seed_database(session)
        print("Database schema created and sample data loaded.")
    else:
        with SessionLocal() as session:
            seed_database(session)
        print("Sample data loaded (existing records were preserved).")
    logger.info(
        "database command completed",
        extra={"event": "database_command_completed", "operation": args.command},
    )


if __name__ == "__main__":
    main()
