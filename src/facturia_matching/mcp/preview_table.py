"""Tabla markdown del preview MCP (vista mes / plano) y formato de montos."""

from __future__ import annotations

from collections import OrderedDict
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from facturia_matching.mcp.preview_catalog import _display_date, _display_doc, _group_rows, _s

# Filas máximas de la tabla markdown en chat (el resto va en totales / nota).
PREVIEW_TABLE_MAX_ROWS = 40

VISTA_MES = "mes"

VISTA_PLANO = "plano"

VISTAS = (VISTA_MES, VISTA_PLANO)

_VISTA_ALIASES = {
    "month": VISTA_MES,
    "por_mes": VISTA_MES,
    "por-mes": VISTA_MES,
    "agrupado": VISTA_MES,
    "csv": VISTA_PLANO,
    "flat": VISTA_PLANO,
    "plana": VISTA_PLANO,
    "tabla": VISTA_PLANO,
    "table": VISTA_PLANO,
}


def normalize_vista(raw: Optional[str]) -> str:
    """Vista del preview: mes (default) | plano (estilo CSV)."""
    v = (raw or VISTA_MES).strip().lower()
    v = _VISTA_ALIASES.get(v, v)
    if v not in VISTAS:
        return VISTA_MES
    return v


def _parse_money(raw: Any) -> Optional[float]:
    text = str(raw or "").strip()
    if not text:
        return None
    cleaned = text.replace("$", "").replace(" ", "")
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _preview_number_format() -> dict:
    from facturia_matching.persistence.number_format_settings import (
        session_company_number_format,
    )

    return session_company_number_format()


def _fmt_money(raw: Any) -> str:
    from facturia_matching.core.number_format import format_amount

    num = _parse_money(raw)
    if num is None:
        text = str(raw or "").strip()
        return text or "—"
    return format_amount(num, _preview_number_format())


def _comprobante_cuenta(first: Mapping[str, Any]) -> str:
    return _s(
        first,  # type: ignore[arg-type]
        "cuenta_nombre",
        "cuenta_cod",
        "cuenta_contable",
        "invoice_line_ids/account_id",
        "account_id",
        "__excel_categoria",
    )


def _comprobante_tipo(first: Mapping[str, Any]) -> str:
    return _s(
        first,  # type: ignore[arg-type]
        "__doc_type_label",
        "tipo_comprobante",
        "tipo",
        "l10n_latam_document_type_id",
    )


def _overview_item(idx: int, group: List[dict]) -> Dict[str, Any]:
    first = group[0] if group else {}
    return {
        "comprobante_idx": idx,
        "numero": _display_doc(_s(first, "l10n_latam_document_number")),
        "fecha": _display_date(_s(first, "invoice_date")),
        "proveedor": (
            _s(
                first,
                "partner_id",
                "__excel_proveedor",
                "Nombre de Proveedor",
            )
            or None
        ),
        "cuit": _s(first, "CUIT", "cuit", "cuit_proveedor", "vat") or None,
        "tipo": _comprobante_tipo(first) or None,
        "neto": _s(first, "__fac_subtotal", "subtotal") or None,
        "iva": _s(first, "__fac_iva_monto", "iva", "iva_monto") or None,
        "total_fac": _s(first, "__fac_total", "total") or None,
        "cuenta": _comprobante_cuenta(first) or None,
    }


_MONTH_NAMES_ES = (
    "",
    "Enero",
    "Febrero",
    "Marzo",
    "Abril",
    "Mayo",
    "Junio",
    "Julio",
    "Agosto",
    "Septiembre",
    "Octubre",
    "Noviembre",
    "Diciembre",
)


def _year_month_from_fecha(fecha: Optional[str]) -> Optional[str]:
    """Devuelve YYYY-MM desde DD/MM/YYYY o YYYY-MM-DD."""
    text = str(fecha or "").strip()
    if not text:
        return None
    if "/" in text:
        parts = text.split("/")
        if len(parts) == 3 and len(parts[2]) == 4:
            try:
                month = int(parts[1])
                year = int(parts[2])
            except ValueError:
                return None
            if 1 <= month <= 12:
                return f"{year:04d}-{month:02d}"
        return None
    iso = text[:10]
    if len(iso) >= 7 and iso[4] == "-" and iso[7] == "-":
        return iso[:7]
    if len(iso) == 7 and iso[4] == "-":
        return iso
    return None


def _month_label_es(year_month: str) -> str:
    parts = str(year_month or "").split("-")
    if len(parts) != 2:
        return str(year_month or "Sin fecha")
    try:
        year, month = int(parts[0]), int(parts[1])
    except ValueError:
        return str(year_month)
    if 1 <= month <= 12:
        return f"{_MONTH_NAMES_ES[month]} {year}"
    return str(year_month)


