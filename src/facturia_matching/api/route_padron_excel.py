"""API routes for Excel/Sheets padron management, matching, and invoice CRUD."""

import csv
import io
import json
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from facturia_matching.padron.excel import excel_store
from facturia_matching.padron.excel import padron_config_store as cfg_store
from facturia_matching.padron.excel.catalog_excel import invalidate_data_cache, load_padron
from facturia_matching.padron.excel import (
    match_bulk,
    match_producto,
    match_proveedor_excel,
)
from facturia_matching.padron.excel.excel_match import match_excel_invoice
from facturia_matching.padron.excel.gastos_history import clear_gastos_history_cache
from facturia_matching.padron.excel.google_sheets import (
    append_gastos_rows,
    compute_gastos_next_row,
    extract_gid,
    extract_spreadsheet_id,
    fetch_first_row,
    friendly_sheet_access_error,
    list_spreadsheet_sheets,
    service_account_configured,
    service_account_email,
)
from facturia_matching.padron.excel.sheet_client import _col_letter
from facturia_matching.padron.excel.pepe_schema import (
    PEPE_GASTOS_COLUMNS as EXPORT_COLUMNS,
    pepe_gastos_values,
)
from facturia_matching.padron.excel.process_to_invoice import invoices_from_process_row
from facturia_matching.padron.excel.sheet_loader import (
    parse_file_bytes,
    preview as sheet_preview,
    preview_rows,
    reset_cache,
)

router = APIRouter(prefix="/api/padron-excel", tags=["padron-excel"])
logger = logging.getLogger(__name__)

PADRON_KINDS = cfg_store.PADRON_KINDS


class PreviewRequest(BaseModel):
    url: str = ""
    spreadsheet_id: str = ""
    sheet_gid: str = ""
    max_rows: int = 10


class SheetsListRequest(BaseModel):
    """URL or id of a Sheet already shared Viewer with the service account."""

    url: str = ""
    spreadsheet_id: str = ""


class SheetRowRequest(BaseModel):
    """First row (headers) of a tab; identify tab by ``sheet_gid`` and/or ``sheet_title``."""

    url: str = ""
    spreadsheet_id: str = ""
    sheet_gid: str = ""
    sheet_title: str = ""
    skip_empty: bool = True


class PadronExcelConfigIn(BaseModel):
    company_id: int = 0
    sheet_url: Optional[str] = None
    spreadsheet_id: Optional[str] = None
    sheet_gid: Optional[str] = None
    refresh_minutes: Optional[int] = None
    mapping: Optional[Dict[str, Dict[str, str]]] = None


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


class SheetsAppendRequest(BaseModel):
    """Write reviewed rows under the last data row of a Google Sheet tab.

    Front must send ``sheet_title`` and/or ``sheet_gid``. Optional ``id_template``
    pads/trims rows to that plantilla sheet's column count.

    Optional ``spreadsheet_id`` / ``sheet_url`` override the per-company padrón
    config so FacturIAs can target any saved destination (n cases).
    """

    company_id: int = 0
    rows: List[List[str]] = Field(default_factory=list)
    sheet_title: str = ""
    sheet_gid: str = ""
    id_template: Optional[int] = None
    template_sheet: str = ""
    spreadsheet_id: Optional[str] = None
    sheet_url: str = ""


# Back-compat alias name used by older clients / tests.
GastosAppendRequest = SheetsAppendRequest


class SheetsNextRowRequest(BaseModel):
    """Same identifying fields as ``SheetsAppendRequest``, without ``rows``.

    Used by the READ-ONLY ``/sheets/next-row`` check.
    """

    company_id: int = 0
    sheet_title: str = ""
    sheet_gid: str = ""
    id_template: Optional[int] = None
    template_sheet: str = ""
    spreadsheet_id: Optional[str] = None
    sheet_url: str = ""


def _match_invoice(inv: InvoiceInput, force_refresh: bool = True) -> Dict[str, Any]:
    """Alias para patches de tests. La ruta llama ``match_excel_invoice``."""
    return match_excel_invoice(inv, force_refresh=force_refresh)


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


