"""Aprendizaje Miguitas: última categoría / centro de costo por empresa + CUIT.

Tabla ``miguitas_gasto_memory`` en ``PROCESS_SCHEMA`` (mismo patrón que
``product_label_memory``). Se escribe al importar con éxito y se lee antes
del historial de la API de Miguitas.
"""

from __future__ import annotations

import logging
import re
import threading
from datetime import datetime
from typing import Any, Dict, Optional

from facturia_matching.infra.config import PROCESS_SCHEMA, _mysql_table_ref, get_mysql_connection

logger = logging.getLogger(__name__)

MEMORY_TABLE = "miguitas_gasto_memory"
_CUIT_RE = re.compile(r"\D+")

_table_ensured = False
_table_lock = threading.Lock()


def _digits_cuit(cuit: Any) -> str:
    return _CUIT_RE.sub("", str(cuit or ""))


def _table_ref() -> str:
    return _mysql_table_ref(PROCESS_SCHEMA, MEMORY_TABLE)


def ensure_miguitas_gasto_memory_table() -> None:
    global _table_ensured
    if _table_ensured:
        return
    with _table_lock:
        if _table_ensured:
            return
        ref = _table_ref()
        ddl = f"""
        CREATE TABLE IF NOT EXISTS {ref} (
          id BIGINT NOT NULL AUTO_INCREMENT,
          company_id INT NOT NULL,
          proveedor_cuit VARCHAR(11) NOT NULL,
          categoria_id INT NULL,
          centro_costo_id INT NULL,
          updated_at DATETIME NOT NULL,
          PRIMARY KEY (id),
          UNIQUE KEY uq_miguitas_gasto_co_cuit (company_id, proveedor_cuit)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """
        conn = get_mysql_connection()
        try:
            cur = conn.cursor()
            cur.execute(ddl)
            conn.commit()
            cur.close()
            _table_ensured = True
        except Exception:
            logger.exception("ensure_miguitas_gasto_memory_table failed")
            raise
        finally:
            conn.close()


def lookup_gasto_memory(
    *,
    company_id: Optional[int],
    cuit: Any,
) -> Dict[str, Optional[int]]:
    """Última categoría/centro aprendidos para ese CUIT en la empresa FacturIA."""
    empty: Dict[str, Optional[int]] = {"categoria_id": None, "centro_costo_id": None}
    dig = _digits_cuit(cuit)
    if company_id is None or len(dig) != 11:
        return empty
    try:
        ensure_miguitas_gasto_memory_table()
    except Exception:
        return empty
    conn = get_mysql_connection()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(
            f"""
            SELECT categoria_id, centro_costo_id
            FROM {_table_ref()}
            WHERE company_id=%s AND proveedor_cuit=%s
            LIMIT 1
            """,
            (int(company_id), dig),
        )
        row = cur.fetchone() or {}
        cur.close()
        return {
            "categoria_id": int(row["categoria_id"]) if row.get("categoria_id") is not None else None,
            "centro_costo_id": int(row["centro_costo_id"]) if row.get("centro_costo_id") is not None else None,
        }
    except Exception:
        logger.exception("lookup_gasto_memory failed company_id=%s cuit=%s", company_id, dig)
        return empty
    finally:
        conn.close()


def upsert_gasto_memory(
    *,
    company_id: Optional[int],
    cuit: Any,
    categoria_id: Optional[int],
    centro_costo_id: Optional[int],
) -> None:
    """Persiste la elección del operador tras un alta exitosa en Miguitas."""
    dig = _digits_cuit(cuit)
    if company_id is None or len(dig) != 11:
        return
    if categoria_id is None and centro_costo_id is None:
        return
    try:
        ensure_miguitas_gasto_memory_table()
    except Exception:
        return
    conn = get_mysql_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            f"""
            INSERT INTO {_table_ref()}
              (company_id, proveedor_cuit, categoria_id, centro_costo_id, updated_at)
            VALUES (%s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
              categoria_id=COALESCE(VALUES(categoria_id), categoria_id),
              centro_costo_id=COALESCE(VALUES(centro_costo_id), centro_costo_id),
              updated_at=VALUES(updated_at)
            """,
            (
                int(company_id),
                dig,
                int(categoria_id) if categoria_id is not None else None,
                int(centro_costo_id) if centro_costo_id is not None else None,
                datetime.utcnow(),
            ),
        )
        conn.commit()
        cur.close()
    except Exception:
        logger.exception("upsert_gasto_memory failed company_id=%s cuit=%s", company_id, dig)
    finally:
        conn.close()
