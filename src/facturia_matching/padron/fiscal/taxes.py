"""
Padrón de impuestos desde view_padron_facturia_actualizado (ids_impuestos / impuesto).
El padrón histórico principal (rubro, diario, cuenta) sigue en DB_TABLE_NAME (vista vieja).
"""
import json
import re
from typing import Any, Dict, List, Optional, Tuple

from psycopg2.extras import RealDictCursor
from psycopg2.sql import Identifier, SQL
from rapidfuzz import fuzz, process as rf_process

from facturia_matching.infra.cache import registered_cache
from facturia_matching.infra.config import (
    DB_SCHEMA,
    DB_TABLE_NAME_TAXES,
    pg_connect,
)
from facturia_matching.infra.settings import padron_settings
from facturia_matching.odoo.tax_catalog import (
    clear_odoo_tax_catalog_cache,
    get_tax_name_by_id,
    iva_pct_from_tax_id,
    primary_iva_tax_id,
    split_iva_and_other_tax_ids,
)


_TAX_PADRON_CACHE: Optional[List[Dict[str, Any]]] = None
_TAX_PADRON_BY_CUIT: Optional[Dict[str, List[int]]] = None


def _normalize(s: Any) -> str:
    if s is None:
        return ""
    return " ".join(str(s).strip().split())


def _digits_only(s: str) -> str:
    return "".join(ch for ch in _normalize(s) if ch.isdigit())


def _pg_conn():
    return pg_connect()


def _tax_table_ident() -> SQL:
    return SQL("{}.{}").format(Identifier(DB_SCHEMA), Identifier(DB_TABLE_NAME_TAXES))


def parse_ids_impuestos(raw: Any) -> List[int]:
    """Parsea '[63]', '[63, 70]' o lista a ids enteros."""
    if raw is None:
        return []
    if isinstance(raw, list):
        out = []
        for x in raw:
            try:
                out.append(int(x))
            except (TypeError, ValueError):
                pass
        return out
    s = str(raw).strip()
    if not s:
        return []
    try:
        parsed = json.loads(s)
        if isinstance(parsed, list):
            return [int(x) for x in parsed if str(x).strip().isdigit() or isinstance(x, int)]
    except json.JSONDecodeError:
        pass
    return [int(x) for x in re.findall(r"\d+", s)]


def _tax_padron_rows(limit: Optional[int] = None) -> List[Dict[str, Any]]:
    if limit is None:
        limit = padron_settings().tax_limit
    with _pg_conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            q = SQL(
                """
                SELECT
                  nombre_contacto AS name,
                  numero_documento AS doc,
                  ids_impuestos,
                  impuesto
                FROM {t}
                WHERE nombre_contacto IS NOT NULL AND trim(nombre_contacto) <> ''
                LIMIT {lim}
                """
            ).format(t=_tax_table_ident(), lim=SQL(str(int(limit))))
            cur.execute(q)
            rows = []
            for r in cur.fetchall():
                tax_ids = parse_ids_impuestos(r.get("ids_impuestos"))
                imp = r.get("impuesto")
                if imp is not None and str(imp).strip().isdigit() and int(imp) not in tax_ids:
                    tax_ids = [int(imp)] + tax_ids
                rows.append(
                    {
                        "name": _normalize(r.get("name")),
                        "doc": _normalize(r.get("doc")),
                        "tax_ids": tax_ids,
                    }
                )
            return rows


def get_tax_padron_cached() -> List[Dict[str, Any]]:
    global _TAX_PADRON_CACHE, _TAX_PADRON_BY_CUIT
    if _TAX_PADRON_CACHE is None:
        try:
            _TAX_PADRON_CACHE = _tax_padron_rows()
        except Exception:
            _TAX_PADRON_CACHE = []
        _TAX_PADRON_BY_CUIT = None
    return _TAX_PADRON_CACHE


