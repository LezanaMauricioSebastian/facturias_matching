"""Serialización del asiento Holistor: XLSX de «Importar asientos», CSV y vista previa."""

from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from openpyxl import Workbook

from facturia_matching.padron.holistor.holistor_asientos import (
    _MONEY_Q,
    AsientoLine,
    BuildResult,
    concepto_sin_parentesis,
    cuenta_cod_sin_rotulo,
    descripcion_cuenta,
    format_cuenta_cod_export,
    HOLISTOR_ASIENTO_COLUMNS,
    HOLISTOR_TIPOS,
    mes_nombre,
    parse_date,
    parse_money,
)


def holistor_asiento_filename(
    *,
    fecha: Optional[date] = None,
    fecha_s: Optional[str] = None,
    year_month: Optional[str] = None,
    meses: Optional[Sequence[str]] = None,
    ext: str = "xlsx",
) -> str:
    """Nombre de descarga: un mes → ``holistor_asiento_febrero.xlsx``; varios → ``holistor_asientos.xlsx``."""
    suffix = (ext or "xlsx").lstrip(".") or "xlsx"
    month_keys = [str(m).strip() for m in (meses or ()) if str(m).strip()]
    if len(month_keys) > 1:
        return f"holistor_asientos.{suffix}"
    if len(month_keys) == 1 and not year_month:
        year_month = month_keys[0]
    d = fecha
    if d is None and fecha_s:
        d = parse_date(fecha_s)
    if d is None and year_month:
        try:
            y, m = year_month.split("-", 1)
            d = date(int(y), int(m), 1)
        except ValueError:
            d = None
    mes = mes_nombre(d) if d else "asiento"
    return f"holistor_asiento_{mes}.{suffix}"


def _xlsx_money_cell(amount: Decimal) -> Optional[float]:
    """Holistor Validar: montos como número ≥ 0 (no string es-AR ni signos)."""
    n = amount.quantize(_MONEY_Q, rounding=ROUND_HALF_UP)
    if n == 0:
        return None
    return float(abs(n))


# Encabezados del ODS oficial (Orden/Leyenda con espacio final).
_HOLISTOR_XLSX_HEADERS: List[str] = [
    "Fecha",
    "Orden ",
    "Leyenda ",
    "Número Asiento",
    "Tipo Cód.",
    "Cuenta Cód.",
    "Debe",
    "Haber",
    "Fecha Alternativa",
    "CC Cód.",
    "Anticuación",
    "Unidades",
    "Concepto",
]


def _holistor_export_orden_y_numero(ln: AsientoLine) -> Tuple[int, int]:
    """Mapeo columnas Orden / Número Asiento para Holistor WEB.

    En CTB WEB la columna **Orden** es el n° de asiento dentro de la fecha
    (lo que en UI aparece como Orden 0001). Si mandamos 1..N por línea,
    Holistor crea N asientos de una línea (desbalanceados). Todas las líneas
    del resumen mensual comparten ``numero_asiento``; el orden de línea es el
    de las filas del archivo.
    """
    n = int(ln.numero_asiento or 1)
    return n, n


def asiento_line_from_dict(raw: Mapping[str, Any]) -> AsientoLine:
    """Reconstruye una línea desde ``as_dict()`` / JSON del preview.

    El link de descarga firma filas ya serializadas (fecha texto, montos es-AR,
    cuenta con puntos). Hay que volver a ``AsientoLine`` para exportar con
    ``lines_to_xlsx_bytes`` (fecha Excel, montos ≥ 0, cuenta sin puntos).
    """
    return AsientoLine(
        fecha=str(raw.get("Fecha") or raw.get("fecha") or "").strip(),
        orden=int(raw.get("Orden") or raw.get("orden") or 1),
        leyenda=str(raw.get("Leyenda") or raw.get("leyenda") or "").strip(),
        numero_asiento=int(
            raw.get("Número Asiento") or raw.get("numero_asiento") or raw.get("Orden") or 1
        ),
        tipo_cod=str(raw.get("Tipo Cód.") or raw.get("tipo_cod") or "HIVC").strip(),
        cuenta_cod=cuenta_cod_sin_rotulo(
            str(raw.get("Cuenta Cód.") or raw.get("cuenta_cod") or "")
        ),
        debe=parse_money(raw.get("Debe") if raw.get("Debe") not in (None, "") else 0),
        haber=parse_money(raw.get("Haber") if raw.get("Haber") not in (None, "") else 0),
        concepto=concepto_sin_parentesis(
            str(raw.get("Concepto") or raw.get("concepto") or ""),
            str(raw.get("Cuenta Cód.") or raw.get("cuenta_cod") or ""),
        ),
        fecha_alternativa=str(
            raw.get("Fecha Alternativa") or raw.get("fecha_alternativa") or ""
        ).strip(),
        cc_cod=str(raw.get("CC Cód.") or raw.get("cc_cod") or "").strip(),
        anticuacion=str(raw.get("Anticuación") or raw.get("anticuacion") or "").strip(),
        unidades=str(raw.get("Unidades") or raw.get("unidades") or "").strip(),
    )