def _sum_money_fields(items: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    neto_sum = 0.0
    iva_sum = 0.0
    total_sum = 0.0
    for item in items:
        n = _parse_money(item.get("neto") if "neto" in item else item.get("subtotal_fac"))
        i = _parse_money(item.get("iva") if "iva" in item else item.get("iva_monto_fac"))
        t = _parse_money(item.get("total_fac") or item.get("total"))
        if n is not None:
            neto_sum += n
        if i is not None:
            iva_sum += i
        if t is not None:
            total_sum += t
    return {
        "neto": _fmt_money(neto_sum),
        "iva": _fmt_money(iva_sum),
        "total": _fmt_money(total_sum),
        "comprobantes": len(items),
    }


def _markdown_row(item: Mapping[str, Any]) -> str:
    cuenta = item.get("cuenta")
    if not cuenta and isinstance(item.get("lineas"), list) and item["lineas"]:
        first_line = item["lineas"][0]
        if isinstance(first_line, dict):
            cuenta = first_line.get("cuenta") or first_line.get("cuenta_id")
    return (
        "| {idx} | {fecha} | {prov} | {tipo} | {neto} | {iva} | {total} | {cuenta} |".format(
            idx=item.get("comprobante_idx", ""),
            fecha=item.get("fecha") or "—",
            prov=(str(item.get("proveedor") or "—").replace("|", "/"))[:40],
            tipo=(str(item.get("tipo") or "—").replace("|", "/"))[:18],
            neto=_fmt_money(item.get("neto") if "neto" in item else item.get("subtotal_fac")),
            iva=_fmt_money(item.get("iva") if "iva" in item else item.get("iva_monto_fac")),
            total=_fmt_money(item.get("total_fac") or item.get("total")),
            cuenta=(str(cuenta or "—").replace("|", "/"))[:28],
        )
    )


def group_comprobantes_por_mes(
    items: Sequence[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    """Agrupa comprobantes por mes (orden cronológico) con filas reales."""
    buckets: "OrderedDict[str, List[Mapping[str, Any]]]" = OrderedDict()
    sin_fecha: List[Mapping[str, Any]] = []
    for item in items:
        ym = _year_month_from_fecha(
            item.get("fecha") if isinstance(item.get("fecha"), str) else None
        )
        if not ym:
            sin_fecha.append(item)
            continue
        buckets.setdefault(ym, []).append(item)
    ordered = sorted(buckets.items(), key=lambda kv: kv[0])
    out: List[Dict[str, Any]] = []
    for ym, rows in ordered:
        out.append(
            {
                "mes": _month_label_es(ym),
                "year_month": ym,
                "comprobantes": list(rows),
                "totales": _sum_money_fields(rows),
            }
        )
    if sin_fecha:
        out.append(
            {
                "mes": "Sin fecha",
                "year_month": None,
                "comprobantes": list(sin_fecha),
                "totales": _sum_money_fields(sin_fecha),
            }
        )
    return out


def _tabla_plano(
    items: Sequence[Mapping[str, Any]],
    *,
    cap: int,
) -> Tuple[str, int, int]:
    header = (
        "| # | Fecha | Proveedor | Tipo | Neto | IVA | Total | Cuenta |\n"
        "|---|-------|-----------|------|------|-----|-------|--------|"
    )
    shown_items = list(items)[:cap]
    omitted = max(0, len(items) - len(shown_items))
    lines = [header]
    for item in shown_items:
        lines.append(_markdown_row(item))
    return "\n".join(lines), len(shown_items), omitted


def _tabla_por_mes(
    items: Sequence[Mapping[str, Any]],
    *,
    cap: int,
) -> Tuple[str, int, int, List[Dict[str, Any]]]:
    meses = group_comprobantes_por_mes(items)
    header = (
        "| # | Fecha | Proveedor | Tipo | Neto | IVA | Total | Cuenta |\n"
        "|---|-------|-----------|------|------|-----|-------|--------|"
    )
    lines: List[str] = []
    shown = 0
    omitted = 0
    meses_vista: List[Dict[str, Any]] = []
    for block in meses:
        rows = list(block.get("comprobantes") or [])
        remaining = cap - shown
        if remaining <= 0:
            omitted += len(rows)
            meses_vista.append(
                {
                    "mes": block["mes"],
                    "year_month": block.get("year_month"),
                    "comprobantes": [],
                    "totales": block["totales"],
                    "filas_mostradas": 0,
                    "filas_omitidas": len(rows),
                }
            )
            continue
        visible = rows[:remaining]
        hidden = rows[remaining:]
        omitted += len(hidden)
        shown += len(visible)
        lines.append(
            f"### {block['mes']} ({block['totales']['comprobantes']} comprobantes)"
        )
        lines.append(header)
        for item in visible:
            lines.append(_markdown_row(item))
        tot = block["totales"]
        lines.append(
            f"*Totales {block['mes']}: neto {tot['neto']} · IVA {tot['iva']} · "
            f"total {tot['total']}*"
        )
        if hidden:
            lines.append(
                f"_… y {len(hidden)} comprobantes más en {block['mes']} "
                f"(ver totales del mes)._"
            )
        lines.append("")
        meses_vista.append(
            {
                "mes": block["mes"],
                "year_month": block.get("year_month"),
                "comprobantes": list(visible),
                "totales": block["totales"],
                "filas_mostradas": len(visible),
                "filas_omitidas": len(hidden),
            }
        )
    return "\n".join(lines).strip(), shown, omitted, meses_vista


def build_comprobantes_tabla(
    items: List[Mapping[str, Any]],
    *,
    max_rows: int = PREVIEW_TABLE_MAX_ROWS,
    vista: Optional[str] = None,
) -> Dict[str, Any]:
    """Tabla markdown de datos reales. vista=mes (default) o plano (estilo CSV)."""
    mode = normalize_vista(vista)
    cap = max(1, int(max_rows or PREVIEW_TABLE_MAX_ROWS))
    meses = group_comprobantes_por_mes(items)
    if mode == VISTA_PLANO:
        md, shown, omitted = _tabla_plano(items, cap=cap)
        meses_vista = [
            {
                "mes": m["mes"],
                "year_month": m.get("year_month"),
                "comprobantes": list(m.get("comprobantes") or []),
                "totales": m["totales"],
                "filas_mostradas": len(m.get("comprobantes") or []),
                "filas_omitidas": 0,
            }
            for m in meses
        ]
        note = (
            "Mostrá summary.tabla_markdown: tabla plana estilo CSV de todos los "
            "comprobantes (fecha, proveedor, tipo, neto, IVA, total, cuenta). "
            "PROHIBIDO reemplazarla por un conteo por mes. "
            "Si el contador prefiere ver por mes, volvé a llamar "
            "preview_invoice_match(..., vista=\"mes\")."
        )
    else:
        md, shown, omitted, meses_vista = _tabla_por_mes(items, cap=cap)
        note = (
            "Mostrá summary.tabla_markdown: secciones por mes con filas reales "
            "(fecha, proveedor, tipo, neto, IVA, total, cuenta). "
            "PROHIBIDO mostrar solo un conteo por mes. "
            "Si pide tabla/CSV plano, volvé a llamar "
            "preview_invoice_match(..., vista=\"plano\")."
        )
    if omitted:
        note = (
            f"{note} Hay {shown} filas visibles y {omitted} más "
            "(totales por mes / globales abajo)."
        )
    globales = _sum_money_fields(items)
    return {
        "vista": mode,
        "tabla_markdown": md,
        "filas_mostradas": shown,
        "filas_omitidas": omitted,
        "totales": globales,
        "meses": meses_vista,
        "por_mes": [
            {
                "mes": m["mes"],
                "year_month": m.get("year_month"),
                "comprobantes": int((m.get("totales") or {}).get("comprobantes") or 0),
                "neto": (m.get("totales") or {}).get("neto"),
                "iva": (m.get("totales") or {}).get("iva"),
                "total": (m.get("totales") or {}).get("total"),
            }
            for m in meses
        ],
        "vistas_disponibles": [
            {
                "id": VISTA_MES,
                "label": "Por mes (default)",
                "param": 'vista="mes"',
            },
            {
                "id": VISTA_PLANO,
                "label": "Plano estilo CSV",
                "param": 'vista="plano"',
            },
        ],
        "mostrar": note,
    }


def browse_process_overview(
    rows: List[dict],
    *,
    process_number: str,
    vista: Optional[str] = None,
) -> Dict[str, Any]:
    """Previsualización real de comprobantes (sin gaps ni destino) antes del cierre."""
    items: List[Dict[str, Any]] = []
    for idx, group in _group_rows(rows).items():
        items.append(_overview_item(idx, group))
    table = build_comprobantes_tabla(items, vista=vista)
    return {
        "process_number": str(process_number),
        "vista": table["vista"],
        "comprobante_count": len(items),
        "comprobantes": items,
        "tabla_markdown": table["tabla_markdown"],
        "filas_mostradas": table["filas_mostradas"],
        "filas_omitidas": table["filas_omitidas"],
        "totales": table["totales"],
        "meses": table["meses"],
        "por_mes": table["por_mes"],
        "vistas_disponibles": table["vistas_disponibles"],
        "mostrar": table["mostrar"],
    }
