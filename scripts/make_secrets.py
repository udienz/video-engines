#!/usr/bin/env python3
"""Generate the internal secrets as files (decision: docs/decisions/mvp-secret-handling.md).

    make_secrets.py --dir /etc/video-engines/secrets           production, run as root
    make_secrets.py --dir secrets --dev                        development
    make_secrets.py --dir ... --nodes node-a,node-b            one Redis account per node
    make_secrets.py --dir ... --rotate ve_node_token_dev-node  replace one secret
    make_secrets.py --dir ... --external                       prompt for secrets from outside

One file per secret. An existing file is never overwritten unless it is named in --rotate.
Only names are printed, never values. Standard library only, so it runs before anything is
installed.

Strict mode (the default) gives each file to the uid that reads it with mode 0400, which needs
root. --dev makes files world-readable instead, for a developer machine or CI without root;
never use it where other users share the machine.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import os
import re
import secrets
import sys
import tempfile
from collections.abc import Callable
from functools import partial
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

SERVICE_UID = 10001  # the user every Video Engines container runs as
REDIS_UID = 999  # the redis image's own user, which reads the ACL file
DATABASE = "video_engines"
DATABASE_USER = "video_engines"
NODE_NAME = re.compile(r"^[a-z][a-z0-9-]{0,62}$")
QUEUE_PREFIX = "ve.dispatch"

# Secrets that come from outside; entered once, never generated.
EXTERNAL = {
    "oidc_client_secret": "OIDC client secret (authentik, issue #44)",
    "ve_notify_telegram_bot_token": "Telegram bot token for HOLD notifications",
    "cloudflare_tunnel_token": "Cloudflare Tunnel token",
}


def token() -> str:
    return secrets.token_urlsafe(32)


def credential_key() -> str:
    """The key that seals stored credentials: 32 random bytes, base64url."""
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()


def acl_hash(password: str) -> str:
    return hashlib.sha256(password.encode()).hexdigest()


class Store:
    def __init__(self, directory: Path, *, dev: bool, rotate: set[str]) -> None:
        self.directory = directory
        self.dev = dev
        self.rotate = rotate
        self.created: list[str] = []
        self.kept: list[str] = []

    def path(self, name: str) -> Path:
        return self.directory / name

    def has(self, name: str) -> bool:
        return self.path(name).is_file()

    def read(self, name: str) -> str:
        return self.path(name).read_text().strip()

    def ensure(
        self, name: str, make: Callable[[], str], *, uid: int = SERVICE_UID, secret: bool = True
    ) -> str:
        """Return the file's content; create it when missing or named in --rotate."""
        if self.has(name) and name not in self.rotate:
            self.kept.append(name)
            return self.read(name)
        value = make()
        self.write(name, value, uid=uid, secret=secret)
        self.created.append(name)
        return value

    def write(self, name: str, value: str, *, uid: int = SERVICE_UID, secret: bool = True) -> None:
        target = self.path(name)
        fd, tmp = tempfile.mkstemp(dir=self.directory, prefix=".secret-")
        try:
            with os.fdopen(fd, "w") as handle:
                handle.write(value + "\n")
            if self.dev:
                os.chmod(tmp, 0o444 if secret else 0o644)
            else:
                os.chmod(tmp, 0o400)
                os.chown(tmp, uid, -1)
            os.replace(tmp, target)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def agent_url(node: str) -> str:
    return f"redis://agent-{node}:{quote(token(), safe='')}@redis:6379/0"


def password_of(url: str) -> str:
    return unquote(urlsplit(url).password or "")


def render_acl(store: Store, nodes: list[str], admin_password: str, orchestrator_url: str) -> str:
    """Redis users: the Orchestrator publishes, each node's agent consumes only its own queue.

    Keys are the Dramatiq keys of the queue. ``dramatiq`` itself is the namespace key that
    every Dramatiq script touches; the other nodes' queues stay out of reach.
    """
    lines = [
        "user default off",
        f"user admin on #{acl_hash(admin_password)} ~* &* +@all",
        f"user orchestrator on #{acl_hash(password_of(orchestrator_url))} "
        "~dramatiq ~dramatiq:* +@all -@dangerous -@admin",
    ]
    consumer = (
        "+@read +@write +@list +@hash +@set +@sortedset +@string +@scripting "
        "+@connection +@keyspace -@dangerous"
    )
    for node in nodes:
        queue = f"{QUEUE_PREFIX}.{node}"
        password = password_of(store.read(f"ve_redis_url_{node}"))
        lines.append(
            f"user agent-{node} on #{acl_hash(password)} ~dramatiq ~dramatiq:{queue} "
            f"~dramatiq:{queue}.* ~dramatiq:__acks__.*.{queue} ~dramatiq:__heartbeats__ {consumer}"
        )
    return "\n".join(lines)


