"""Tool MCP de preview y menú de destinos."""

from __future__ import annotations

from typing import Any, Dict, Optional

from facturia_matching.mcp.preview import build_match_preview
from facturia_matching.mcp.preview_destinations import (
    destination_choices,
    DESTINATION_EXCEL,
    DESTINATION_HOLISTOR,
    DESTINATION_ODOO,
    next_step_after_confirm,
    parse_destination_choice,
)
from facturia_matching.mcp.preview_store import _err, _resolve_preview_labels, _store


def _preview_next_step(dest: str, close_hint: str) -> str:
    if dest == DESTINATION_HOLISTOR:
        return (
            "Mostrá summary.tabla_markdown (vista mes default; plano si lo pide). "
            "Preguntá si hay que reclasificar (assign_comprobante_cuenta); si no, no pasa nada. "
            "No llames confirm_invoice_preview. "
            "Con OK: UNA sola armar_asiento_holistor(preview_id=…) sin year_month "
            "(un Excel, un download_url corto). "
            "PROHIBIDO llamar una vez por mes o armar una tabla con Bajar por mes. "
            "year_month=YYYY-MM solo si el contador pide un mes. "
            "Mostrá lines, totales y el único link como "
            "[Descargar Excel](<download_url>) (nunca la URL cruda). "
            "En el chat, cada cuenta es código (cuenta_nombre). "
            "El Excel no lleva esos paréntesis."
        )
    if close_hint == "append_gastos_sheet":
        return (
            "Preguntá al contador si los datos son correctos. "
            "Si sí → confirm_invoice_preview y append_gastos_sheet."
        )
    if close_hint == "export_csv":
        return (
            "Preguntá al contador si los datos son correctos. "
            "Si sí → confirm_invoice_preview y export_csv."
        )
    return (
        "Preguntá al contador si los datos son correctos. "
        "Si sí → confirm_invoice_preview(preview_id). "
        "Si no → corregí / search_* y volvé a preview_invoice_match. "
        f"Tras confirm: {next_step_after_confirm(dest)}"
    )


def _preview_menu_without_destination(
    process_number: str,
    *,
    vista: str = "",
) -> Dict[str, Any]:
    """Resumen neutro + menú de destinos. No crea preview_id ni asume cierre."""
    pn = str(process_number or "").strip()
    if not pn:
        return destination_choices()
    overview = None
    try:
        from facturia_matching.mcp.tools_upload import (
            facturia_process_view,
            matching_proceso,
            resolve_session_empresa,
        )

        view = facturia_process_view(pn)
        rows = list(view.get("rows") or [])
        if not rows:
            empresa = resolve_session_empresa()
            payload, _err = matching_proceso(pn, empresa)
            if isinstance(payload, dict) and payload.get("found") is not False:
                rows = list(payload.get("rows") or [])
        if rows:
            from facturia_matching.mcp.preview_table import browse_process_overview

            overview = browse_process_overview(
                rows, process_number=pn, vista=vista or None
            )
    except Exception:
        overview = None
    return destination_choices(process_number=pn, overview=overview)


