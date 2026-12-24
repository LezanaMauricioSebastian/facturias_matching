"""Padrón Excel: match, facturas guardadas y proceso."""

import csv
import io
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from facturia_matching.padron.excel import (
    excel_store,
    match_bulk,
    match_producto,
    match_proveedor_excel,
)
from facturia_matching.padron.excel.catalog_excel import invalidate_data_cache, load_padron
from facturia_matching.padron.excel.excel_match import match_excel_invoice
from facturia_matching.padron.excel.google_sheets import (
    service_account_configured,
    service_account_email,
)
from facturia_matching.padron.excel.pepe_schema import (
    PEPE_GASTOS_COLUMNS as EXPORT_COLUMNS,
    pepe_gastos_values,
)
from facturia_matching.padron.excel.process_to_invoice import invoices_from_process_row
from facturia_matching.padron.excel.sheet_loader import reset_cache

router = APIRouter(prefix="/api/padron-excel", tags=["padron-excel"])


class MatchRequest(BaseModel):
    field: str
    queries: List[str]
    min_score: float = 72.0
    cuit: Optional[str] = None
    unidades_medida: Optional[List[str]] = None
    company_id: int = 0
    force_refresh: bool = True


class InvoiceInput(BaseModel):
    mes: str = ""
    sucursal: str = ""
    proveedor: str = ""
    cuit: str = ""
    lineas: List[str] = Field(default_factory=list)
    unidades_medida: List[str] = Field(default_factory=list)
    forma_pago: str = ""
    estado_deuda: str = ""
    tipo_comprobante: str = ""
    fecha: str = ""
    fecha_pago: str = ""
    mes_pago: str = ""
    monto: str = ""
    observacion: str = ""
    company_id: int = 0


def _match_invoice(inv: InvoiceInput, force_refresh: bool = True) -> Dict[str, Any]:
    """Alias para patches de tests. La ruta llama ``match_excel_invoice``."""
    return match_excel_invoice(inv, force_refresh=force_refresh)


@router.get("/proceso/{process_number}")
def get_proceso_matched(
    process_number: str,
    empresa: Optional[str] = Query(None),
    company_id: int = Query(0),
    force_refresh: bool = Query(True),
):
    """Load FacturIA process JSON, fuzzy-match each factura against Excel/Sheets padron."""
    from facturia_matching.persistence.back_check import get_process

    try:
        pn = int(str(process_number).strip())
    except ValueError as e:
        raise HTTPException(400, "process_number inválido") from e

    row = get_process(pn, empresa=empresa)
    if not row:
        raise HTTPException(404, f"No se encontró el proceso {process_number}.")
    if not row.get("json_data"):
        raise HTTPException(404, "El proceso no tiene json_data.")

    cid = company_id
    if not cid:
        raw = row.get("company_id")
        if raw is not None and str(raw).strip().isdigit():
            cid = int(raw)

    # Matching siempre baja el Sheet actual (salvo force_refresh=0 explícito).
    if force_refresh:
        reset_cache()
        invalidate_data_cache(cid)

    try:
        drafts = invoices_from_process_row(row, company_id=cid)
    except Exception as e:
        raise HTTPException(400, f"No se pudo parsear json_data: {e}") from e

    # Una sola lectura forzada; el resto reusa el cache recién llenado.
    load_padron(cid, force=bool(force_refresh))
    matched = [
        match_excel_invoice(InvoiceInput(**d), force_refresh=False) for d in drafts
    ]
    padron = load_padron(cid, force=False)
    return {
        "process_number": str(pn),
        "empresa": empresa,
        "company_id": cid,
        "facturas": matched,
        "padron": {
            "proveedores": padron["proveedores"],
            "productos": padron["productos"],
            "formas_pago": padron["formas_pago"],
            "conceptos": padron["conceptos"],
            "categoria_map": padron["categoria_map"],
            "row_count": {
                "proveedores": len(padron["proveedores"]),
                "productos": len(padron["productos"]),
                "formas_pago": len(padron["formas_pago"]),
                "conceptos": len(padron["conceptos"]),
            },
        },
        "sheet_source_mode": padron.get("sheet_source_mode"),
        "sheet_error": padron.get("sheet_error"),
        "google_sa_configured": service_account_configured(),
        "google_sa_email": service_account_email(),
    }


@router.post("/match")
def match(body: MatchRequest):
    padron = load_padron(body.company_id, force=body.force_refresh)
    field = body.field

    if field == "proveedor":
        results = []
        for q in body.queries:
            hit = match_proveedor_excel(q, body.cuit or "", padron["proveedores"], body.min_score)
            if hit:
                results.append({"query": q, **hit})
            else:
                results.append({"query": q, "match": None, "score": 0.0})
        return {"field": field, "results": results}

    if field == "producto":
        ums = body.unidades_medida or []
        results = []
        for i, q in enumerate(body.queries):
            um = ums[i] if i < len(ums) else ""
            hit = match_producto(q, um, padron["productos"], body.min_score)
            if hit:
                results.append({"query": q, **hit})
            else:
                results.append({"query": q, "match": None, "score": 0.0, "unidad_medida": "", "um_match": None})
        return {"field": field, "results": results}

    if field == "concepto":
        results = match_bulk(body.queries, padron["conceptos"], body.min_score)
        cat_map = padron.get("categoria_map") or {}
        for r in results:
            if r.get("match"):
                r["categoria"] = cat_map.get(r["match"], "")
        return {"field": field, "results": results}

    if field == "forma_pago":
        return {"field": field, "results": match_bulk(body.queries, padron["formas_pago"], body.min_score)}

    raise HTTPException(400, "field must be one of: proveedor, producto, concepto, forma_pago")


@router.post("/facturas")
def create_factura(body: InvoiceInput):
    matched = match_excel_invoice(body)
    return excel_store.add_record(matched)


@router.post("/facturas/batch")
def create_facturas_batch(items: List[InvoiceInput]):
    matched = [match_excel_invoice(inv) for inv in items]
    return excel_store.add_many(matched)


@router.get("/facturas")
def list_facturas(limit: int = Query(500)):
    return excel_store.list_records(limit=limit)


@router.get("/facturas/export/csv")
def export_csv():
    records = excel_store.list_records()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(EXPORT_COLUMNS)
    for r in records:
        writer.writerow(pepe_gastos_values(r))
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=gastos_pepe.csv"},
    )


@router.get("/facturas/{record_id}")
def get_factura(record_id: str):
    r = excel_store.get_record(record_id)
    if not r:
        raise HTTPException(404, "Record not found")
    return r


@router.put("/facturas/{record_id}")
def update_factura(record_id: str, body: InvoiceInput):
    """Re-match + replace fields of an existing invoice (keeps id / created_at)."""
    if not excel_store.get_record(record_id):
        raise HTTPException(404, "Record not found")
    matched = match_excel_invoice(body)
    r = excel_store.update_record(record_id, matched)
    if not r:
        raise HTTPException(404, "Record not found")
    return r


@router.delete("/facturas/{record_id}")
def delete_factura(record_id: str):
    ok = excel_store.delete_record(record_id)
    if not ok:
        raise HTTPException(404, "Record not found")
    return {"ok": True}