def _resolve_spreadsheet_id(url: str = "", spreadsheet_id: str = "") -> str:
    sid = (spreadsheet_id or "").strip() or (extract_spreadsheet_id(url) or "")
    if not sid:
        raise HTTPException(
            400,
            "Pasá url (…/spreadsheets/d/<id>/edit) o spreadsheet_id. "
            "URLs /d/e/…/pub no sirven: usá el link /edit compartido al SA.",
        )
    if not service_account_configured():
        raise HTTPException(503, "GOOGLE_SERVICE_ACCOUNT_JSON no configurado")
    return sid


@router.post("/sheets")
def list_sheets(body: SheetsListRequest):
    """List tabs of a spreadsheet shared with the service account."""
    sid = _resolve_spreadsheet_id(body.url, body.spreadsheet_id)
    try:
        return list_spreadsheet_sheets(sid)
    except Exception as e:
        raise HTTPException(400, friendly_sheet_access_error(e, spreadsheet_id=sid)) from e


@router.post("/sheets/row")
@router.post("/sheets/column")  # alias: returns header row, not column A
def sheet_first_row(body: SheetRowRequest):
    """Return the detected header row of a tab (by sheet_gid and/or sheet_title).

    ``header_row`` is 1-based. It is 1 when row 1 already looks like headers.
    """
    sid = _resolve_spreadsheet_id(body.url, body.spreadsheet_id)
    gid = (body.sheet_gid or "").strip() or (extract_gid(body.url) or "")
    title = (body.sheet_title or "").strip()
    try:
        return fetch_first_row(
            sid,
            sheet_title=title or None,
            sheet_gid=gid or None,
            skip_empty=body.skip_empty,
        )
    except Exception as e:
        raise HTTPException(400, f"Error leyendo fila: {e}") from e


def _gastos_records(company_id: int):
    """Historial de Gastos (cacheado). Vacío si el cliente no tiene Sheet."""
    try:
        from facturia_matching.padron.excel.gastos_history import load_gastos_history
        from facturia_matching.padron.excel.padron_config_store import get_config

        cfg = get_config(int(company_id)) or {}
        sid = str(cfg.get("spreadsheet_id") or "").strip()
        if not sid:
            return []
        return load_gastos_history(
            spreadsheet_id=sid,
            gid=str(cfg.get("gastos_sheet_gid") or "").strip() or None,
        )
    except Exception:
        return []


