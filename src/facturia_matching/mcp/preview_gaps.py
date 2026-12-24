"""Datos faltantes por comprobante y línea, según el destino."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Tuple

from facturia_matching.mcp.preview_catalog import _s, format_catalog_ref
from facturia_matching.mcp.preview_destinations import (
    DESTINATION_EXCEL,
    DESTINATION_HOLISTOR,
    DESTINATION_ODOO,
)


def _excel_concepto(row: dict) -> str:
    return _s(row, "__excel_concepto", "concepto", "invoice_line_ids/name")


def _header_gaps_odoo(first: dict, gaps: List[str]) -> Tuple[str, str]:
    partner_id = _s(first, "partner_id")
    doc = _s(first, "l10n_latam_document_number")
    date = _s(first, "invoice_date")
    journal_id = _s(first, "journal_id")
    if not partner_id:
        gaps.append("Sin proveedor Odoo (partner_id)")
    if not doc:
        gaps.append("Sin número de comprobante")
    if not date:
        gaps.append("Sin fecha")
    if not journal_id:
        gaps.append("Sin diario")
    return partner_id, journal_id


def _header_gaps_excel(first: dict, gaps: List[str]) -> Tuple[str, str]:
    partner_id = _s(
        first,
        "partner_id",
        "__excel_proveedor",
        "Nombre de Proveedor",
    )
    doc = _s(first, "l10n_latam_document_number")
    date = _s(first, "invoice_date")
    if not partner_id:
        gaps.append("Sin proveedor (padrón Excel)")
    if not doc:
        gaps.append("Sin número de comprobante")
    if not date:
        gaps.append("Sin fecha")
    return partner_id, ""


def _header_gaps_holistor(first: dict, gaps: List[str]) -> Tuple[str, str]:
    partner_id = _s(
        first,
        "partner_id",
        "__excel_proveedor",
        "Nombre de Proveedor",
    )
    doc = _s(first, "l10n_latam_document_number")
    date = _s(first, "invoice_date")
    if not partner_id:
        gaps.append("Sin proveedor")
    if not doc:
        gaps.append("Sin número de comprobante")
    if not date:
        gaps.append("Sin fecha")
    return partner_id, ""


def _line_gaps_for_destination(
    row: dict,
    *,
    destination: str,
    products: Mapping[str, str],
    accounts: Mapping[str, str],
) -> Tuple[Dict[str, Any], List[str]]:
    label = _s(row, "invoice_line_ids/name")
    product_id = _s(row, "invoice_line_ids/product_id", "__excel_producto")
    account_id = _s(row, "invoice_line_ids/account_id")
    concepto = _excel_concepto(row)
    product = format_catalog_ref(product_id, products) if product_id else None
    account = format_catalog_ref(account_id, accounts) if account_id else None
    qty = _s(row, "invoice_line_ids/quantity", "__fac_item_cantidad")
    price = _s(row, "invoice_line_ids/price_unit")
    iva_pct = _s(row, "iva_pct")
    line_gaps: List[str] = []

    if destination == DESTINATION_ODOO:
        # Producto se muestra; el alta no lo exige. Cuenta la cubre
        # validate_rows_for_import después de propagar la cabecera.
        pass
    elif destination == DESTINATION_EXCEL:
        if not concepto:
            line_gaps.append("sin concepto")
    elif destination == DESTINATION_HOLISTOR and not account_id:
        # Sin padrón no se frena: el asiento imputa el neto a Mercaderías.
        from facturia_matching.padron.holistor.holistor_asientos import default_mercaderia_cuenta

        account_id = default_mercaderia_cuenta()
        account = account_id

    line_out = {
        "etiqueta": label or "(sin etiqueta)",
        "producto": product,
        "producto_id": product_id or None,
        "concepto": concepto or None,
        "cuenta": account,
        "cuenta_id": account_id or None,
        "cantidad": qty or None,
        "precio_unitario": price or None,
        "iva_pct": iva_pct or None,
        "iva_monto": _s(row, "iva_monto") or None,
        "ok": not line_gaps,
    }
    return line_out, line_gaps
