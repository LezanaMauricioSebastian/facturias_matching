"""Match de una factura contra el padrón Excel/Sheets.

No usa perfil Odoo: el padrón es el spreadsheet de la empresa.
"""

from __future__ import annotations

from typing import Any, Dict, List, Protocol


class InvoiceInputLike(Protocol):
    """Campos que hoy manda ``InvoiceInput`` (route_padron_facturas)."""

    mes: str
    sucursal: str
    proveedor: str
    cuit: str
    lineas: List[str]
    unidades_medida: List[str]
    forma_pago: str
    estado_deuda: str
    tipo_comprobante: str
    fecha: str
    fecha_pago: str
    mes_pago: str
    monto: str
    observacion: str
    company_id: int


def match_excel_invoice(inv: InvoiceInputLike, *, force_refresh: bool = True) -> Dict[str, Any]:
    """Mismo dict que devolvía ``route_padron_facturas._match_invoice``."""
    from facturia_matching.padron.excel.catalog_excel import load_padron
    from facturia_matching.padron.excel.excel import (
        match_forma_pago,
        match_one,
        match_producto,
        match_proveedor_excel,
    )

    padron = load_padron(inv.company_id, force=force_refresh)
    prov_hit = (
        match_proveedor_excel(inv.proveedor, inv.cuit, padron["proveedores"])
        if (inv.proveedor or inv.cuit)
        else None
    )

    best_concepto = None
    best_concepto_score = 0.0
    best_producto = None
    line_matches = []
    conceptos = padron.get("conceptos") or []
    productos = padron.get("productos") or []
    cat_map = padron.get("categoria_map") or {}

    for i, line in enumerate(inv.lineas):
        um = inv.unidades_medida[i] if i < len(inv.unidades_medida) else ""
        lm: Dict[str, Any] = {"query": line, "unidad_medida_factura": um}
        conc = match_one(line, conceptos) if line.strip() else None
        if conc:
            lm["concepto"] = conc[0]
            lm["concepto_score"] = conc[1]
            lm["categoria"] = cat_map.get(conc[0], "")
            if conc[1] > best_concepto_score:
                best_concepto = conc[0]
                best_concepto_score = conc[1]
        prod = match_producto(line, um, productos) if line.strip() else None
        if prod:
            lm["producto"] = prod
            if best_producto is None or prod["score"] > best_producto["score"]:
                best_producto = prod
        line_matches.append(lm)

    fp_hit = match_forma_pago(inv.forma_pago, padron["formas_pago"]) if inv.forma_pago else None
    categoria = cat_map.get(best_concepto, "") if best_concepto else ""

    return {
        "mes": inv.mes,
        "sucursal": inv.sucursal,
        "proveedor": inv.proveedor,
        "cuit": inv.cuit,
        "proveedor_match": (prov_hit or {}).get("match", ""),
        "proveedor_razon_social": (prov_hit or {}).get("razon_social", ""),
        "proveedor_nombre_fantasia": (prov_hit or {}).get("nombre_fantasia", ""),
        "proveedor_cuit": (prov_hit or {}).get("cuit", ""),
        "proveedor_score": (prov_hit or {}).get("score", 0.0),
        "concepto": best_concepto or "",
        "concepto_score": best_concepto_score,
        "categoria": categoria,
        "producto": (best_producto or {}).get("match", ""),
        "producto_score": (best_producto or {}).get("score", 0.0),
        "unidad_medida": (best_producto or {}).get("unidad_medida", ""),
        "um_match": (best_producto or {}).get("um_match"),
        "forma_pago": inv.forma_pago,
        "forma_pago_match": fp_hit[0] if fp_hit else "",
        "forma_pago_score": fp_hit[1] if fp_hit else 0.0,
        "estado_deuda": inv.estado_deuda,
        "tipo_comprobante": inv.tipo_comprobante,
        "fecha": inv.fecha,
        "fecha_pago": inv.fecha_pago,
        "mes_pago": inv.mes_pago,
        "monto": inv.monto,
        "observacion": inv.observacion,
        "lineas": inv.lineas,
        "unidades_medida": inv.unidades_medida,
        "line_matches": line_matches,
        "company_id": inv.company_id,
    }