@router.get("/entrega")
def entrega_template(
    id_cliente: int = Query(..., description="company_id FacturIA (el ?empresa= de Odoo)"),
    proceso: str = Query(..., description="process_number"),
    id_template: int = Query(..., description="export_templates.id"),
):
    """Columnas del template para un proceso, con match Excel e is_dropdown."""
    from facturia_matching.core.process import ProcessParseError, parse_process_json
    from facturia_matching.padron.excel.template_entrega import (
        facturas_from_json_data,
        project_template,
    )
    from facturia_matching.padron.excel.template_lookup import build_lookup_index
    from facturia_matching.persistence.back_check import (
        MySQLUnavailableError,
        ProcessTableError,
        get_process,
    )
    from facturia_matching.persistence.export_template_store import (
        ExportTemplateNotFound,
        load_export_template,
    )

    try:
        pn = int(str(proceso).strip())
    except ValueError as e:
        raise HTTPException(400, "proceso inválido") from e

    try:
        template = load_export_template(int(id_template), int(id_cliente))
    except ExportTemplateNotFound as e:
        raise HTTPException(404, str(e)) from e
    except MySQLUnavailableError as e:
        raise HTTPException(503, str(e)) from e
    except ProcessTableError as e:
        raise HTTPException(500, str(e)) from e

    try:
        row = get_process(pn, empresa=id_cliente)
    except MySQLUnavailableError as e:
        raise HTTPException(503, str(e)) from e
    except ProcessTableError as e:
        raise HTTPException(500, str(e)) from e
    if not row:
        raise HTTPException(404, f"No se encontró el proceso {proceso}.")
    if not row.get("json_data"):
        raise HTTPException(404, "El proceso no tiene json_data.")

    try:
        facturas = facturas_from_json_data(row.get("json_data"))
        excel_rows, _etiquetas, purchase = parse_process_json(
            str(pn),
            empresa=str(id_cliente),
            excel_user=True,
            excel_company_id=int(id_cliente),
        )
    except ProcessParseError as e:
        raise HTTPException(getattr(e, "status_code", 400) or 400, str(e)) from e
    except json.JSONDecodeError as e:
        raise HTTPException(400, f"json_data no es JSON válido: {e}") from e

    try:
        padron = load_padron(int(id_cliente), force=False)
    except Exception:
        padron = {}

    lookups = build_lookup_index(template)
    sheets = project_template(
        template,
        facturas,
        excel_rows,
        padron,
        lookups=lookups,
        gastos_records=_gastos_records(int(id_cliente)),
        company_id=int(id_cliente),
    )

    # El padrón company-level (SA / spreadsheet del config) puede fallar aunque
    # los lookups de company_google_sheets_integrations proyecten bien.
    # FacturIA trataba sheet_error como fallo duro → toast de “datos externos”.
    # Si hay sheets útiles, no devolver sheet_error (solo log).
    raw_err = (purchase or {}).get("sheet_error") or (padron or {}).get("sheet_error")
    sheet_error = None
    if raw_err:
        logger.warning(
            "entrega soft sheet_error id_cliente=%s id_template=%s lookups=%s sheets=%s: %s",
            id_cliente,
            template.get("id"),
            len(lookups or {}),
            len(sheets or []),
            raw_err,
        )
        if not sheets:
            sheet_error = raw_err

    from facturia_matching.persistence.number_format_settings import (
        load_company_number_format,
    )

    return {
        "id_cliente": int(id_cliente),
        "proceso": str(pn),
        "id_template": int(template["id"]),
        "template_name": template.get("name") or "",
        "sheets": sheets,
        "sheet_error": sheet_error,
        "number_format": load_company_number_format(int(id_cliente)),
    }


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


def _plantilla_columns(
    company_id: int,
    id_template: Optional[int],
    template_sheet: str = "",
) -> Optional[List[str]]:
    """Header labels from export_template sheet, or None if no template."""
    if id_template is None:
        return None
    from facturia_matching.persistence.export_template_store import (
        ExportTemplateNotFound,
        load_export_template,
    )

    # Soft: id_template es opcional para padding de columnas. Si el template vive
    # solo en otra DB (p.ej. FacturIAs local vs Cloud Run), append sigue con el
    # ancho de las filas enviadas.
    try:
        template = load_export_template(int(id_template), int(company_id))
    except ExportTemplateNotFound as e:
        logger.warning(
            "append soft-skip plantilla id_template=%s company_id=%s: %s",
            id_template,
            company_id,
            e,
        )
        return None

    sheets = template.get("sheets") or []
    if not sheets:
        logger.warning(
            "append soft-skip plantilla id_template=%s: sin hojas",
            id_template,
        )
        return None

    want = (template_sheet or "").strip().lower()
    chosen = None
    if want:
        for sh in sheets:
            if str(sh.get("name") or "").strip().lower() == want:
                chosen = sh
                break
        if chosen is None:
            names = [str(s.get("name") or "") for s in sheets]
            logger.warning(
                "append soft-skip plantilla id_template=%s: template_sheet=%r no está. Hojas: %s",
                id_template,
                template_sheet,
                names,
            )
            return None
    else:
        chosen = sheets[0]

    cols = [
        str(c.get("header_label") or "").strip() or f"col_{i}"
        for i, c in enumerate(chosen.get("columns") or [])
    ]
    if not cols:
        logger.warning(
            "append soft-skip plantilla id_template=%s hoja=%r: sin columnas",
            id_template,
            chosen.get("name"),
        )
        return None
    return cols


