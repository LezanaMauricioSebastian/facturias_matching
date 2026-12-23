"""Memoria de columnas de plantilla Excel desde process_conversions.

FacturIA guarda la preview confirmada como
``[{"name","columns","rows"}]`` (no el formato Odoo). Al reabrir otro
proceso con la misma plantilla, reusa forma de pago (y similares) por
**producto/concepto** — no solo por proveedor ni por la etiqueta cruda.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from rapidfuzz import fuzz

from facturia_matching.infra.config import PROCESS_SCHEMA, _mysql_table_ref, get_mysql_connection
from facturia_matching.infra.normalization import normalize

logger = logging.getLogger(__name__)

DEFAULT_LIMIT = 80

# column_header_norm → concept_key → value
SheetMemoryIndex = Dict[str, Dict[str, str]]

_cache_lock = threading.Lock()
# FacturIA escribe process_conversions sin pasar por nuestro save → TTL corto.
_CACHE: Dict[Tuple[int, int], Tuple[float, SheetMemoryIndex]] = {}
_CACHE_TTL_SEC = 45.0

_CONCEPT_ALIASES = (
    "descripcion linea 1",
    "descripcion",
    "descripción linea 1",
    "descripción",
    "concepto",
    "producto",
)
_FORMA_ALIASES = (
    "forma de pago",
    "formadepago",
    "forma pago",
)
_PROVEEDOR_ALIASES = (
    "razon social",
    "razón social",
    "proveedor",
)


def _header_key(raw: Any) -> str:
    s = normalize(str(raw or "")).casefold()
    for src, dst in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u")):
        s = s.replace(src, dst)
    return " ".join(s.split())


def _concept_key(raw: Any) -> str:
    return normalize(str(raw or "")).upper()


def _col_role(header: str) -> str:
    h = _header_key(header)
    compact = h.replace(" ", "")
    if h in _FORMA_ALIASES or compact in _FORMA_ALIASES:
        return "forma_pago"
    if h in _CONCEPT_ALIASES or any(a in h for a in ("descripcion", "concepto", "producto")):
        return "concepto"
    if h in _PROVEEDOR_ALIASES or "razon social" in h or h == "proveedor":
        return "proveedor"
    return ""


def parse_sheet_converted_data(raw: Any) -> List[Dict[str, Any]]:
    """Filas {concepto, forma_pago, proveedor, ...} desde converted_data FacturIA."""
    if raw is None:
        return []
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8")
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return []
    else:
        data = raw
    sheets: List[Any]
    if isinstance(data, list):
        sheets = data
    elif isinstance(data, dict):
        # Formato Odoo matching-ui: no aporta columnas de plantilla Excel.
        if data.get("format") == "odoo_matching_ui":
            return []
        sheets = data.get("sheets") or []
        if not sheets and data.get("columns") and data.get("rows") is not None:
            sheets = [data]
    else:
        return []
    out: List[Dict[str, Any]] = []
    for sheet in sheets:
        if not isinstance(sheet, dict):
            continue
        columns = [str(c or "") for c in (sheet.get("columns") or [])]
        if not columns:
            continue
        roles = [_col_role(c) for c in columns]
        for row in sheet.get("rows") or []:
            if not isinstance(row, (list, tuple)):
                continue
            rec: Dict[str, str] = {}
            for i, role in enumerate(roles):
                if not role or i >= len(row):
                    continue
                val = str(row[i] or "").strip()
                if val:
                    rec[role] = val
            if rec.get("concepto") or rec.get("forma_pago"):
                out.append(rec)
    return out


def build_sheet_memory_index(row_dicts: Sequence[Dict[str, Any]]) -> SheetMemoryIndex:
    """Índice columna → concepto → valor. Primera aparición gana (más reciente primero)."""
    index: SheetMemoryIndex = {}
    for rec in row_dicts or []:
        if not isinstance(rec, dict):
            continue
        concept = _concept_key(rec.get("concepto"))
        if not concept:
            continue
        for field, value in rec.items():
            if field in ("concepto", "proveedor"):
                continue
            text = str(value or "").strip()
            if not text:
                continue
            bucket = index.setdefault(field, {})
            if concept not in bucket:
                bucket[concept] = text
            prov = _concept_key(rec.get("proveedor"))
            if prov:
                compound = f"{prov}||{concept}"
                if compound not in bucket:
                    bucket[compound] = text
    return index


def lookup_sheet_memory(
    index: SheetMemoryIndex,
    *,
    field: str,
    concepto: str = "",
    proveedor: str = "",
    descripciones: Optional[Sequence[str]] = None,
    allowed: Optional[Sequence[str]] = None,
    min_score: float = 88.0,
) -> str:
    """Valor aprendido para ``field`` (p. ej. forma_pago) según producto/concepto."""
    bucket = index.get(field) or {}
    if not bucket:
        return ""
    from facturia_matching.padron.excel.concept_ai import _resolve_from_list

    def _accept(raw: str) -> str:
        text = str(raw or "").strip()
        if not text:
            return ""
        if allowed:
            return _resolve_from_list(text, list(allowed)) or ""
        return text

    candidates: List[str] = []
    concept = _concept_key(concepto)
    prov = _concept_key(proveedor)
    if prov and concept:
        candidates.append(f"{prov}||{concept}")
    if concept:
        candidates.append(concept)
    for desc in descripciones or []:
        key = _concept_key(desc)
        if key and key not in candidates:
            candidates.append(key)

    # CT 130→143: OCR dice «Pan Frances…» y el concepto aprendido es «Panificados».
    # Si ese proveedor solo tiene un concepto en memoria, usarlo como clave.
    if prov:
        prov_concepts = sorted(
            {
                key.split("||", 1)[1]
                for key in bucket
                if key.startswith(f"{prov}||") and "||" in key
            }
        )
        if len(prov_concepts) == 1 and prov_concepts[0] not in candidates:
            candidates.append(f"{prov}||{prov_concepts[0]}")
            candidates.append(prov_concepts[0])

    for key in candidates:
        hit = _accept(bucket.get(key) or "")
        if hit:
            return hit

    # Fuzzy: tipografía / plural del concepto; no «Pan Frances»≈«Panificados».
    queries = [c for c in candidates if "||" not in c and c]
    best_val = ""
    best_score = 0.0
    for key, value in bucket.items():
        if "||" in key:
            key = key.split("||", 1)[-1]
        for q in queries:
            if not q or len(q) < 3:
                continue
            score = float(fuzz.token_set_ratio(q, key))
            if score >= min_score and score > best_score:
                accepted = _accept(value)
                if accepted:
                    best_score = score
                    best_val = accepted
    return best_val


def fetch_sheet_memory_index(
    company_id: int,
    template_id: int,
    *,
    limit: int = DEFAULT_LIMIT,
    force: bool = False,
) -> SheetMemoryIndex:
    """Carga índice cacheado desde process_conversions de esa plantilla."""
    cid = int(company_id)
    tid = int(template_id)
    if cid <= 0 or tid <= 0:
        return {}
    cache_key = (cid, tid)
    now = time.time()
    if not force:
        with _cache_lock:
            cached = _CACHE.get(cache_key)
            if cached is not None and (now - cached[0]) < _CACHE_TTL_SEC:
                return {k: dict(v) for k, v in cached[1].items()}
    rows: List[Dict[str, Any]] = []
    try:
        conv_ref = _mysql_table_ref(PROCESS_SCHEMA, "process_conversions")
        process_ref = _mysql_table_ref(PROCESS_SCHEMA, "process")
        lim = max(1, min(int(limit or DEFAULT_LIMIT), 200))
        conn = get_mysql_connection()
        try:
            cur = conn.cursor(dictionary=True)
            try:
                cur.execute(
                    f"""
                    SELECT pc.converted_data
                    FROM {conv_ref} pc
                    INNER JOIN {process_ref} p ON p.id = pc.process_id
                    WHERE pc.company_id = %s
                      AND pc.template_id = %s
                      AND p.deleted_at IS NULL
                    ORDER BY pc.updated_at DESC, pc.id DESC
                    LIMIT %s
                    """,
                    (cid, tid, lim),
                )
                for row in cur.fetchall() or []:
                    rows.extend(parse_sheet_converted_data(row.get("converted_data")))
            finally:
                cur.close()
        finally:
            conn.close()
    except Exception as e:
        logger.warning(
            "template_sheet_memory: no se pudo leer company_id=%s template_id=%s: %s",
            cid,
            tid,
            e,
        )
        return {}
    index = build_sheet_memory_index(rows)
    with _cache_lock:
        _CACHE[cache_key] = (now, {k: dict(v) for k, v in index.items()})
    return {k: dict(v) for k, v in index.items()}


def invalidate_sheet_memory_cache(
    company_id: Optional[int] = None,
    template_id: Optional[int] = None,
) -> None:
    with _cache_lock:
        if company_id is None and template_id is None:
            _CACHE.clear()
            return
        drop = [
            key
            for key in _CACHE
            if (company_id is None or key[0] == int(company_id))
            and (template_id is None or key[1] == int(template_id))
        ]
        for key in drop:
            _CACHE.pop(key, None)
