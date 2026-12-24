"""Otros impuestos en el preview MCP: etiquetas, slots de monto y normalización para Odoo."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional, Tuple

_MONTO_SLOT_RE = re.compile(r"^otros_impuestos_(\d+)_monto$")


def _otros_snapshot(group: List[dict]) -> Tuple[List[Dict[str, Any]], List[str]]:
    from facturia_matching.domain.amounts import (
        missing_fac_otros_assignments,
        otros_impuesto_label_key,
        otros_impuesto_monto_key,
    )

    items: List[Dict[str, Any]] = []
    rows = [r for r in group if isinstance(r, dict)]
    for row in rows:
        for n in range(1, 21):
            lab = str(row.get(otros_impuesto_label_key(n)) or "").strip()
            monto = str(row.get(otros_impuesto_monto_key(n)) or "").strip()
            if not lab and not monto:
                continue
            items.append({"slot": n, "impuesto": lab or None, "monto": monto or None})
    return items, missing_fac_otros_assignments(rows)


def otros_names_from_options(options: Optional[Mapping[str, Any]]) -> List[str]:
    """Nombres del catálogo Otros impuestos (`GET /api/options`)."""
    raw = options.get("otros_impuestos_options") if isinstance(options, Mapping) else None
    names: List[str] = []
    if not isinstance(raw, list):
        return names
    for item in raw:
        if isinstance(item, str):
            name = item.strip()
        elif isinstance(item, dict):
            name = str(item.get("name") or item.get("id") or "").strip()
        else:
            name = ""
        if name:
            names.append(name)
    return names


def otros_candidates(catalog: List[str], query: str = "", limit: int = 30) -> List[str]:
    """Nombres del desplegable que contienen todas las palabras de query."""
    names = [str(name).strip() for name in catalog if str(name or "").strip()]
    cap = max(1, int(limit or 30))
    tokens = [part for part in str(query or "").casefold().split() if part]
    if not tokens:
        return names[:cap]
    hits = [name for name in names if all(token in name.casefold() for token in tokens)]
    return hits[:cap]


def canonical_otros_label(raw: str, catalog: List[str]) -> Optional[str]:
    want = str(raw or "").strip()
    if not want:
        return None
    for name in catalog:
        if str(name).strip().casefold() == want.casefold():
            return str(name).strip()
    return None


def _slot_from_monto_key(raw: Any) -> Optional[int]:
    key = str(raw or "").strip()
    if key == "otros_impuestos_monto":
        return 1
    match = _MONTO_SLOT_RE.match(key)
    return int(match.group(1)) if match else None


def _row_with_monto(group: List[dict], slot: int) -> Optional[dict]:
    from facturia_matching.domain.amounts import otros_impuesto_monto_key

    key = otros_impuesto_monto_key(slot)
    for row in group:
        if isinstance(row, dict) and str(row.get(key) or "").strip():
            return row
    if group and isinstance(group[0], dict):
        return group[0]
    return None


def otros_slot_for_label(
    group: List[dict],
    line: int,
    label: str,
) -> Tuple[Optional[dict], Optional[int], Optional[str]]:
    """Fila + slot cuyo monto FacturIA cubre este label. Error si no corresponde."""
    from facturia_matching.domain.amounts import (
        FAC_AMOUNT_LABELS,
        amount_key_for_odoo_label,
        missing_fac_otros_assignments,
        parse_amount,
    )

    want = amount_key_for_odoo_label(label)
    if not want:
        return (
            None,
            None,
            "Ese nombre no cubre IIBB, percepción IVA ni impuesto interno.",
        )
    if line < 1 or line > len(group):
        return None, None, f"line fuera de rango (1..{len(group)})"
    missing = set(missing_fac_otros_assignments(group))
    first = group[0] if group else {}
    percs = first.get("__fac_percepciones") if isinstance(first, dict) else None
    if not isinstance(percs, list) or not percs:
        return None, None, "Esta factura no trae percepciones FacturIA para asignar."
    target = group[line - 1]
    found_other_line = False
    for perc in percs:
        if not isinstance(perc, dict):
            continue
        monto = parse_amount(perc.get("monto"))
        if monto is None or monto <= 0:
            continue
        key = str(perc.get("amount_key") or "")
        human = FAC_AMOUNT_LABELS.get(key, key)
        if key != want or human not in missing:
            continue
        slot = _slot_from_monto_key(perc.get("ui_monto_key"))
        if not slot:
            continue
        holder = _row_with_monto(group, slot)
        if holder is not target:
            found_other_line = True
            continue
        return target, slot, None
    if found_other_line:
        return None, None, "El monto de ese impuesto está en otra línea. Pasá ese line."
    return None, None, "No hay un monto FacturIA pendiente para ese impuesto."


def normalize_rows_for_odoo_import(rows: List[dict]) -> List[dict]:
    """Misma normalización que la UI antes de importar: fecha DD/MM/YYYY y número AFIP."""
    from facturia_matching.infra.normalization import (
        normalize_comprobante_number,
        normalize_date_ddmmyyyy,
    )

    out: List[dict] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        cur = dict(row)
        for key in ("invoice_date", "invoice_date_due"):
            raw = cur.get(key)
            if raw is None or not str(raw).strip():
                continue
            cur[key] = normalize_date_ddmmyyyy(raw)
        doc = cur.get("l10n_latam_document_number")
        if doc is not None and str(doc).strip():
            cur["l10n_latam_document_number"] = normalize_comprobante_number(doc)
        out.append(cur)
    return out