def generate(store: Store, nodes: list[str], *, ports: tuple[int, int]) -> None:
    store.directory.mkdir(parents=True, exist_ok=True)
    if not store.dev:
        # The files carry the access control; the directory must be traversable by their readers.
        os.chmod(store.directory, 0o755)  # noqa: S103

    db_password = store.ensure("postgres_password", token)
    store.ensure(
        "ve_database_url",
        lambda: (
            f"postgresql://{DATABASE_USER}:{quote(db_password, safe='')}@postgres:5432/{DATABASE}"
        ),
    )
    # Seals the credentials entered in the dashboard. Losing it means entering them again, so it
    # belongs in every backup, apart from the database backup. Rotating it makes the stored ones
    # unreadable: re-enter them afterwards.
    store.ensure("ve_credential_key", credential_key)
    admin_password = store.ensure("redis_admin_password", token, uid=0)
    orchestrator_url = store.ensure(
        "ve_redis_url_orchestrator",
        lambda: f"redis://orchestrator:{quote(token(), safe='')}@redis:6379/0",
    )
    for node in nodes:
        store.ensure(f"ve_redis_url_{node}", partial(agent_url, node))
        store.ensure(f"ve_node_token_{node}", token)
    acl = render_acl(store, nodes, admin_password, orchestrator_url)
    if not store.has("redis_acl") or store.read("redis_acl") != acl or "redis_acl" in store.rotate:
        store.write("redis_acl", acl, uid=REDIS_UID)
        store.created.append("redis_acl")
    else:
        store.kept.append("redis_acl")

    if store.dev:
        postgres_port, redis_port = ports
        database = (
            f"postgresql://{DATABASE_USER}:{quote(db_password, safe='')}"
            f"@127.0.0.1:{postgres_port}/{DATABASE}"
        )
        redis = f"redis://admin:{quote(admin_password, safe='')}@127.0.0.1:{redis_port}/0"
        local = "\n".join(
            [
                "# Generated by make secrets (development).",
                "# Source it to run services or tests outside Compose.",
                f"VE_DATABASE_URL={database}",
                f"VE_REDIS_URL={redis}",
                f"VE_TEST_DATABASE_URL={database}",
                f"VE_TEST_REDIS_URL={redis}",
            ]
        )
        if not store.has("local.env") or store.read("local.env") != local.strip():
            store.write("local.env", local, secret=False)
            os.chmod(store.path("local.env"), 0o600)
            store.created.append("local.env")


def prompt_external(store: Store) -> None:
    for name, label in EXTERNAL.items():
        if store.has(name) and name not in store.rotate:
            store.kept.append(name)
            continue
        value = getpass.getpass(f"{label} (Enter to skip): ").strip()
        if value:
            store.write(name, value)
            store.created.append(name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--dir", type=Path, default=Path("/etc/video-engines/secrets"))
    parser.add_argument("--dev", action="store_true", help="world-readable files; no chown")
    parser.add_argument("--nodes", default="dev-node", help="comma-separated node names")
    parser.add_argument("--rotate", action="append", default=[], metavar="NAME")
    parser.add_argument("--external", action="store_true", help="prompt for secrets from outside")
    args = parser.parse_args(argv)

    nodes = [n for n in args.nodes.split(",") if n]
    bad = [n for n in nodes if not NODE_NAME.match(n)]
    if bad:
        print(f"error: not a valid node name: {', '.join(bad)}", file=sys.stderr)
        return 2
    if not args.dev and os.geteuid() != 0:
        print(
            "error: strict mode gives each file to the uid that reads it, which needs root.\n"
            "       Run it with sudo, or use --dev on a development machine.",
            file=sys.stderr,
        )
        return 2
    ports = (
        int(os.environ.get("VE_DEV_POSTGRES_PORT", "55432")),
        int(os.environ.get("VE_DEV_REDIS_PORT", "56379")),
    )
    rotate = set(args.rotate)
    if "postgres_password" in rotate:
        rotate.add("ve_database_url")  # the URL embeds the password
    store = Store(args.dir, dev=args.dev, rotate=rotate)
    generate(store, nodes, ports=ports)
    if args.external:
        prompt_external(store)
    for name in store.created:
        print(f"created  {name}")
    for name in store.kept:
        print(f"kept     {name}")
    if any(r.startswith("postgres_password") or r == "ve_database_url" for r in args.rotate):
        print("note: a new database password also needs ALTER ROLE; the volume keeps the old one.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
