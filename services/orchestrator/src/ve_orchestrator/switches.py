"""Switches the owner turns off in the dashboard; the environment can still force them off.

A switch has two sources. The environment (a host fact, e.g. ``VE_PUBLISHING_ENABLED=0`` in the
Visual Lab) and the owner's choice in the dashboard. Either one off means off: the dashboard can
pause a feature but never turn on what the host switched off, and an install without a stored
choice behaves exactly as before. The stored values are re-read at most every five seconds, so
a change needs no restart; a read that fails keeps the last good answer.
"""

from __future__ import annotations

import logging
import threading
import time

from sqlalchemy import Engine

from ve_orchestrator import app_settings

log = logging.getLogger(__name__)

_TTL_SECONDS = 5.0
_lock = threading.Lock()
_engine: Engine | None = None
_expires = 0.0
_paused: frozenset[str] = frozenset()


def configure(engine: Engine | None) -> None:
    """Say where the owner's choices are read from; without it only the environment counts."""
    global _engine, _expires, _paused
    with _lock:
        _engine, _expires, _paused = engine, 0.0, frozenset()


def paused_by_owner(key: str) -> bool:
    """Whether the owner turned this switch off in the dashboard."""
    global _expires, _paused
    with _lock:
        if _engine is None:
            return False
        now = time.monotonic()
        if now >= _expires:
            try:
                with _engine.connect() as conn:
                    values = app_settings.stored(conn)
                _paused = frozenset(k for k in app_settings.SWITCH_KEYS if values.get(k) is False)
            except Exception:
                log.warning("could not read the owner's switches", exc_info=True)
            _expires = now + _TTL_SECONDS
        return key in _paused
