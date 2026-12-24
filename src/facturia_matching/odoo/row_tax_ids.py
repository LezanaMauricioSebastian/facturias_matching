"""Ids de account.tax que corresponden a una fila (CSV e import)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from facturia_matching.odoo.tax_catalog import (
    _normalize,
    _padron_source_tax_name_by_id,
    _remap_legacy_padron_iva_tax_id,
    get_iva_tax_ids,
    get_tax_name_by_id,
    resolve_iva_tax_id_for_pct,
    resolve_tax_label_to_id,
)


def _otros_impuesto_keys_from_row(row: Dict[str, Any]) -> List[str]:
    keys: List[str] = []
    for k in sorted(row.keys()):
        if not isinstance(k, str):
            continue
        if k == "otros_impuestos" or (k.startswith("otros_impuestos_") and not k.endswith("_monto")):
            keys.append(k)
    return keys


def _parse_row_padron_tax_ids(row: Dict[str, Any]) -> List[int]:
    raw = row.get("_padron_tax_ids") or []
    out: List[int] = []
    for x in raw:
        try:
            out.append(int(x))
        except (TypeError, ValueError):
            pass
    return out


def tax_id_for_csv_export(row: Dict[str, Any]) -> str:
    """
    ID para invoice_line_ids/tax_id/.id: iva_pct (FacturIA) > padrón remapeado > vacío.
    """
    if not isinstance(row, dict):
        return ""

    iva_pct = _normalize(row.get("iva_pct"))
    if iva_pct:
        resolved = resolve_iva_tax_id_for_pct(iva_pct)
        if resolved is not None:
            return str(resolved)

    primary = _normalize(row.get("_padron_tax_id_primary"))
    if primary and primary.isdigit():
        remapped = _remap_legacy_padron_iva_tax_id(int(primary))
        if remapped is not None:
            return str(remapped)
        return primary

    return ""


def build_csv_additional_taxes(row: Dict[str, Any]) -> List[str]:
    """
    Impuestos adicionales para columnas invoice_line_ids/tax_ids del CSV.
    Prioriza IDs numéricos de Odoo (IIBB, percepciones); si no hay id, usa el nombre.
    """
    if not isinstance(row, dict):
        return []

    primary_s = tax_id_for_csv_export(row)
    try:
        primary_int = int(primary_s) if primary_s else None
    except ValueError:
        primary_int = None

    seen_ids: set = set()
    seen_labels: set = set()
    out: List[str] = []

    def _add(tid: Optional[int], label: str = "") -> None:
        if tid is not None:
            if tid == primary_int or tid in seen_ids:
                return
            seen_ids.add(tid)
            out.append(str(tid))
            return
        lab = _normalize(label)
        lab_k = lab.upper()
        if not lab or lab_k in seen_labels:
            return
        seen_labels.add(lab_k)
        out.append(lab)

    # 1) IDs no-IVA del padrón → nombre en perfil fuente → id en tenant activo
    iva_set = get_iva_tax_ids()
    active_names = get_tax_name_by_id()
    source_names = _padron_source_tax_name_by_id()
    for tid in _parse_row_padron_tax_ids(row):
        if tid in iva_set:
            continue
        if tid in active_names:
            _add(tid)
            continue
        label = source_names.get(tid) or active_names.get(tid) or ""
        remapped = resolve_tax_label_to_id(label) if label else None
        if remapped is not None:
            _add(remapped)

    # 2) otros_impuestos de la fila / FacturIA → id Odoo si existe
    for k in _otros_impuesto_keys_from_row(row):
        label = _normalize(row.get(k))
        if not label:
            continue
        tid = resolve_tax_label_to_id(label)
        _add(tid, label)

    return out


def build_csv_tax_ids_dot_id(row: Dict[str, Any]) -> str:
    """
    IDs de impuestos para Odoo en una sola celda (invoice_line_ids/tax_ids/.id).
    Ejemplo: "63,1" = IVA 21% + percepción IIBB CABA.
    Solo incluye IDs numéricos; etiquetas sin id en catálogo se omiten aquí.
    """
    if not isinstance(row, dict):
        return ""
    ids: List[str] = []
    seen: set = set()

    primary = tax_id_for_csv_export(row)
    if primary and primary.isdigit():
        seen.add(primary)
        ids.append(primary)

    additional = build_csv_additional_taxes(row)
    for t in additional:
        if t.isdigit() and t not in seen:
            seen.add(t)
            ids.append(t)

    return ",".join(ids)