def _resolve_sheet_target(
    body: Any,
    *,
    allow_gastos_gid_fallback: bool = False,
) -> tuple:
    """Resolve ``(spreadsheet_id, sheet_title|None, sheet_gid|None)`` from the request.

    Shared by append and next-row so both always target the same tab. Read-only
    (only reads the per-company config, never saves it).
    """
    cfg = cfg_store.get_config(body.company_id)
    sid = (body.spreadsheet_id or "").strip()
    if not sid:
        sid = extract_spreadsheet_id((body.sheet_url or "").strip()) or ""
    if not sid:
        sid = (cfg.get("spreadsheet_id") or "").strip()
    if not sid:
        url = (cfg.get("sheet_url") or "").strip()
        sid = extract_spreadsheet_id(url) or ""
    if not sid:
        raise HTTPException(
            400,
            "Config del padrón sin spreadsheet_id. Guardá el Sheet en /padron-excel "
            "o enviá spreadsheet_id / sheet_url en el request.",
        )

    sheet_title = (body.sheet_title or "").strip() or None
    sheet_gid = (body.sheet_gid or "").strip() or None
    if not sheet_title and not sheet_gid and allow_gastos_gid_fallback:
        sheet_gid = (cfg.get("gastos_sheet_gid") or "").strip() or None
    if not sheet_title and not sheet_gid:
        raise HTTPException(
            400,
            "Pasá sheet_title y/o sheet_gid (pestaña destino del Google Sheet).",
        )
    return sid, sheet_title, sheet_gid


def _append_to_sheet(
    body: SheetsAppendRequest,
    *,
    allow_gastos_gid_fallback: bool = False,
) -> Dict[str, Any]:
    """Shared write-back: selected Google tab + optional plantilla column width."""
    if not service_account_configured():
        raise HTTPException(
            400,
            "GOOGLE_SERVICE_ACCOUNT_JSON no configurado; no se puede escribir en Sheets.",
        )
    if not body.rows:
        raise HTTPException(400, "rows vacío: no hay filas para enviar al Sheet")

    sid, sheet_title, sheet_gid = _resolve_sheet_target(
        body, allow_gastos_gid_fallback=allow_gastos_gid_fallback
    )

    plantilla_cols = _plantilla_columns(
        body.company_id, body.id_template, body.template_sheet
    )
    if plantilla_cols is not None:
        n_cols = len(plantilla_cols)
        columns_out = plantilla_cols
    else:
        n_cols = max((len(r) for r in body.rows if isinstance(r, (list, tuple))), default=0)
        if n_cols < 1:
            raise HTTPException(400, "rows sin celdas")
        columns_out = []

    try:
        result = append_gastos_rows(
            sid,
            body.rows,
            sheet_gid=sheet_gid,
            sheet_title=sheet_title,
            n_cols=n_cols,
        )
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        raise HTTPException(
            502,
            friendly_sheet_access_error(e, spreadsheet_id=sid, for_write=True),
        ) from e

    reset_cache()
    clear_gastos_history_cache()
    invalidate_data_cache(body.company_id)

    return {
        "ok": True,
        "appended": result.get("appended", 0),
        "spreadsheet_id": result.get("spreadsheet_id") or sid,
        "sheet_title": result.get("sheet_title") or sheet_title or "",
        "sheet_gid": sheet_gid or "",
        "updated_range": result.get("updated_range") or "",
        "start_row": result.get("start_row"),
        "company_id": body.company_id,
        "id_template": body.id_template,
        "columns": columns_out,
    }


@router.post("/sheets/append")
def append_sheet_rows(body: SheetsAppendRequest):
    """Write rows under the last data row of a front-selected Google Sheet tab."""
    return _append_to_sheet(body, allow_gastos_gid_fallback=False)


