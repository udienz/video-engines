"""Connection helpers."""

from __future__ import annotations

from sqlalchemy import Engine, create_engine

_PSYCOPG_PREFIX = "postgresql+psycopg://"


def sqlalchemy_url(url: str) -> str:
    """Map ``postgresql://`` / ``postgres://`` to the psycopg 3 driver.

    Plain ``postgresql://`` would make SQLAlchemy pick psycopg2, which is not installed.
    """
    for prefix in ("postgresql+psycopg://", "postgresql://", "postgres://"):
        if url.startswith(prefix):
            return _PSYCOPG_PREFIX + url[len(prefix) :]
    raise ValueError("database URL must start with postgresql:// or postgres://")


def make_engine(url: str) -> Engine:
    return create_engine(sqlalchemy_url(url), pool_pre_ping=True)
