"""Helpers de filas y etiquetas de catálogo para el preview MCP."""

from __future__ import annotations

from collections import OrderedDict
from typing import Any, Dict, List, Mapping, Optional


def _s(row: dict, *keys: str) -> str:
    for k in keys:
        v = row.get(k)
        if v is None:
            continue
        t = str(v).strip()
        if t:
            return t
    return ""


def _comp_idx(row: dict) -> int:
    raw = row.get("__comprobante_idx")
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


def _group_rows(rows: List[dict]) -> "OrderedDict[int, List[dict]]":
    groups: "OrderedDict[int, List[dict]]" = OrderedDict()
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        idx = _comp_idx(row)
        groups.setdefault(idx, []).append(row)
    return groups


def index_options(opts: Any) -> Dict[str, str]:
    """Map option id → name (same shape as UI combobox options)."""
    out: Dict[str, str] = {}
    if not isinstance(opts, list):
        return out
    for opt in opts:
        if isinstance(opt, dict) and opt.get("id") is not None:
            oid = str(opt["id"]).strip()
            if not oid:
                continue
            name = str(opt.get("name") or opt.get("label") or "").strip()
            out[oid] = name
        elif isinstance(opt, (str, int)):
            out[str(opt)] = str(opt)
    return out


def format_catalog_ref(raw: Any, id_to_name: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """UI-style label: ``Nombre (id)`` when the catalog has a name (see JS ``optionLabel``)."""
    key = str(raw or "").strip()
    if not key:
        return None
    name = ""
    if id_to_name:
        name = str(id_to_name.get(key) or "").strip()
    if name and name != key:
        return f"{name} ({key})"
    return key


def build_label_indexes(options: Optional[Mapping[str, Any]]) -> Dict[str, Dict[str, str]]:
    opts = options if isinstance(options, Mapping) else {}
    return {
        "proveedores": index_options(opts.get("proveedores")),
        "productos": index_options(opts.get("productos")),
        "cuentas": index_options(opts.get("cuentas")),
        "journals": index_options(opts.get("journals")),
        "document_types": index_options(opts.get("document_types")),
    }


def _display_date(raw: str) -> Optional[str]:
    if not raw:
        return None
    from facturia_matching.infra.normalization import normalize_date_ddmmyyyy

    shown = normalize_date_ddmmyyyy(raw)
    return shown or None


def _display_doc(raw: str) -> Optional[str]:
    if not raw:
        return None
    from facturia_matching.infra.normalization import normalize_comprobante_number

    shown = normalize_comprobante_number(raw)
    return shown or None
