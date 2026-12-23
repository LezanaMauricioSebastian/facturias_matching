"""Padrón Excel: hojas de Google Sheets, alta en Gastos y entrega por plantilla."""

import json
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from facturia_matching.padron.excel import padron_config_store as cfg_store
from facturia_matching.padron.excel.catalog_excel import invalidate_data_cache, load_padron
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
)
from facturia_matching.padron.excel.sheet_client import _col_letter
from facturia_matching.padron.excel.sheet_loader import reset_cache

router = APIRouter(prefix="/api/padron-excel", tags=["padron-excel"])

logger = logging.getLogger(__name__)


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