@router.post("/sheets/next-row")
def sheet_next_row(body: SheetsNextRowRequest):
    """READ-ONLY: row where ``/sheets/append`` would write, without writing.

    Uses the same target resolution, fresh fetch and next-row logic as append
    (``compute_gastos_next_row``). Does not save config nor touch caches.
    """
    if not service_account_configured():
        raise HTTPException(
            400,
            "GOOGLE_SERVICE_ACCOUNT_JSON no configurado; no se puede leer el Sheet.",
        )
    sid, sheet_title, sheet_gid = _resolve_sheet_target(body)
    plantilla_cols = _plantilla_columns(
        body.company_id, body.id_template, body.template_sheet
    )
    n_cols = len(plantilla_cols) if plantilla_cols is not None else 12
    try:
        res = compute_gastos_next_row(
            sid,
            sheet_gid=sheet_gid,
            sheet_title=sheet_title,
            n_cols=n_cols,
        )
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        raise HTTPException(
            502,
            friendly_sheet_access_error(e, spreadsheet_id=sid, for_write=False),
        ) from e
    return {
        "spreadsheet_id": sid,
        "sheet_title": res["sheet_title"],
        "sheet_gid": res["sheet_gid"],
        "header_row": res["header_row"],
        "next_row": res["next_row"],
        "last_data_row": res["last_data_row"],
        "n_cols": res["n_cols"],
        "reference_columns": {
            name: _col_letter(int(idx) + 1)
            for name, idx in (res.get("reference_cols") or {}).items()
        },
        "source": res["source"],
    }


@router.post("/gastos/append")
def append_gastos(body: SheetsAppendRequest):
    """Alias of ``/sheets/append``; if tab omitted, uses config ``gastos_sheet_gid``."""
    return _append_to_sheet(body, allow_gastos_gid_fallback=True)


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


class HolistorAsientoRequest(BaseModel):
    """Filas clasificadas (gastos) → asiento resumen Holistor.

    Padrón por estudio: preferí ``padron_rows`` (inline). Si no, path/env/package.
    """

    rows: List[Dict[str, Any]] = Field(default_factory=list)
    padron_rows: List[Dict[str, Any]] = Field(default_factory=list)
    year_month: Optional[str] = None  # YYYY-MM
    numero_asiento: int = 1
    tipo_cod: Optional[str] = None
    leyenda: Optional[str] = None
    proveedores_cuenta: Optional[str] = None
    iva_cuenta: Optional[str] = None
    default_cuenta: Optional[str] = None
    empresa: Optional[str] = None
    plan: Optional[str] = None
    company_id: Optional[int] = None
    padron_path: Optional[str] = None
    format: str = "xlsx"  # xlsx | csv | json
    include_xlsx_base64: bool = False  # solo con format=json


def _holistor_plan_or_error(
    empresa: str = "",
    *,
    plan: str = "",
    company_id: Optional[int] = None,
):
    from facturia_matching.padron.holistor.plan_selection import (
        needs_empresa_payload,
        resolve_plan_selection,
    )
    from facturia_matching.padron.holistor.plan_source import materialize_plan

    rec, err = resolve_plan_selection(
        empresa=(empresa or "").strip(),
        plan=(plan or "").strip(),
        company_id=company_id,
    )
    if err is not None or rec is None:
        return None, None, err or needs_empresa_payload(empresa, company_id=company_id)
    path = materialize_plan(record=rec, company_id=company_id)
    if path is None:
        return None, None, needs_empresa_payload(plan or empresa, company_id=company_id)
    return rec, path, None


