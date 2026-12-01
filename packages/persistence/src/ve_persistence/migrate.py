"""Run and inspect database migrations without an alembic.ini file.

    python -m ve_persistence.migrate upgrade        # apply all migrations
    python -m ve_persistence.migrate check          # fail if schema.py and migrations differ
    python -m ve_persistence.migrate current        # revision in the database
    python -m ve_persistence.migrate heads          # newest revision in the code
    python -m ve_persistence.migrate revision -m "add x"   # autogenerate a new migration

Reads VE_DATABASE_URL. Migrations are forward-only: there is no downgrade.
"""

from __future__ import annotations

import argparse
import logging
import sys
from importlib.resources import files

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, text

from ve_persistence.db import sqlalchemy_url
from ve_shared.config import DatabaseSettings, load_settings
from ve_shared.errors import ConfigurationError
from ve_shared.logging import configure_logging

EXIT_CONFIG_ERROR = 2
MIGRATIONS = files("ve_persistence").joinpath("migrations")


def alembic_config(database_url: str | None = None) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    if database_url:
        # ConfigParser interpolation treats % specially; escape it.
        config.set_main_option("sqlalchemy.url", sqlalchemy_url(database_url).replace("%", "%%"))
    return config


def code_head() -> str:
    """Newest migration revision shipped with this code."""
    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    if head is None:
        raise RuntimeError("no migrations found")
    return head


def database_revision(connection: Connection) -> str | None:
    exists = connection.execute(text("SELECT to_regclass('public.alembic_version')")).scalar()
    if exists is None:
        return None
    revision: str | None = connection.execute(
        text("SELECT version_num FROM alembic_version")
    ).scalar()
    return revision


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ve_persistence.migrate")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("upgrade", help="apply all migrations")
    sub.add_parser("check", help="fail when schema.py has changes without a migration")
    sub.add_parser("current", help="show the revision applied to the database")
    sub.add_parser("heads", help="show the newest revision in the code")
    revision = sub.add_parser("revision", help="autogenerate a migration from schema.py")
    revision.add_argument("-m", "--message", required=True)
    revision.add_argument("--rev-id")
    args = parser.parse_args(argv)

    configure_logging("migrate", fmt="console")
    if args.command == "heads":
        print(code_head())
        return 0
    try:
        settings = load_settings(DatabaseSettings)
    except ConfigurationError as exc:
        logging.getLogger("migrate").error(exc.message, extra={"fields": exc.details})
        return EXIT_CONFIG_ERROR
    config = alembic_config(settings.database_url.get_secret_value())
    if args.command == "upgrade":
        command.upgrade(config, "head")
    elif args.command == "check":
        command.check(config)
    elif args.command == "current":
        command.current(config)
    elif args.command == "revision":
        command.revision(config, message=args.message, autogenerate=True, rev_id=args.rev_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
