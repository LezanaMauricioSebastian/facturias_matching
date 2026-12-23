"""Pool de conexiones MySQL: reutiliza sockets abiertos entre consultas."""

from __future__ import annotations

import os
import threading
import time
from typing import Any, List, Optional

from mysql.connector import connect as connect_mysql

from facturia_matching.infra.db_resolve import mysql_connect_kwargs

_IDLE_LIMIT = 8
_COOLDOWN_S = 4.0
_RETRY_SLEEP_S = 0.35
_CONNECT_ATTEMPTS = 2

_lock = threading.Lock()
_idle: List[Any] = []
_cooldown_until = 0.0
_cooldown_error: Optional[BaseException] = None


def _idle_limit() -> int:
    raw = (os.getenv("MYSQL_POOL_SIZE") or str(_IDLE_LIMIT)).strip()
    try:
        value = int(raw)
    except ValueError:
        value = _IDLE_LIMIT
    return max(1, min(value, 32))


def _is_retryable(exc: BaseException) -> bool:
    errno = getattr(exc, "errno", None)
    if errno in (1045, 1044, 1049):
        return False
    if errno in (2003, 2002, 2013, 2006):
        return True
    text = str(exc).lower()
    return any(
        token in text
        for token in (
            "can't connect",
            "timed out",
            "timeout",
            "connection refused",
            "not connected",
        )
    )


def _real_close(conn: Any) -> None:
    try:
        conn.close()
    except Exception:
        pass


def _alive(conn: Any) -> bool:
    try:
        conn.ping(reconnect=False, attempts=1, delay=0)
        return True
    except TypeError:
        try:
            conn.ping(reconnect=False)
            return True
        except Exception:
            return False
    except Exception:
        return False


def _connect_kwargs() -> dict:
    from facturia_matching.infra import config as cfg

    return mysql_connect_kwargs(
        cfg.DB_HOST_MYSQL,
        cfg.DB_USER_MYSQL,
        cfg.DB_PASSWORD_MYSQL,
        cfg.DB_PORT_MYSQL,
        cfg.DB_NAME_MYSQL,
    )


def _connect_with_retry() -> Any:
    last: Optional[BaseException] = None
    for attempt in range(_CONNECT_ATTEMPTS):
        try:
            return connect_mysql(**_connect_kwargs())
        except Exception as exc:
            last = exc
            if not _is_retryable(exc) or attempt == _CONNECT_ATTEMPTS - 1:
                break
            time.sleep(_RETRY_SLEEP_S)
    assert last is not None
    raise last


def _mark_failure(exc: BaseException) -> None:
    global _cooldown_until, _cooldown_error
    with _lock:
        _cooldown_until = time.monotonic() + _COOLDOWN_S
        _cooldown_error = exc


def _mark_success() -> None:
    global _cooldown_until, _cooldown_error
    with _lock:
        _cooldown_until = 0.0
        _cooldown_error = None


def _cooling_error() -> Optional[BaseException]:
    with _lock:
        if _cooldown_error is not None and time.monotonic() < _cooldown_until:
            return _cooldown_error
    return None


def _take_idle() -> Optional[Any]:
    while True:
        with _lock:
            if not _idle:
                return None
            conn = _idle.pop()
        if _alive(conn):
            return conn
        _real_close(conn)


def checkout_mysql_connection() -> "_PooledConnection":
    conn = _take_idle()
    if conn is None:
        cooling = _cooling_error()
        if cooling is not None:
            raise cooling
        try:
            conn = _connect_with_retry()
        except Exception as exc:
            if _is_retryable(exc):
                _mark_failure(exc)
            raise
        _mark_success()
    return _PooledConnection(conn)


def release_mysql_connection(conn: Any) -> None:
    if conn is None:
        return
    try:
        conn.rollback()
    except Exception:
        _real_close(conn)
        return
    if not _alive(conn):
        _real_close(conn)
        return
    with _lock:
        if len(_idle) < _idle_limit():
            _idle.append(conn)
            return
    _real_close(conn)


def reset_mysql_pool() -> None:
    """Cierra conexiones idle. Uso en tests."""
    global _cooldown_until, _cooldown_error
    with _lock:
        pending = list(_idle)
        _idle.clear()
        _cooldown_until = 0.0
        _cooldown_error = None
    for conn in pending:
        _real_close(conn)


class _PooledConnection:
    """Devuelve la conexión al pool en close(), en vez de cerrar el socket."""

    def __init__(self, conn: Any):
        self._conn = conn
        self._returned = False

    def close(self) -> None:
        if self._returned:
            return
        self._returned = True
        release_mysql_connection(self._conn)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    def __enter__(self) -> "_PooledConnection":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