@router.get("/holistor/planes")
def holistor_planes(
    empresa: str = Query(""),
    company_id: Optional[int] = Query(None),
    include_summary: bool = Query(True),
):
    """Lista planes de cuentas disponibles (Sheets FacturIA o fallback local)."""
    from facturia_matching.padron.holistor.plan_integrations import list_planes
    from facturia_matching.padron.holistor.plan_selection import configure_plan_guidance
    from facturia_matching.padron.holistor.plan_summary import summarize_plan

    who = (empresa or "").strip()
    items = list_planes(company_id=company_id, empresa=who or None)
    if include_summary:
        planes = [summarize_plan(item, company_id=company_id) for item in items]
    else:
        planes = [
            {
                "name": str(item.get("name") or ""),
                "slug": str(item.get("slug") or ""),
                "empresa": str(item.get("empresa") or item.get("slug") or ""),
                "suffix": str(item.get("suffix") or ""),
                "label": str(item.get("label") or ""),
                "source": str(item.get("source") or ""),
                "integration_id": item.get("integration_id"),
                "spreadsheet_id": str(item.get("spreadsheet_id") or ""),
                "sheet_title": str(item.get("sheet_title") or ""),
                "sheet_gid": str(item.get("sheet_gid") or ""),
                "hoja": str(item.get("hoja") or ""),
            }
            for item in items
        ]
    out: Dict[str, Any] = {
        "ok": True,
        "count": len(planes),
        "empresa_filtro": who or None,
        "planes": planes,
    }
    if not planes:
        guidance = configure_plan_guidance(who)
        out["configure_url"] = guidance["configure_url"]
        out["expected_name"] = guidance["expected_name"]
        out["next_step"] = guidance["next_step"]
    return out


