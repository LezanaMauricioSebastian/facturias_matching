"""Lee el formato de números de la empresa desde MySQL ``settings`` (FacturIA)."""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional, Tuple

from facturia_matching.core.number_format import (
    DEFAULT_NUMBER_FORMAT,
    normalize_number_format,
)
from facturia_matching.infra.config import PROCESS_SCHEMA, _mysql_table_ref, get_mysql_connection

logger = logging.getLogger(__name__)

SETTINGS_TABLE = "settings"
SETTINGS_CLASS = "Facturia"
KEY_DECIMAL = "number_decimal_sep"
KEY_THOUSANDS = "number_thousands_sep"

_CACHE_TTL_S = 10.0
_CACHE: Dict[int, Tuple[float, Dict[str, str]]] = {}


def clear_number_format_cache() -> None:
    _CACHE.clear()


def load_company_number_format(company_id: Any) -> Dict[str, str]:
    """``{decimal, thousands}`` de la empresa. Sin fila o sin MySQL: default FacturIA."""
    try:
        cid = int(company_id or 0)
    except (TypeError, ValueError):
        cid = 0
    if cid <= 0:
        return dict(DEFAULT_NUMBER_FORMAT)

    now = time.monotonic()
    cached = _CACHE.get(cid)
    if cached is not None and (now - cached[0]) < _CACHE_TTL_S:
        return dict(cached[1])

    fmt = dict(DEFAULT_NUMBER_FORMAT)
    try:
        table_ref = _mysql_table_ref(PROCESS_SCHEMA, SETTINGS_TABLE)
        conn = get_mysql_connection()
        try:
            cur = conn.cursor(dictionary=True)
            try:
                cur.execute(
                    f"""
                    SELECT `key`, `value`
                    FROM {table_ref}
                    WHERE company_id = %s
                      AND class = %s
                      AND `key` IN (%s, %s)
                    """,
                    (cid, SETTINGS_CLASS, KEY_DECIMAL, KEY_THOUSANDS),
                )
                rows = cur.fetchall() or []
            finally:
                cur.close()
        finally:
            conn.close()
        values = {
            str(row.get("key") or ""): "" if row.get("value") is None else str(row.get("value"))
            for row in rows
            if isinstance(row, dict)
        }
        fmt = normalize_number_format(
            {
                "decimal": values.get(KEY_DECIMAL, DEFAULT_NUMBER_FORMAT["decimal"]),
                "thousands": values.get(KEY_THOUSANDS, DEFAULT_NUMBER_FORMAT["thousands"]),
            }
        )
    except Exception as exc:
        logger.warning("No se pudo leer el formato de números de la empresa %s: %s", cid, exc)
        fmt = dict(DEFAULT_NUMBER_FORMAT)

    _CACHE[cid] = (now, dict(fmt))
    return dict(fmt)


def session_company_number_format() -> Dict[str, str]:
    """Formato de la empresa de la sesión MCP. Sin sesión: default FacturIA."""
    try:
        from facturia_matching.mcp.auth_context import facturia_cookie_header
        from facturia_matching.mcp.session_company import session_company_id

        if not facturia_cookie_header():
            return dict(DEFAULT_NUMBER_FORMAT)
        return load_company_number_format(session_company_id())
    except Exception:
        return dict(DEFAULT_NUMBER_FORMAT)
