"""Tools MCP del destino Miguitas Gastos (preview → confirm → alta por API).

Llaman las rutas ``/api/miguitas/*`` en proceso (sin HTTP a sí mismas).
Ver docs/miguitas.md y docs/mcp.md.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import HTTPException


def _summarize(prev: Dict[str, Any]) -> Dict[str, Any]:
    comps: List[Dict[str, Any]] = []
    for c in prev.get("comprobantes") or []:
        p = c.get("payload") or {}
        prov = c.get("proveedor") or {}
        saved = c.get("saved") or {}
        comps.append(
            {
                "index": c.get("index"),
                "proveedor_factura": (c.get("draft") or {}).get("proveedor_nombre"),
                "proveedor_miguitas": prov.get("razon_social"),
                "proveedor_id": prov.get("id"),
                "tipo": (c.get("tipo") or {}).get("nombre"),
                "numero": f"{p.get('punto_venta') or ''}-{p.get('numero') or ''}",
                "fecha_emision": p.get("fecha_emision"),
                "importe_neto": p.get("importe_neto"),
                "importe_iva": p.get("importe_iva"),
                "importe_total": p.get("importe_total"),
                "categoria_id": c.get("categoria_id"),
                "centro_costo_id": c.get("centro_costo_id"),
                "importable": c.get("importable"),
                "excluido": bool(saved.get("excluded") or saved.get("removed")),
                "duplicate": c.get("duplicate"),
                "issues": c.get("issues"),
                "warnings": c.get("warnings"),
            }
        )
    cat = prev.get("catalog") or {}
    return {
        "ok": True,
        "process_number": prev.get("process_number"),
        "comprobantes": comps,
        "ready_to_import": sum(1 for c in comps if c["importable"] and not c["excluido"]),
        "categorias": [{"id": x["id"], "nombre": x["nombre"]} for x in cat.get("categorias", [])],
        "centros_costo": [{"id": x["id"], "nombre": x["nombre"]} for x in cat.get("centros_costo", [])],
    }


def tool_preview_miguitas(process_number: str, empresa: Optional[str] = None) -> Dict[str, Any]:
    """Miguitas Gastos: preview del proceso. Matchea proveedor (CUIT/nombre), tipo de comprobante, alícuotas, categoría y centro de costo (historial del proveedor). No escribe. Devuelve por comprobante: importable, issues, warnings y duplicado si ya existe. Mostrale el resumen al contador y pedí OK antes de import_miguitas."""
    from facturia_matching.api import route_miguitas as routes

    try:
        prev = routes.miguitas_proceso(int(str(process_number).strip()), empresa=empresa, use_history=True)
        return _summarize(prev)
    except HTTPException as exc:
        return {"ok": False, "error": str(exc.detail), "status": exc.status_code}
    except ValueError:
        return {"ok": False, "error": "process_number inválido"}


def tool_import_miguitas(
    process_number: str,
    confirm: bool = False,
    empresa: Optional[str] = None,
    overrides: Optional[List[Dict[str, Any]]] = None,
    only: Optional[List[int]] = None,
) -> Dict[str, Any]:
    """Miguitas Gastos: crea las facturas en Miguitas (POST /api/facturas). Solo con el OK del contador y confirm=true. overrides: lista de {index, proveedor_id?, tipo_comprobante_id?, categoria_id?, centro_costo_id?, punto_venta?, numero?, fecha_emision?, alicuotas_iva?: [{alicuota_iva_id, importe_neto}]} (el IVA se calcula). Omite duplicados y comprobantes con issues; un error no frena a los demás. ok es true solo si se creó al menos una y no hubo errores."""
    from facturia_matching.api import route_miguitas as routes

    if not confirm:
        return {
            "ok": False,
            "error": "Falta el OK del contador: llamá con confirm=true después de mostrar preview_miguitas.",
        }
    try:
        body = routes.ImportRequest(
            process_number=int(str(process_number).strip()),
            empresa=empresa,
            confirm=True,
            only=only,
            comprobantes=[routes.ComprobanteOverride(**o) for o in (overrides or [])],
        )
        return routes.miguitas_import(routes.with_saved_draft(body))
    except HTTPException as exc:
        return {"ok": False, "error": str(exc.detail), "status": exc.status_code}
    except (ValueError, TypeError) as exc:
        return {"ok": False, "error": f"Parámetros inválidos: {exc}"}
