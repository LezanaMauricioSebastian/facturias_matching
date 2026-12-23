"""Padrón Excel: configuración, carga, datos y cache."""

from typing import Any, Dict, Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel

from facturia_matching.padron.excel import padron_config_store as cfg_store
from facturia_matching.padron.excel.catalog_excel import invalidate_data_cache, load_padron
from facturia_matching.padron.excel.google_sheets import (
    extract_gid,
    extract_spreadsheet_id,
    friendly_sheet_access_error,
    service_account_configured,
    service_account_email,
)
from facturia_matching.padron.excel.sheet_loader import (
    parse_file_bytes,
    preview as sheet_preview,
    preview_rows,
    reset_cache,
)

router = APIRouter(prefix="/api/padron-excel", tags=["padron-excel"])

PADRON_KINDS = cfg_store.PADRON_KINDS


class PreviewRequest(BaseModel):
    url: str = ""
    spreadsheet_id: str = ""
    sheet_gid: str = ""
    max_rows: int = 10


class PadronExcelConfigIn(BaseModel):
    company_id: int = 0
    sheet_url: Optional[str] = None
    spreadsheet_id: Optional[str] = None
    sheet_gid: Optional[str] = None
    refresh_minutes: Optional[int] = None
    mapping: Optional[Dict[str, Dict[str, str]]] = None


@router.get("/config")
def get_config(company_id: int = Query(0)):
    cfg = cfg_store.get_config(company_id)
    return {
        **cfg,
        "google_sa_configured": service_account_configured(),
        "google_sa_email": service_account_email(),
    }


@router.put("/config")
def put_config(body: PadronExcelConfigIn):
    updates: Dict[str, Any] = {
        "sheet_url": body.sheet_url,
        "spreadsheet_id": body.spreadsheet_id,
        "sheet_gid": body.sheet_gid,
        "refresh_minutes": body.refresh_minutes,
        "mapping": body.mapping,
    }
    if body.spreadsheet_id is None and body.sheet_url:
        sid = extract_spreadsheet_id(body.sheet_url)
        if sid:
            updates["spreadsheet_id"] = sid
        gid = extract_gid(body.sheet_url)
        if gid:
            updates["sheet_gid"] = gid
    cfg = cfg_store.save_config(body.company_id, updates)
    invalidate_data_cache(body.company_id)
    return {
        **cfg,
        "google_sa_configured": service_account_configured(),
        "google_sa_email": service_account_email(),
    }


@router.post("/upload")
async def upload_padron(
    file: UploadFile = File(...),
    kind: str = Form(...),
    company_id: int = Form(0),
):
    if kind not in PADRON_KINDS:
        raise HTTPException(400, f"kind must be one of {list(PADRON_KINDS)}")
    data = await file.read()
    if not data:
        raise HTTPException(400, "Archivo vacío")
    filename = file.filename or f"{kind}.csv"
    try:
        rows = parse_file_bytes(data, filename)
    except Exception as e:
        raise HTTPException(400, f"No se pudo parsear el archivo: {e}")
    cfg_store.save_upload(company_id, kind, filename, data)
    invalidate_data_cache(company_id)
    return {"kind": kind, "filename": filename, **preview_rows(rows)}


@router.get("/data")
def get_data(
    company_id: Optional[int] = Query(
        None, description="Padrón Sheet; si se omite, usa empresa o 0."
    ),
    empresa: Optional[str] = Query(
        None, description="Empresa FacturIA (default company_id si no viene company_id)."
    ),
    sheet_url: Optional[str] = Query(None),
    force: bool = Query(True),
):
    cid = company_id
    if cid is None:
        if empresa is not None and str(empresa).strip().isdigit():
            cid = int(str(empresa).strip())
        else:
            cid = 0
    if sheet_url:
        cfg_store.save_config(cid, {"sheet_url": sheet_url})
        invalidate_data_cache(cid)
        force = True
    if force:
        reset_cache()
        invalidate_data_cache(cid)
    padron = load_padron(cid, force=force)
    return {
        "proveedores": padron["proveedores"],
        "productos": padron["productos"],
        "formas_pago": padron["formas_pago"],
        "conceptos": padron["conceptos"],
        "meses": padron.get("meses") or [],
        "sucursales": padron.get("sucursales") or [],
        "categorias_gasto": padron.get("categorias_gasto") or [],
        "categoria_map": padron["categoria_map"],
        "config": padron["config"],
        "sheet_source_mode": padron.get("sheet_source_mode"),
        "sheet_error": padron.get("sheet_error"),
        "google_sa_configured": service_account_configured(),
        "google_sa_email": service_account_email(),
        "refreshed": force,
        "company_id": cid,
        "empresa": empresa,
        "row_count": {
            "proveedores": len(padron["proveedores"]),
            "productos": len(padron["productos"]),
            "formas_pago": len(padron["formas_pago"]),
            "conceptos": len(padron["conceptos"]),
            "meses": len(padron.get("meses") or []),
            "sucursales": len(padron.get("sucursales") or []),
            "categorias_gasto": len(padron.get("categorias_gasto") or []),
        },
    }


@router.post("/preview")
def preview_sheet(body: PreviewRequest):
    sid = (body.spreadsheet_id or "").strip() or (
        extract_spreadsheet_id(body.url) or ""
    )
    gid = (body.sheet_gid or "").strip() or extract_gid(body.url)
    try:
        if sid and service_account_configured():
            return sheet_preview(
                spreadsheet_id=sid, gid=gid or None, max_rows=body.max_rows
            )
        url = (body.url or "").strip() or cfg_store.DEFAULT_SHEET_URL
        return sheet_preview(url=url, max_rows=body.max_rows)
    except Exception as e:
        sid = (body.spreadsheet_id or "").strip() or (
            extract_spreadsheet_id(body.url) or ""
        )
        raise HTTPException(400, friendly_sheet_access_error(e, spreadsheet_id=sid))


@router.post("/invalidate-cache")
def invalidate_cache(company_id: int = Query(0)):
    reset_cache()
    invalidate_data_cache(company_id)
    padron = load_padron(company_id, force=True)
    return {
        "ok": not bool(padron.get("sheet_error")),
        "row_count": {
            "proveedores": len(padron["proveedores"]),
            "productos": len(padron["productos"]),
            "formas_pago": len(padron["formas_pago"]),
            "conceptos": len(padron["conceptos"]),
        },
        "sheet_source_mode": padron.get("sheet_source_mode"),
        "sheet_error": padron.get("sheet_error"),
        "google_sa_email": service_account_email(),
    }
