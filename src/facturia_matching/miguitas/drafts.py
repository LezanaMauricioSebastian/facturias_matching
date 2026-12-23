"""Ediciones sin importar del preview Miguitas (equivalente al autosave de Odoo).

Tabla ``miguitas_drafts`` en ``PROCESS_SCHEMA``: una fila por proceso. No usa
``process_conversions`` porque exige una fila en ``export_templates`` (FK), que
FacturIA comparte entre empresas. Se guardan solo los campos que tocó el
operador; el resto se vuelve a matchear al abrir.
"""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime
from typing import Any, Dict, List

from facturia_matching.infra.config import PROCESS_SCHEMA, _mysql_table_ref, get_mysql_connection
from facturia_matching.miguitas.export import drafts_from_process_row

DRAFTS_TABLE = "miguitas_drafts"
_FINGERPRINT_KEYS = ("proveedor_nombre", "cuit", "tipo_raw", "numero_raw")

_table_ensured = False
_table_lock = threading.Lock()


def _table_ref() -> str:
    return _mysql_table_ref(PROCESS_SCHEMA, DRAFTS_TABLE)


def ensure_miguitas_drafts_table() -> None:
    global _table_ensured
    if _table_ensured:
        return
    with _table_lock:
        if _table_ensured:
            return
        conn = get_mysql_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {_table_ref()} (
                  process_id BIGINT NOT NULL,
                  company_id INT NULL,
                  data LONGTEXT NOT NULL,
                  updated_at DATETIME NOT NULL,
                  PRIMARY KEY (process_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                """
            )
            conn.commit()
            cur.close()
            _table_ensured = True
        finally:
            conn.close()


def _fingerprints(process_row: Dict[str, Any]) -> List[str]:
    """Huella por comprobante: si FacturIA reprocesa y cambia el orden, no se pisa otro."""
    return [
        hashlib.sha1(
            json.dumps([str(d.get(k) or "") for k in _FINGERPRINT_KEYS]).encode("utf-8")
        ).hexdigest()
        for d in drafts_from_process_row(process_row)
    ]


def save_draft(process_row: Dict[str, Any], comprobantes: List[Dict[str, Any]]) -> str:
    """Reemplaza lo guardado del proceso. Devuelve la fecha de guardado."""
    prints = _fingerprints(process_row)
    entries = [
        {**c, "fingerprint": prints[c["index"]]}
        for c in comprobantes
        if 0 <= c["index"] < len(prints)
    ]
    ensure_miguitas_drafts_table()
    now = datetime.now().replace(microsecond=0)
    conn = get_mysql_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            f"""
            INSERT INTO {_table_ref()} (process_id, company_id, data, updated_at)
            VALUES (%s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
              company_id=VALUES(company_id), data=VALUES(data), updated_at=VALUES(updated_at)
            """,
            (
                int(process_row["id"]),
                process_row.get("company_id"),
                json.dumps({"version": 1, "comprobantes": entries}, ensure_ascii=False),
                now,
            ),
        )
        conn.commit()
        cur.close()
    finally:
        conn.close()
    return now.isoformat(sep=" ")


def load_draft(process_row: Dict[str, Any]) -> Dict[int, Dict[str, Any]]:
    """Ediciones guardadas por índice de comprobante (vacío si no hay)."""
    if not process_row.get("id"):
        return {}
    ensure_miguitas_drafts_table()
    conn = get_mysql_connection()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(
            f"SELECT data FROM {_table_ref()} WHERE process_id=%s", (int(process_row["id"]),)
        )
        found = cur.fetchone()
        cur.close()
    finally:
        conn.close()
    if not found:
        return {}
    prints = _fingerprints(process_row)
    out: Dict[int, Dict[str, Any]] = {}
    for entry in json.loads(found["data"]).get("comprobantes") or []:
        idx = entry["index"]
        if 0 <= idx < len(prints) and entry.pop("fingerprint", None) == prints[idx]:
            out[idx] = entry
    return out