def get_tax_padron_by_cuit() -> Dict[str, List[int]]:
    """Índice CUIT → tax_ids (O(1) vs scan lineal del padrón)."""
    global _TAX_PADRON_BY_CUIT
    if _TAX_PADRON_BY_CUIT is None:
        by_cuit: Dict[str, List[int]] = {}
        for r in get_tax_padron_cached():
            doc = _digits_only(r.get("doc") or "")
            if doc and r.get("tax_ids"):
                by_cuit[doc] = list(r["tax_ids"])
        _TAX_PADRON_BY_CUIT = by_cuit
    return _TAX_PADRON_BY_CUIT


@registered_cache("fiscal.taxes")
def clear_tax_padron_cache() -> None:
    global _TAX_PADRON_CACHE, _TAX_PADRON_BY_CUIT
    _TAX_PADRON_CACHE = None
    _TAX_PADRON_BY_CUIT = None
    clear_odoo_tax_catalog_cache()


def padron_tax_match_key(nombre: str, cuit: str) -> str:
    cuit_n = _digits_only(cuit)
    if cuit_n:
        return f"cuit:{cuit_n}"
    return f"name:{_normalize(nombre).upper()}"


class PadronTaxMatchCache:
    """Cache por request: un match de impuestos por proveedor/comprobante."""

    def __init__(self) -> None:
        self._matches: Dict[str, Tuple[List[int], float]] = {}

    def get(self, nombre: str, cuit: str) -> Tuple[List[int], float]:
        key = padron_tax_match_key(nombre, cuit)
        if key not in self._matches:
            self._matches[key] = match_padron_taxes(nombre, cuit)
        return self._matches[key]


def match_padron_taxes(nombre: str, cuit: str) -> Tuple[List[int], float]:
    """Devuelve (tax_ids, score). Score 100 si match por CUIT."""
    nombre_n = _normalize(nombre)
    cuit_n = _digits_only(cuit)

    if cuit_n:
        tax_ids = get_tax_padron_by_cuit().get(cuit_n)
        if tax_ids:
            return (list(tax_ids), 100.0)

    padron = get_tax_padron_cached()
    names = [(_normalize(r.get("name")), r) for r in padron if r.get("tax_ids")]
    choices = [n for n, _ in names]
    if not nombre_n or not choices:
        return ([], 0.0)

    best = rf_process.extractOne(nombre_n, choices, scorer=fuzz.WRatio)
    if not best or best[1] < 72.0:
        return ([], float(best[1]) if best else 0.0)
    idx = int(best[2])
    return (list(names[idx][1]["tax_ids"]), float(best[1]))


def apply_padron_taxes_to_row(
    row: Dict[str, Any],
    nombre: str,
    cuit: str,
    *,
    tax_match: Optional[Tuple[List[int], float]] = None,
    name_by_id: Optional[Dict[int, str]] = None,
    overwrite_iva: bool = False,
    overwrite_otros: bool = False,
) -> None:
    """
    Enriquece fila con impuestos del padrón nuevo si hay match.
    Guarda _padron_tax_ids y _padron_tax_id_primary para export CSV.
    """
    if tax_match is None:
        tax_ids, score = match_padron_taxes(nombre, cuit)
    else:
        tax_ids, score = tax_match
    if not tax_ids:
        return

    row["_padron_tax_match_score"] = score
    row["_padron_tax_ids"] = [str(i) for i in tax_ids]

    iva_ids, other_ids = split_iva_and_other_tax_ids(tax_ids)
    primary_iva = primary_iva_tax_id(iva_ids)
    if primary_iva is not None:
        row["_padron_tax_id_primary"] = str(primary_iva)

    if name_by_id is None:
        name_by_id = get_tax_name_by_id()

    iva_pct = _normalize(row.get("iva_pct"))
    if primary_iva is not None and (overwrite_iva or not iva_pct):
        suggested = iva_pct_from_tax_id(primary_iva)
        if suggested:
            row["iva_pct"] = suggested

    otros = _normalize(row.get("otros_impuestos"))
    if other_ids and (overwrite_otros or not otros):
        first_other = name_by_id.get(other_ids[0]) or ""
        if first_other:
            row["otros_impuestos"] = first_other

    if other_ids:
        row["_padron_other_tax_ids"] = [str(i) for i in other_ids]
