"""Credential commands for the host: ``python -m ve_orchestrator.credential_tool``.

    export NAME --file PATH     write one credential's plain value to a file (mode 0400)
    rekey --new-key-file PATH   seal every credential under a new key

Both print names, never values. ``export`` exists so a file copy (the restic password the backup
scripts read) is written by a one-shot container, not by the API
(docs/decisions/mvp-managed-configuration.md).
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from pydantic import SecretStr

from ve_orchestrator import SERVICE_NAME, credentials
from ve_orchestrator.errors import NotFoundError
from ve_orchestrator.vault import Vault, VaultUnavailableError
from ve_persistence import audit
from ve_persistence.db import make_engine
from ve_shared.config import CredentialSettings, DatabaseSettings, load_settings
from ve_shared.errors import ConfigurationError, VideoEnginesError
from ve_shared.logging import configure_logging
from ve_shared.tokens import write_secret

log = logging.getLogger(SERVICE_NAME)
SYSTEM = audit.Actor("system", "credential-tool")


class ToolSettings(DatabaseSettings, CredentialSettings):
    pass


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m ve_orchestrator.credential_tool")
    sub = parser.add_subparsers(dest="command", required=True)
    export = sub.add_parser("export", help="write a credential to a file")
    export.add_argument("name")
    export.add_argument("--file", required=True, type=Path, dest="path")
    export.add_argument("--owner-uid", type=int, default=None)
    rekey = sub.add_parser("rekey", help="seal every credential under a new key")
    rekey.add_argument("--new-key-file", required=True, type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    configure_logging(SERVICE_NAME)
    try:
        settings = load_settings(ToolSettings)
        engine = make_engine(settings.database_url.get_secret_value())
        vault = Vault(settings.credential_key) if settings.credential_key else None
        if vault is None:
            raise VaultUnavailableError("No credential key is configured (ve_credential_key)")
        with engine.begin() as conn:
            if args.command == "export":
                value = credentials.export(conn, vault, args.name, actor=SYSTEM)
                write_secret(args.path, value, args.owner_uid)
                log.info("exported", extra={"fields": {"credential": args.name}})
            else:
                new = Vault(SecretStr(args.new_key_file.read_text().strip()))
                names = credentials.rekey(conn, vault, new, actor=SYSTEM)
                log.info("rekeyed", extra={"fields": {"credentials": names}})
    except (ConfigurationError, VideoEnginesError, NotFoundError, OSError) as exc:
        log.error(str(exc), extra={"fields": {"code": getattr(exc, "code", "io.error")}})
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
