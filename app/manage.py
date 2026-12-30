import argparse
import logging

from app.logging_config import configure_logging
from app.database import Base, SessionLocal, engine
from app import models  # noqa: F401
from app.seed import seed_database


configure_logging()
logger = logging.getLogger(__name__)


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
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
    elif args.command == "init":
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
