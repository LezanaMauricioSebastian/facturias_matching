"""Sugerencia de columnas con tilde lookup_suggest contra el Sheet de la integración."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence, Tuple

from facturia_matching.infra.config import PROCESS_SCHEMA, _mysql_table_ref, get_mysql_connection

logger = logging.getLogger(__name__)

INTEGRATIONS_TABLE = "company_google_sheets_integrations"
_CUIT_MATCH_COLS = {"cuit", "cuil", "dni", "documento"}

LookupKey = Tuple[int, str, str, str]
LookupIndex = Dict[LookupKey, Dict[str, Any]]


def resolved_return_column(col: Dict[str, Any]) -> str:
    """Retorno explícito, o la columna de match si la segunda viene vacía."""
    explicit = str(col.get("lookup_return_column") or "").strip()
    if explicit:
        return explicit
    return str(col.get("lookup_match_column") or "").strip()


def lookup_key(col: Dict[str, Any]) -> Optional[LookupKey]:
    """Clave del índice de la lista (haya o no tilde de sugerencia)."""
    integ = col.get("lookup_integration_id")
    sheet = str(col.get("lookup_sheet_title") or "").strip()
    match_col = str(col.get("lookup_match_column") or "").strip()
    return_col = resolved_return_column(col)
    if integ is None or not sheet or not match_col or not return_col:
        return None
    return (int(integ), sheet.casefold(), match_col.casefold(), return_col.casefold())


def suggest_enabled(col: Dict[str, Any]) -> bool:
    """Tilde de sugerencia.

    En concepto y categoría del caso Excel: tildado = IA, destildado = fuzzy.
    En el resto: tildado llena con el matching; destildado no autocompleta.
    """
    try:
        return int(col.get("lookup_suggest") or 0) != 0
    except (TypeError, ValueError):
        return False


def template_wants_concept_ai(template: Dict[str, Any]) -> bool:
    """Hay alguna columna de concepto o categoría con la tilde de IA."""
    for sheet in template.get("sheets") or []:
        for col in sheet.get("columns") or []:
            if suggest_enabled(col) and column_role(col) in ("concepto", "categoria"):
                return True
    return False


def concept_choice(
    col: Dict[str, Any],
    header_excel: Optional[Dict[str, Any]],
    line_excel: Optional[Dict[str, Any]],
) -> Tuple[bool, str]:
    """(aplica, valor) para concepto/categoría según la tilde.

    Tildado lee la sugerencia IA. Destildado lee el fuzzy. Si el fuzzy no
    vino en la fila, se usa el valor de matching ya calculado.
    """
    role = column_role(col)
    if role not in ("concepto", "categoria"):
        return False, ""
    ai = suggest_enabled(col)
    if role == "concepto":
        primary = "__excel_concepto_ai" if ai else "__excel_concepto_fuzzy"
        legacy = "__excel_concepto"
    else:
        primary = "__excel_categoria_ai" if ai else "__excel_categoria_fuzzy"
        legacy = "__excel_categoria"
    for source in (line_excel, header_excel):
        if not isinstance(source, dict):
            continue
        if primary in source:
            return True, str(source.get(primary) or "").strip()
        if not ai and legacy in source:
            return True, str(source.get(legacy) or "").strip()
    if ai:
        return True, ""
    return False, ""


def column_role(col: Dict[str, Any]) -> str:
    """Qué pieza del matching Excel llena esta columna, si corresponde."""
    parts = (
        col.get("header_label"),
        col.get("lookup_match_column"),
        col.get("lookup_return_column"),
        col.get("source_value"),
    )
    blob = " ".join(str(p or "") for p in parts).casefold()
    for src, dst in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u")):
        blob = blob.replace(src, dst)
    if "categoria" in blob:
        return "categoria"
    if "concepto" in blob:
        return "concepto"
    if "forma de pago" in blob or "formapago" in blob:
        return "forma_pago"
    if "proveedor" in blob or "razon social" in blob:
        return "proveedor"
    return ""


def pipeline_suggestion(
    col: Dict[str, Any],
    header_excel: Optional[Dict[str, Any]],
    line_excel: Optional[Dict[str, Any]],
) -> str:
    """Valor ya matcheado (proveedor / concepto / categoría / forma de pago)."""
    role = column_role(col)
    field = {
        "proveedor": "__excel_proveedor",
        "concepto": "__excel_concepto",
        "categoria": "__excel_categoria",
        "forma_pago": "__excel_forma_pago",
    }.get(role)
    if not field:
        return ""
    source = header_excel if role in ("proveedor", "forma_pago") else line_excel
    hit = _pipeline_hit(role, field, source)
    if hit:
        return hit
    if source is not header_excel:
        return _pipeline_hit(role, field, header_excel)
    return ""


def _pipeline_hit(role: str, field: str, source: Optional[Dict[str, Any]]) -> str:
    """Valor matcheado. Forma de pago con score 0 es el texto crudo (no está en el padrón)."""
    hit = str((source or {}).get(field) or "").strip()
    if not hit or role != "forma_pago":
        return hit
    if "__excel_forma_pago_score" not in (source or {}):
        return hit
    try:
        score = float((source or {}).get("__excel_forma_pago_score") or 0)
    except (TypeError, ValueError):
        score = 0.0
    if score <= 0:
        return ""
    return hit


def suggest_for(col: Dict[str, Any], raw_key: str, index: Optional[LookupIndex]) -> str:
    """Valor de la columna de retorno si el origen matchea. Vacío si no hay hit."""
    key = lookup_key(col)
    if key is None or not index:
        return ""
    table = index.get(key) or {}
    by_key = table.get("by_key") or {}
    norm = normalize_match_key(raw_key, str(col.get("lookup_match_column") or ""))
    if not norm:
        return ""
    return str(by_key.get(norm) or "")


def options_for(col: Dict[str, Any], index: Optional[LookupIndex]) -> List[str]:
    key = lookup_key(col)
    if key is None or not index:
        return []
    return list((index.get(key) or {}).get("options") or [])


def normalize_match_key(raw: Any, match_column: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    if str(match_column or "").strip().casefold() in _CUIT_MATCH_COLS:
        return "".join(ch for ch in s if ch.isdigit())
    return s.casefold()


def is_document_match_column(col: Dict[str, Any]) -> bool:
    """True si Coincidir con es CUIT / CUIL / DNI / documento."""
    return str(col.get("lookup_match_column") or "").strip().casefold() in _CUIT_MATCH_COLS


def invoice_document_id(fac: Optional[Dict[str, Any]]) -> str:
    """CUIT/documento del comprobante, no la razón social de la columna."""
    if not isinstance(fac, dict):
        return ""
    prov = fac.get("proveedor")
    if isinstance(prov, dict):
        cuit = str(prov.get("cuit") or "").strip()
        if cuit:
            return cuit
    return str(fac.get("cuit_proveedor") or fac.get("cuit") or "").strip()


def lookup_raw_key(
    col: Dict[str, Any],
    fac: Optional[Dict[str, Any]],
    raw: str,
) -> str:
    """Clave de lookup: CUIT de la factura si Coincidir con es documento."""
    if is_document_match_column(col):
        cuit = invoice_document_id(fac)
        if cuit:
            return cuit
    return str(raw or "")


def document_lookup_hit(
    col: Dict[str, Any],
    fac: Optional[Dict[str, Any]],
    index: Optional[LookupIndex],
) -> str:
    """Nombre de la lista si el CUIT de la factura está en el Sheet. Vacío si no."""
    if not is_document_match_column(col):
        return ""
    return str(suggest_for(col, invoice_document_id(fac), index) or "").strip()


def build_lookup_index(template: Dict[str, Any]) -> LookupIndex:
    """Lee las hojas de las integraciones marcadas en las columnas del template."""
    columns: List[Dict[str, Any]] = []
    for sheet in template.get("sheets") or []:
        columns.extend(sheet.get("columns") or [])
    wanted = [c for c in columns if lookup_key(c)]
    if not wanted:
        return {}
    integ_ids = {int(c["lookup_integration_id"]) for c in wanted}
    integrations = _load_integrations(integ_ids)
    index: LookupIndex = {}
    for col in wanted:
        key = lookup_key(col)
        if key is None or key in index:
            continue
        integ = integrations.get(key[0])
        if not integ:
            continue
        try:
            index[key] = _index_sheet(integ, col)
        except Exception as e:
            logger.warning(
                "lookup sheet failed integration=%s sheet=%s: %s",
                key[0],
                col.get("lookup_sheet_title"),
                e,
            )
            index[key] = {"by_key": {}, "options": []}
    return index


def integration_can_list(row: Dict[str, Any]) -> bool:
    """La lista es el spreadsheet guardado en la fila, no el id de la conexión.

    Reconectar el Sheet borra la fila y crea otra, pero el id viejo sigue
    teniendo el mismo spreadsheet_id. `deleted_at` no vacía el desplegable.
    `is_active = 0` sí: el cliente apagó esa fuente.
    """
    if not str(row.get("spreadsheet_id") or "").strip():
        return False
    if row.get("is_active") is not None and int(row.get("is_active") or 0) == 0:
        return False
    return True


def _load_integrations(ids: Sequence[int]) -> Dict[int, Dict[str, Any]]:
    if not ids:
        return {}
    table = _mysql_table_ref(PROCESS_SCHEMA, INTEGRATIONS_TABLE)
    placeholders = ", ".join(["%s"] * len(ids))
    conn = get_mysql_connection()
    try:
        cur = conn.cursor(dictionary=True)
        try:
            cur.execute(
                f"""
                SELECT id, company_id, spreadsheet_id, sheet_title, sheet_gid,
                       is_active, deleted_at
                FROM {table}
                WHERE id IN ({placeholders})
                """,
                tuple(int(i) for i in ids),
            )
            out: Dict[int, Dict[str, Any]] = {}
            for row in cur.fetchall() or []:
                if not integration_can_list(row):
                    continue
                out[int(row["id"])] = row
            return out
        finally:
            cur.close()
    finally:
        conn.close()


def _index_sheet(integ: Dict[str, Any], col: Dict[str, Any]) -> Dict[str, Any]:
    from facturia_matching.padron.excel.google_sheets import (
        list_spreadsheet_sheets,
        service_account_configured,
    )
    from facturia_matching.padron.excel.sheet_loader import fetch_sheet

    sid = str(integ.get("spreadsheet_id") or "").strip()
    if not sid:
        return {"by_key": {}, "options": []}
    title = str(col.get("lookup_sheet_title") or integ.get("sheet_title") or "").strip()
    gid = str(integ.get("sheet_gid") or "").strip()
    integ_title = str(integ.get("sheet_title") or "").strip()
    if service_account_configured() and title and (not gid or integ_title.casefold() != title.casefold()):
        meta = list_spreadsheet_sheets(sid)
        match = next(
            (s for s in meta.get("sheets") or [] if str(s.get("title") or "").casefold() == title.casefold()),
            None,
        )
        if match:
            gid = str(match.get("gid") or "")
    rows = fetch_sheet(spreadsheet_id=sid, gid=gid or None, force=False)
    match_name = _header_name(rows, str(col.get("lookup_match_column") or ""))
    return_name = _header_name(rows, resolved_return_column(col))
    match_label = str(col.get("lookup_match_column") or "")
    by_key: Dict[str, str] = {}
    options: List[str] = []
    seen_opt = set()
    if not match_name or not return_name:
        return {"by_key": by_key, "options": options}
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw_key = row.get(match_name)
        raw_val = str(row.get(return_name) or "").strip()
        norm = normalize_match_key(raw_key, match_label)
        if norm and raw_val and norm not in by_key:
            by_key[norm] = raw_val
        opt_key = raw_val.casefold()
        if raw_val and opt_key not in seen_opt:
            seen_opt.add(opt_key)
            options.append(raw_val)
    return {"by_key": by_key, "options": options}


def _header_name(rows: Sequence[Dict[str, Any]], wanted: str) -> str:
    target = str(wanted or "").strip().casefold()
    if not target or not rows:
        return ""
    for row in rows:
        if not isinstance(row, dict):
            continue
        for key in row.keys():
            if key is None:
                continue
            if str(key).strip().casefold() == target:
                return str(key)
        break
    return ""
