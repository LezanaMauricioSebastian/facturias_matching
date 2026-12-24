"""Rutas Miguitas Gastos: preview (matching) e import (POST /api/facturas). Ver docs/miguitas.md."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from facturia_matching.miguitas import drafts as mig_drafts
from facturia_matching.miguitas import export as mig_export
from facturia_matching.miguitas.access import allowed_empresas, empresa_allowed
from facturia_matching.miguitas.catalog import invalidate_catalog_cache, load_catalog
from facturia_matching.miguitas.client import (
    MiguitasError,
    MiguitasNotConfiguredError,
    get_client,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/miguitas", tags=["miguitas"])


class ComprobanteOverride(BaseModel):
    index: int
    proveedor_id: Optional[int] = None
    tipo_comprobante_id: Optional[int] = None
    categoria_id: Optional[int] = None
    centro_costo_id: Optional[int] = None
    punto_venta: Optional[str] = None
    numero: Optional[str] = None
    fecha_emision: Optional[str] = None
    fecha_vencimiento: Optional[str] = None
    observaciones: Optional[str] = None
    items: Optional[List[Dict[str, Any]]] = None
    alicuotas_iva: Optional[List[Dict[str, Any]]] = None
    importe_neto: Optional[float] = None  # neto de la factura; solo se usa con alicuotas_iva
    importe_percepciones: Optional[float] = None
    importe_impuestos_internos: Optional[float] = None


class ImportRequest(BaseModel):
    process_number: int
    empresa: Optional[str] = None
    confirm: bool = False
    only: Optional[List[int]] = Field(
        default=None, description="Índices de comprobantes a importar (default: todos)"
    )
    comprobantes: List[ComprobanteOverride] = Field(default_factory=list)
    import_id: Optional[int] = Field(
        default=None, description="Callback FacturIA (deep-link ?import_id=&token=)"
    )
    token: Optional[str] = None


class DraftComprobante(ComprobanteOverride):
    excluded: Optional[bool] = None
    removed: Optional[bool] = None
    imported: Optional[Dict[str, Any]] = None


class DraftRequest(BaseModel):
    empresa: Optional[str] = None
    comprobantes: List[DraftComprobante] = Field(default_factory=list)


def _overrides_by_index(items: List[ComprobanteOverride]) -> Dict[int, Dict[str, Any]]:
    out: Dict[int, Dict[str, Any]] = {}
    for it in items:
        data = it.model_dump(exclude_unset=True)
        idx = data.pop("index")
        out[idx] = data
    return out


def _http_error(exc: MiguitasError) -> HTTPException:
    if isinstance(exc, MiguitasNotConfiguredError):
        return HTTPException(status_code=503, detail=str(exc))
    return HTTPException(status_code=502, detail=str(exc))


def _process_row(process_number: int, empresa: Optional[str]) -> Dict[str, Any]:
    from facturia_matching.persistence.back_check import (
        AmbiguousProcessError,
        MySQLUnavailableError,
        ProcessTableError,
        get_process,
    )

    try:
        row = get_process(process_number, empresa=empresa)
    except AmbiguousProcessError as e:
        raise HTTPException(
            status_code=409,
            detail="El número de proceso existe en más de una empresa: pasá ?empresa=.",
        ) from e
    except (MySQLUnavailableError, ProcessTableError) as e:
        logger.warning("miguitas process lookup pn=%s: %s", process_number, e)
        raise HTTPException(status_code=503, detail="No se pudo leer el proceso (MySQL).") from e
    if not row:
        raise HTTPException(status_code=404, detail=f"No se encontró el proceso {process_number}.")
    if not row.get("json_data"):
        raise HTTPException(status_code=404, detail="El proceso no tiene json_data.")
    if not empresa_allowed(row, empresa):
        raise HTTPException(
            status_code=403,
            detail="Miguitas no está habilitado para la empresa de este proceso (MIGUITAS_EMPRESAS).",
        )
    return row


@router.get("/health")
def miguitas_health():
    """Login contra Miguitas y rol de la cuenta (no expone el token)."""
    try:
        client = get_client()
        client.login()
    except MiguitasError as exc:
        raise _http_error(exc) from exc
    rol = (client.usuario or {}).get("rol")
    return {
        "ok": True,
        "rol": rol,
        "can_write": rol == "Operador",
        "base": client.base,
        "empresas_restricted": allowed_empresas() is not None,
    }


@router.get("/catalog")
def miguitas_catalog(force: bool = Query(False), empresa: Optional[str] = Query(None)):
    allowed = allowed_empresas()
    if allowed is not None and not (str(empresa or "").isdigit() and int(empresa) in allowed):
        raise HTTPException(
            status_code=403,
            detail="Miguitas no está habilitado para esa empresa (MIGUITAS_EMPRESAS).",
        )
    try:
        if force:
            invalidate_catalog_cache()
        return load_catalog(force=force)
    except MiguitasError as exc:
        raise _http_error(exc) from exc


@router.get("/proceso/{process_number}")
def miguitas_proceso(
    process_number: int,
    empresa: Optional[str] = Query(None),
    use_history: bool = Query(True),
    regenerate: bool = Query(False, description="Si true, ignora las ediciones guardadas."),
):
    """Preview: matchea cada comprobante contra Miguitas y aplica las ediciones guardadas."""
    row = _process_row(process_number, empresa)
    saved: Dict[int, Dict[str, Any]] = {}
    draft_error = False
    if regenerate is not True:
        try:
            saved = mig_drafts.load_draft(row)
        except Exception:  # noqa: BLE001 — sin ediciones guardadas el preview igual sirve
            logger.exception("miguitas: no se pudieron leer las ediciones pn=%s", process_number)
            draft_error = True
    try:
        prev = mig_export.preview_process(row, overrides=saved, use_history=use_history)
    except MiguitasError as exc:
        raise _http_error(exc) from exc
    for comp in prev["comprobantes"]:
        comp["saved"] = saved.get(comp["index"])
    return {
        "process_number": process_number,
        "empresa": empresa,
        "draft_error": draft_error,
        **prev,
    }


@router.put("/proceso/{process_number}/draft")
def miguitas_save_draft(process_number: int, body: DraftRequest):
    """Autosave: guarda las ediciones del operador. No escribe en Miguitas."""
    row = _process_row(process_number, body.empresa)
    try:
        saved_at = mig_drafts.save_draft(
            row, [c.model_dump(exclude_unset=True) for c in body.comprobantes]
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("miguitas: no se pudieron guardar las ediciones pn=%s", process_number)
        raise HTTPException(status_code=503, detail="No se pudieron guardar los cambios.") from exc
    return {"ok": True, "saved_at": saved_at}


def with_saved_draft(body: ImportRequest) -> ImportRequest:
    """Import sin pantalla (MCP): suma las ediciones guardadas, que son las que mostró el preview.

    Mandan los overrides explícitos. Sin ``only``, no se envían excluidos ni borrados.
    """
    row = _process_row(body.process_number, body.empresa)
    try:
        saved = mig_drafts.load_draft(row)
    except Exception as exc:  # noqa: BLE001 — no importar algo distinto de lo que se mostró
        logger.exception("miguitas: no se pudieron leer las ediciones pn=%s", body.process_number)
        raise HTTPException(status_code=503, detail="No se pudieron leer los cambios guardados.") from exc
    if not saved:
        return body
    explicit = _overrides_by_index(body.comprobantes)
    merged = [
        ComprobanteOverride(**{**saved.get(i, {}), **explicit.get(i, {}), "index": i})
        for i in sorted({*saved, *explicit})
    ]
    only = body.only
    if only is None:
        skip = {i for i, e in saved.items() if e.get("excluded") or e.get("removed")}
        if skip:
            only = [i for i in range(len(mig_export.drafts_from_process_row(row))) if i not in skip]
    return body.model_copy(update={"comprobantes": merged, "only": only})


@router.post("/proceso/{process_number}/preview")
def miguitas_proceso_preview(process_number: int, body: ImportRequest):
    """Preview con correcciones del operador (mismo formato que el import)."""
    row = _process_row(process_number, body.empresa)
    try:
        prev = mig_export.preview_process(row, overrides=_overrides_by_index(body.comprobantes))
    except MiguitasError as exc:
        raise _http_error(exc) from exc
    return {"process_number": process_number, "empresa": body.empresa, **prev}


@router.post("/import")
def miguitas_import(body: ImportRequest):
    """Crea las facturas en Miguitas. Requiere ``confirm=true``."""
    if not body.confirm:
        raise HTTPException(status_code=400, detail="confirm=true es obligatorio para importar.")
    row = _process_row(body.process_number, body.empresa)
    try:
        result = mig_export.import_process(
            row,
            confirm=True,
            overrides=_overrides_by_index(body.comprobantes),
            only=body.only,
        )
    except MiguitasError as exc:
        raise _http_error(exc) from exc
    return _notify_facturia(body, result)


def _notify_facturia(body: ImportRequest, result: Dict[str, Any]) -> Dict[str, Any]:
    """Avisa a FacturIA (erp-imports webhook) como el import Odoo. Nunca tumba el import."""
    if body.import_id is None or not (body.token or "").strip():
        return result
    try:
        from facturia_matching.facturia.erp_import_webhook import notify_erp_import_webhook

        webhook = notify_erp_import_webhook(
            import_id=body.import_id, token=str(body.token).strip(), import_result=result
        )
        return {**result, "facturia_webhook": webhook}
    except Exception:  # noqa: BLE001
        logger.warning("miguitas: callback FacturIA falló", exc_info=True)
        return result