def lines_from_export_dicts(rows: Sequence[Mapping[str, Any]]) -> List[AsientoLine]:
    out: List[AsientoLine] = []
    for raw in rows or ():
        if not isinstance(raw, Mapping):
            continue
        if not any(raw.get(col) not in (None, "") for col in HOLISTOR_ASIENTO_COLUMNS):
            continue
        out.append(asiento_line_from_dict(raw))
    return out


def lines_to_xlsx_bytes(lines: Sequence[AsientoLine]) -> bytes:
    """XLSX listo para Útiles → Importar → Asiento (Holistor acepta xls/xlsx, no ods).

    Fecha como date Excel ``DD/MM/YYYY``; Debe/Haber como float positivo
    (vacío si 0). Encabezados alineados al ODS oficial. Evita falsos
    «formato de fecha inválido» / «valor negativo» por strings es-AR.
    Cuenta sin puntos; Orden = Número Asiento = id de asiento (mismo en todas
    las líneas del mes).
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "Asientos"
    ws.append(_HOLISTOR_XLSX_HEADERS)
    for ln in lines:
        d = parse_date(ln.fecha) or ln.fecha
        debe = _xlsx_money_cell(ln.debe)
        haber = _xlsx_money_cell(ln.haber)
        orden_asiento, numero_asiento = _holistor_export_orden_y_numero(ln)
        row = [
            d,
            orden_asiento,
            ln.leyenda,
            numero_asiento,
            ln.tipo_cod,
            format_cuenta_cod_export(ln.cuenta_cod),
            debe,
            haber,
            ln.fecha_alternativa or None,
            ln.cc_cod or None,
            ln.anticuacion or None,
            ln.unidades or None,
            concepto_sin_parentesis(ln.concepto, ln.cuenta_cod) or None,
        ]
        ws.append(row)
        r = ws.max_row
        if isinstance(d, date):
            ws.cell(r, 1).number_format = "DD/MM/YYYY"
        # Cuenta como texto (máscara 9.9.9.99.999); evita coerción numérica.
        ws.cell(r, 6).number_format = "@"
        if debe is not None:
            ws.cell(r, 7).number_format = "#,##0.00"
        if haber is not None:
            ws.cell(r, 8).number_format = "#,##0.00"

    ws2 = wb.create_sheet("Tipos de asiento")
    for cod, nombre in HOLISTOR_TIPOS.items():
        ws2.append([cod, nombre])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def lines_to_csv_string(lines: Sequence[AsientoLine]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(HOLISTOR_ASIENTO_COLUMNS)
    for ln in lines:
        orden_asiento, numero_asiento = _holistor_export_orden_y_numero(ln)
        d = ln.as_dict()
        d["Orden"] = orden_asiento
        d["Número Asiento"] = numero_asiento
        d["Cuenta Cód."] = format_cuenta_cod_export(ln.cuenta_cod)
        d["Concepto"] = concepto_sin_parentesis(ln.concepto, ln.cuenta_cod)
        writer.writerow([d[c] for c in HOLISTOR_ASIENTO_COLUMNS])
    return buf.getvalue()


def line_para_chat(ln: AsientoLine) -> Dict[str, Any]:
    """Fila del preview. ``cuenta_nombre`` es para el chat; no es columna del Excel."""
    row = ln.as_dict()
    row["Cuenta Cód."] = cuenta_cod_sin_rotulo(ln.cuenta_cod)
    nombre = concepto_sin_parentesis(ln.concepto, ln.cuenta_cod) or descripcion_cuenta(
        ln.cuenta_cod
    )
    row["Concepto"] = nombre
    if nombre:
        row["cuenta_nombre"] = nombre
    return row


def apply_preview_number_format(
    payload: Dict[str, Any],
    fmt: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Reescribe Debe/Haber/totales del preview con el formato de la empresa.

    El XLSX no usa este payload: sigue exportando números. El JWT de descarga
    puede seguir firmando las filas en formato histórico; ``parse_money`` lee ambos.
    """
    from facturia_matching.domain.number_format import format_money, normalize_number_format

    cfg = normalize_number_format(fmt)
    out = dict(payload or {})
    lines = []
    for row in out.get("lines") or []:
        if not isinstance(row, dict):
            lines.append(row)
            continue
        item = dict(row)
        if item.get("Debe") not in (None, ""):
            item["Debe"] = format_money(item.get("Debe"), cfg)
        if item.get("Haber") not in (None, ""):
            item["Haber"] = format_money(item.get("Haber"), cfg)
        lines.append(item)
    out["lines"] = lines
    totals = dict(out.get("totals") or {})
    for key in ("debe", "haber", "diferencia"):
        if totals.get(key) not in (None, ""):
            totals[key] = format_money(totals.get(key), cfg)
    out["totals"] = totals
    out["number_format"] = cfg
    return out


def build_preview_payload(result: BuildResult) -> Dict[str, Any]:
    return {
        "ok": result.balanced and not any("descuadrado" in w.lower() for w in result.warnings),
        "balanced": result.balanced,
        "totals": result.totals,
        "warnings": result.warnings,
        "unclassified": result.unclassified,
        "lines": [line_para_chat(ln) for ln in result.lines],
        "columns": HOLISTOR_ASIENTO_COLUMNS,
    }
