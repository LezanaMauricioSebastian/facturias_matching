"""Destinos del preview MCP (Odoo, CSV / planilla, Holistor): alias, opciones y paso siguiente."""

from __future__ import annotations

from typing import Any, Dict, Mapping, Optional, Tuple

DESTINATION_ODOO = "odoo"

DESTINATION_EXCEL = "excel"

DESTINATION_HOLISTOR = "holistor"

DESTINATIONS = (DESTINATION_ODOO, DESTINATION_EXCEL, DESTINATION_HOLISTOR)

_DEST_ALIASES = {
    "pepe": DESTINATION_EXCEL,
    "sheet": DESTINATION_EXCEL,
    "sheets": DESTINATION_EXCEL,
    "gastos": DESTINATION_EXCEL,
    "google": DESTINATION_EXCEL,
    "holistor": DESTINATION_HOLISTOR,
    "asiento": DESTINATION_HOLISTOR,
    "asientos": DESTINATION_HOLISTOR,
}


def normalize_destination(raw: Optional[str]) -> str:
    """Map user/tool input to odoo | excel | holistor (default odoo)."""
    v = (raw or DESTINATION_ODOO).strip().lower()
    v = _DEST_ALIASES.get(v, v)
    if v not in DESTINATIONS:
        raise ValueError(
            f"destination inválido: {raw!r}. Usá odoo, excel (pepe) o holistor."
        )
    return v


def destination_choices(
    *,
    process_number: Optional[str] = None,
    overview: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Menú de cierre. No asume Odoo ni Holistor. Con overview: tabla de datos y preguntá."""
    out: Dict[str, Any] = {
        "ok": True,
        "needs_destination": True,
        "message": (
            "Pegá summary.tabla_markdown (datos reales). Default: agrupado por mes "
            "(Enero 2026: filas con fecha/proveedor/tipo/neto/IVA/total; luego Febrero…). "
            "Si pide tabla/CSV plano: preview_invoice_match(..., vista=\"plano\"). "
            "PROHIBIDO reemplazar por un conteo por mes. "
            "Después preguntá el destino: borrador en Odoo, CSV, planilla u holistor. "
            "No asumas un destino. Si hay que reclasificar (ej. honorarios a otra "
            "cuenta), se hace después de elegir Holistor con assign_comprobante_cuenta."
        ),
        "next_step": (
            "Mostrá summary.tabla_markdown al contador (vista por mes por default). "
            "Si pide plano/CSV: preview_invoice_match(process_number=..., vista=\"plano\"). "
            "Preguntá el destino (odoo, csv, planilla u holistor). "
            "Con la elección, llamá preview_invoice_match(process_number=..., destination=...). "
            "Si ya dijo Holistor, igual mostrá la tabla antes de armar el asiento. "
            "Si ya dijo el destino en el pedido, usalo sin preguntar (pero sí mostrá la tabla)."
        ),
        "options": [
            {
                "id": "odoo",
                "label": "Borrador en Odoo",
                "destination": DESTINATION_ODOO,
                "tool": "import_odoo_draft",
            },
            {
                "id": "csv",
                "label": "CSV",
                "destination": DESTINATION_EXCEL,
                "tool": "export_csv",
            },
            {
                "id": "planilla",
                "label": "Planilla",
                "destination": DESTINATION_EXCEL,
                "tool": "append_gastos_sheet",
            },
            {
                "id": "holistor",
                "label": "Holistor",
                "destination": DESTINATION_HOLISTOR,
                "tool": "armar_asiento_holistor",
            },
        ],
    }
    pn = str(process_number or "").strip()
    if pn:
        out["process_number"] = pn
    if overview:
        out["summary"] = dict(overview)
        out["row_count"] = int(overview.get("comprobante_count") or 0)
        if overview.get("tabla_markdown"):
            out["tabla_markdown"] = overview.get("tabla_markdown")
    return out


def parse_destination_choice(raw: Optional[str]) -> Tuple[str, str]:
    """(destination, tool de cierre). Vacío pide el menú."""
    v = (raw or "").strip().lower()
    if not v:
        raise ValueError("ask")
    if v == "csv":
        return DESTINATION_EXCEL, "export_csv"
    if v in ("planilla",):
        return DESTINATION_EXCEL, "append_gastos_sheet"
    dest = normalize_destination(v)
    if dest == DESTINATION_ODOO:
        return dest, "import_odoo_draft"
    if dest == DESTINATION_HOLISTOR:
        return dest, "armar_asiento_holistor"
    if v in ("sheet", "sheets"):
        return dest, "append_gastos_sheet"
    return dest, "export_csv"


def next_step_after_confirm(destination: str) -> str:
    dest = normalize_destination(destination)
    if dest == DESTINATION_EXCEL:
        return (
            "Llamá export_csv(confirmation_token=...) y/o "
            "append_gastos_sheet(confirmation_token=...) para cerrar como en la UI Excel/Pepe."
        )
    if dest == DESTINATION_HOLISTOR:
        return (
            "Llamá armar_asiento_holistor(preview_id=...) "
            "para armar el Excel de Útiles → Importar → Asiento. "
            "Pasale el link como [Descargar Excel](<download_url>) "
            "(nunca la URL cruda); antes hablá de armar el asiento. "
            "No uses confirm_invoice_preview en Holistor."
        )
    return (
        "Llamá import_odoo_draft(confirmation_token=...). Solo crea borrador en Odoo."
    )