def _parse_queries_param(raw: str) -> List[str]:
    text = (raw or "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(item).strip() for item in parsed if str(item or "").strip()]
        except ValueError:
            pass
    return [part.strip() for part in text.split(",") if part.strip()]


@router.get("/holistor/plan-cuentas")
def holistor_plan_cuentas(
    q: str = Query(""),
    queries: str = Query(""),
    imputable_only: bool = Query(True),
    limit: int = Query(50, ge=1, le=500),
    empresa: str = Query(""),
    plan: str = Query(""),
    company_id: Optional[int] = Query(None),
):
    """Busca cuentas del plan de esa empresa/plan (uno o varios términos en una llamada)."""
    from facturia_matching.padron.holistor.plan_integrations import list_planes
    from facturia_matching.padron.holistor.plan_rows import imputable_accounts, plan_as_dicts
    from facturia_matching.padron.holistor.plan_search import suggest_codes, suggest_codes_multi

    who = (empresa or "").strip()
    want_plan = (plan or "").strip()
    if not who and not want_plan:
        empresas = [
            {
                "slug": item["slug"],
                "empresa": item.get("empresa") or item["slug"],
                "name": item.get("name") or "",
                "label": item["label"],
            }
            for item in list_planes(company_id=company_id)
        ]
        return {
            "ok": False,
            "needs_empresa": True,
            "empresas": empresas,
            "planes": empresas,
            "accounts": [],
            "count": 0,
            "message": "Elegí la empresa o plan de cuentas.",
        }
    rec, path, err = _holistor_plan_or_error(who, plan=want_plan, company_id=company_id)
    if err:
        return err

    terms = _parse_queries_param(queries)
    if terms:
        grouped = suggest_codes_multi(
            terms,
            limit=limit,
            path=path,
            imputable_only=imputable_only,
        )
        seen_codes: set[str] = set()
        merged: List[Dict[str, Any]] = []
        for items in grouped.values():
            for acc in items:
                code = str(acc.get("codigo") or "")
                if code and code not in seen_codes:
                    seen_codes.add(code)
                    merged.append(acc)
        return {
            "ok": True,
            "count": len(merged),
            "queries": terms,
            "results": grouped,
            "accounts": merged,
            "empresa": str((rec or {}).get("empresa") or who),
            "plan": str((rec or {}).get("name") or want_plan),
            "plan_path": str(path),
        }

    if q.strip():
        rows = suggest_codes(q, limit=limit, path=path, imputable_only=imputable_only)
    elif imputable_only:
        rows = imputable_accounts(path)[:limit]
    else:
        rows = plan_as_dicts(path)[:limit]
    return {
        "ok": True,
        "count": len(rows),
        "accounts": rows,
        "empresa": str((rec or {}).get("empresa") or who),
        "plan": str((rec or {}).get("name") or want_plan),
        "plan_path": str(path),
    }


def export_holistor_asiento_parts(
    body: HolistorAsientoRequest,
) -> tuple:
    """Arma el asiento sin HTTP.

    Devuelve ``(json_payload, raw_bytes, content_type, headers)``.
    JSON: payload y bytes en None. CSV/XLSX: payload None y los bytes.
    """
    import base64

    from facturia_matching.padron.holistor.asientos_export import (
        build_preview_payload,
        lines_to_csv_string,
        lines_to_xlsx_bytes,
    )
    from facturia_matching.padron.holistor.holistor_asientos import (
        build_asiento_resumen_compras,
        resolve_padron,
    )

    if not body.rows:
        raise HTTPException(400, "rows vacío")
    padron = resolve_padron(
        padron_rows=body.padron_rows or None,
        padron_path=body.padron_path,
        use_default_file=True,
    )
    resolved_plan_path = None
    if (body.plan or "").strip() or (body.empresa or "").strip():
        _rec, path, err = _holistor_plan_or_error(
            body.empresa or "",
            plan=body.plan or "",
            company_id=body.company_id,
        )
        if err is not None or path is None:
            raise HTTPException(400, detail=err)
        resolved_plan_path = path
    result = build_asiento_resumen_compras(
        body.rows,
        padron=padron,
        year_month=body.year_month,
        numero_asiento=body.numero_asiento,
        tipo_cod=body.tipo_cod,
        leyenda=body.leyenda,
        proveedores_cuenta=body.proveedores_cuenta,
        iva_cuenta=body.iva_cuenta,
        default_cuenta=body.default_cuenta,
        plan_path=resolved_plan_path,
        empresa=None if resolved_plan_path is not None else body.empresa,
        plan=None if resolved_plan_path is not None else body.plan,
        company_id=body.company_id,
    )
    balanced = "1" if result.balanced else "0"
    from facturia_matching.padron.holistor.asientos_export import holistor_asiento_filename

    meses_raw = str((result.totals or {}).get("meses") or "")
    meses = [m.strip() for m in meses_raw.split(",") if m.strip()]
    fname_xlsx = holistor_asiento_filename(
        fecha_s=(result.totals or {}).get("fecha"),
        year_month=body.year_month,
        meses=meses,
        ext="xlsx",
    )
    fname_csv = holistor_asiento_filename(
        fecha_s=(result.totals or {}).get("fecha"),
        year_month=body.year_month,
        meses=meses,
        ext="csv",
    )
    fmt = (body.format or "xlsx").strip().lower()
    if fmt == "json":
        payload = build_preview_payload(result)
        payload["padron_size"] = len(padron)
        if body.company_id:
            from facturia_matching.padron.holistor.asientos_export import apply_preview_number_format
            from facturia_matching.persistence.number_format_settings import (
                load_company_number_format,
            )

            payload = apply_preview_number_format(
                payload, load_company_number_format(body.company_id)
            )
        if body.include_xlsx_base64:
            raw = lines_to_xlsx_bytes(result.lines)
            payload["xlsx_base64"] = base64.b64encode(raw).decode("ascii")
            payload["filename"] = fname_xlsx
        return payload, None, "application/json", {}
    if fmt == "csv":
        data = lines_to_csv_string(result.lines).encode("utf-8")
        return (
            None,
            data,
            "text/csv",
            {
                "Content-Disposition": f'attachment; filename="{fname_csv}"',
                "X-Holistor-Balanced": balanced,
            },
        )
    raw = lines_to_xlsx_bytes(result.lines)
    return (
        None,
        raw,
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        {
            "Content-Disposition": f'attachment; filename="{fname_xlsx}"',
            "X-Holistor-Balanced": balanced,
            "X-Holistor-Warnings": str(len(result.warnings)),
        },
    )


@router.post("/holistor/asientos")
def holistor_asientos(body: HolistorAsientoRequest):
    """Arma el asiento resumen de compras y lo devuelve como XLSX/CSV/JSON."""
    payload, raw, ctype, headers = export_holistor_asiento_parts(body)
    if payload is not None:
        return payload
    return StreamingResponse(io.BytesIO(raw or b""), media_type=ctype, headers=headers)
