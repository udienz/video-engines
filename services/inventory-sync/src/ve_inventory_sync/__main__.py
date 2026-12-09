from __future__ import annotations

import argparse
import logging
import sys
import time

from sqlalchemy import text

from ve_inventory_sync import SERVICE_NAME
from ve_inventory_sync.config import SyncSettings
from ve_inventory_sync.runner import run_due
from ve_orchestrator.vault import Vault
from ve_persistence.db import make_engine
from ve_shared.config import load_settings
from ve_shared.errors import ConfigurationError
from ve_shared.logging import configure_logging

EXIT_CONFIG_ERROR = 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ve-inventory-sync")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("run", help="keep running and sync each source when it is due")
    once = sub.add_parser("once", help="sync one source now and exit")
    once.add_argument("--source", required=True, help="name of the source")
    args = parser.parse_args(argv)
    command = args.command or "run"  # the image starts the module without arguments

    configure_logging(SERVICE_NAME)
    try:
        settings = load_settings(SyncSettings)
    except ConfigurationError as exc:
        logging.getLogger(SERVICE_NAME).error(
            exc.message, extra={"fields": {"code": exc.code, **exc.details}}
        )
        return EXIT_CONFIG_ERROR
    configure_logging(SERVICE_NAME, settings.log_level, settings.log_format)
    engine = make_engine(settings.database_url.get_secret_value())
    vault = Vault(settings.credential_key) if settings.credential_key else None

    if command == "once":
        with engine.begin() as conn:
            changed = conn.execute(
                text(
                    "UPDATE inventory_source SET sync_requested_at = now() "
                    "WHERE name = :n AND locked_until IS NULL"
                ),
                {"n": args.source},
            ).rowcount
        if not changed:
            logging.getLogger(SERVICE_NAME).error("no idle source with that name")
            return 1
        run_due(engine, settings, vault)
        return 0
    while True:
        try:
            run_due(engine, settings, vault)
        except Exception:
            logging.getLogger(SERVICE_NAME).exception("tick failed")
        time.sleep(settings.tick_seconds)


if __name__ == "__main__":
    sys.exit(main())