def tool_preview_invoice_match(
    process_number: str,
    destination: str = "",
    regenerate: bool = False,
    import_id: Optional[int] = None,
    token: Optional[str] = None,
    vista: str = "mes",
) -> Dict[str, Any]:
    """
    Carga el proceso FacturIA vía matching UI, resume matches/gaps y crea un preview_id.
    destination: odoo | csv | planilla | excel | holistor. Vacío: resumen neutro + menú
    (mostrá y preguntá destino; no asumas Odoo ni Holistor). No escribe en Odoo/Sheet.
    vista: mes (default, secciones por mes con filas reales) | plano (tabla estilo CSV).
    La empresa sale de la sesión.
    Opcional: import_id + token de init_erp_import / deep-link FacturIA (solo Odoo).
    """
    pn = str(process_number or "").strip()
    if not str(destination or "").strip():
        return _preview_menu_without_destination(pn, vista=vista)
    if not pn:
        return {
            "ok": False,
            "error": "Falta process_number (el id del proceso FacturIA ya OCR-eado).",
        }
    try:
        dest, close_hint = parse_destination_choice(destination)
    except ValueError as exc:
        if str(exc) == "ask":
            return _preview_menu_without_destination(pn, vista=vista)
        return _err(exc)

    from facturia_matching.mcp.session_company import require_session_company
    from facturia_matching.mcp.tools_upload import load_facturia_match_rows
    from facturia_matching.odoo.empresa_profile import resolve_odoo_profile_from_empresa

    empresa, gate = require_session_company()
    if gate:
        return gate
    profile = resolve_odoo_profile_from_empresa(empresa) or ""
    excel_user = dest in (DESTINATION_EXCEL, DESTINATION_HOLISTOR)
    proceso: Dict[str, Any] = {}
    rows: list = []
    from facturia_matching.mcp.tools_upload import (
        _READY_STATUSES,
        facturia_process_view,
        holistor_empty_block,
        matching_proceso,
    )

    view = facturia_process_view(pn)
    facturia_status = str(view.get("status") or "")
    facturia_rows = list(view.get("rows") or [])
    record = view.get("record")
    listed = view.get("records") if isinstance(view.get("records"), list) else None
    used_matching = False
    if dest == DESTINATION_ODOO:
        # La pantalla abre el proceso por el matching: ahí el CUIT ya es
        # partner_id de Odoo y el diario sale de la memoria. El listado deja
        # el nombre del OCR y no se puede importar.
        payload, err = matching_proceso(
            pn,
            empresa,
            regenerate=regenerate,
            excel_user=False,
        )
        if err:
            if not facturia_rows:
                return _err(Exception(err))
        elif isinstance(payload, dict):
            proceso = payload
            matched = list(payload.get("rows") or [])
            if matched and payload.get("found") is not False:
                rows = matched
                used_matching = True
                owner = payload.get("empresa") or payload.get("company_id")
                if owner is not None:
                    empresa = str(owner)
                owner_profile = resolve_odoo_profile_from_empresa(empresa) or ""
                if owner_profile:
                    profile = owner_profile
        if not rows and facturia_rows:
            rows = facturia_rows
    else:
        # Excel y Holistor siguen con el listado. El matching solo si no hay facturas.
        if facturia_rows:
            rows = facturia_rows
        elif dest == DESTINATION_HOLISTOR:
            blocked = holistor_empty_block(pn, record=record, records=listed)
            if blocked:
                return blocked
        if not rows:
            payload, err = matching_proceso(
                pn,
                empresa,
                regenerate=regenerate,
                excel_user=excel_user,
            )
            if err:
                if dest == DESTINATION_HOLISTOR:
                    rows = load_facturia_match_rows(pn)
                if not rows:
                    return _err(Exception(err))
            elif isinstance(payload, dict):
                proceso = payload
                rows = list(payload.get("rows") or [])
                owner = payload.get("empresa") or payload.get("company_id")
                if owner is not None:
                    empresa = str(owner)
                owner_profile = resolve_odoo_profile_from_empresa(empresa) or ""
                if owner_profile:
                    profile = owner_profile
                if not rows and dest == DESTINATION_HOLISTOR:
                    rows = load_facturia_match_rows(pn)
    if dest == DESTINATION_ODOO and not profile:
        who = empresa or "de la sesión"
        return {
            "ok": True,
            "ready": True,
            "process_number": pn,
            "destination": dest,
            "empresa": empresa,
            "facturia_status": facturia_status or None,
            "row_count": len(rows),
            "message": (
                f"El proceso {pn} tiene {len(rows)} filas. "
                f"La empresa {who} no tiene Odoo habilitado. "
                "No importo a otra empresa."
            ),
            "next_step": (
                "Ofrecé csv, planilla u holistor. "
                "No menciones variables de entorno ni archivos."
            ),
        }
    if not rows and facturia_status in _READY_STATUSES:
        return {
            "ok": True,
            "ready": True,
            "process_number": pn,
            "destination": dest,
            "empresa": empresa,
            "facturia_status": facturia_status,
            "row_count": 0,
            "message": (
                f"El proceso {pn} está en {facturia_status}. Está listo. "
                "Ni el listado ni el matching trajeron facturas. No es un período vacío."
            ),
            "next_step": _preview_next_step(dest, close_hint),
        }
    emp = empresa
    if dest == DESTINATION_HOLISTOR or (facturia_rows and not used_matching):
        label_indexes = {}
    else:
        label_indexes = _resolve_preview_labels(
            rows, empresa=emp if isinstance(emp, str) else None, odoo_profile=str(profile)
        )
    summary = build_match_preview(
        rows,
        process_number=pn,
        odoo_profile=str(profile),
        destination=dest,
        source=(proceso.get("source") if isinstance(proceso, dict) else None),
        label_indexes=label_indexes,
        vista=vista,
    )
    erp_id = import_id if import_id is not None else None
    erp_tok = (token or "").strip() or None
    rec = _store.create_preview(
        process_number=pn,
        rows=rows,
        summary=summary,
        empresa=emp if isinstance(emp, str) else None,
        odoo_profile=str(profile),
        erp_import_id=erp_id,
        erp_import_token=erp_tok,
        destination=dest,
    )
    return {
        "ok": True,
        "preview_id": rec.preview_id,
        "preview_expires_minutes": int(_store.preview_ttl_sec // 60),
        "process_number": pn,
        "destination": dest,
        "vista": summary.get("vista"),
        "odoo_profile": rec.odoo_profile,
        "empresa": rec.empresa,
        "row_count": len(rows),
        "erp_import_id": rec.erp_import_id,
        "erp_callback_bound": bool(rec.erp_import_id and rec.erp_import_token),
        "summary": summary,
        "next_step": _preview_next_step(dest, close_hint),
    }
