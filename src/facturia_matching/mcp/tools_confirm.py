"""Tools MCP de cierre: init ERP, confirmación del preview e import de borradores a Odoo."""

from __future__ import annotations

from typing import Any, Dict, Optional

from facturia_matching.mcp.api_client import MatchingApiError
from facturia_matching.mcp.confirm import ConfirmationError
from facturia_matching.mcp.facturia_client import extract_init_callback, FacturiaApiError
from facturia_matching.mcp.preview_destinations import (
    DESTINATION_HOLISTOR,
    next_step_after_confirm,
)
from facturia_matching.mcp.preview_otros import normalize_rows_for_odoo_import
from facturia_matching.mcp.preview_store import (
    _api,
    _err,
    _facturia_api,
    _reload_proceso_rows,
    _store,
)


def confirmed_process_rows(rec) -> list:
    """Filas del preview. Si el token vino de otra instancia, recarga y exige la misma firma."""
    from facturia_matching.mcp.confirm import rows_match_fingerprint

    rows = list(rec.rows or [])
    if not getattr(rec, "rows_pending_reload", False) and rows:
        return rows
    rows = _reload_proceso_rows(rec)
    if not rows_match_fingerprint(rows, rec.process_number, rec.fingerprint):
        raise ConfirmationError(
            "Las filas ya no son las del preview confirmado. "
            "Volvé a preview_invoice_match y confirmá de nuevo."
        )
    return rows


def tool_init_erp_import(process_id: str) -> Dict[str, Any]:
    """
    Llama FacturIA GET /api/process/{id}/erp-import/init (auth requerida).
    Devuelve import_id + token para avisar el webhook tras importar a Odoo.
    Pasá esos valores a preview_invoice_match o import_odoo_draft.
    """
    try:
        data = _facturia_api().erp_import_init(process_id)
    except FacturiaApiError as exc:
        return _err(exc)
    import_id, token = extract_init_callback(data)
    if import_id is None or not token:
        return {
            "ok": False,
            "error": "init OK pero no trajo import_id/token reconocibles",
            "raw": data,
            "hint": "Revisá el shape de la respuesta FacturIA y avisá al equipo.",
        }
    return {
        "ok": True,
        "process_id": str(process_id).strip(),
        "import_id": import_id,
        "token": token,
        "facturia_base": _facturia_api().base_url,
        "next_step": (
            "Usá import_id+token en preview_invoice_match o import_odoo_draft. "
            "Tras el draft, matching UI hace POST /api/erp-imports/webhook a FacturIA."
        ),
    }


def tool_confirm_invoice_preview(preview_id: str) -> Dict[str, Any]:
    """
    El contador confirmó que el preview está bien (Odoo / CSV / planilla).
    Devuelve confirmation_token de un solo uso para el tool de cierre.
    Holistor no usa este tool: armar_asiento_holistor(preview_id=...).
    """
    try:
        rec = _store.get_preview(preview_id)
        dest = str(getattr(rec, "destination", None) or "odoo")
        if dest == DESTINATION_HOLISTOR:
            return {
                "ok": True,
                "preview_id": preview_id,
                "destination": dest,
                "process_number": rec.process_number,
                "skipped_confirm": True,
                "message": (
                    "Holistor no pide confirm_invoice_preview. "
                    "El pedido ya es el OK."
                ),
                "next_step": (
                    "UNA sola llamada armar_asiento_holistor(preview_id="
                    f"{preview_id}) sin year_month (todos los meses en un Excel). "
                    "PROHIBIDO llamar una vez por mes o armar una tabla con Bajar por mes. "
                    "year_month=YYYY-MM solo si pide un mes. "
                    "Decí que estás armando el asiento. "
                    "Mostrá lines, totales y el único link como "
                    "[Descargar Excel](<download_url>) (nunca la URL cruda). "
                    "En el chat, cada cuenta es código (cuenta_nombre). "
                    "El Excel no lleva esos paréntesis."
                ),
            }
        token = _store.confirm(preview_id)
        rec = _store.get_preview(preview_id)
    except ConfirmationError as exc:
        return _err(exc)
    dest = str(getattr(rec, "destination", None) or "odoo")
    return {
        "ok": True,
        "preview_id": preview_id,
        "confirmation_token": token,
        "process_number": rec.process_number,
        "destination": dest,
        "confirm_expires_minutes": int(_store.confirm_ttl_sec // 60),
        "next_step": next_step_after_confirm(dest),
    }


def tool_import_odoo_draft(
    confirmation_token: str,
    skip_duplicates: bool = True,
    import_id: Optional[int] = None,
    token: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Importa a Odoo en estado borrador. Requiere confirmation_token de confirm_invoice_preview.
    Sin token válido → error (no se escribe nada).
    Si hay import_id+token (args o del preview vía init_erp_import), matching UI
    notifica FacturIA POST /api/erp-imports/webhook.
    """
    from facturia_matching.mcp.session_company import company_label, require_odoo_company

    try:
        dest = _store.bound_destination(confirmation_token)
    except ConfirmationError as exc:
        return _err(exc)
    if dest != "odoo":
        return _err(
            ConfirmationError(
                f"Este confirmation_token es destination={dest}, no odoo."
            )
        )

    empresa, profile, gate = require_odoo_company()
    if gate:
        return gate

    try:
        rec = _store.consume_for_import(
            confirmation_token, expected_destination="odoo"
        )
    except ConfirmationError as exc:
        return _err(exc)

    erp_id = import_id if import_id is not None else rec.erp_import_id
    erp_tok = (token or "").strip() or rec.erp_import_token

    try:
        rows = confirmed_process_rows(rec)
    except ConfirmationError as exc:
        return {
            "ok": False,
            "error": str(exc),
            "hint": "El token ya se consumió. Volvé a preview_invoice_match → confirm → import.",
            "process_number": rec.process_number,
        }
    except MatchingApiError as exc:
        return {
            "ok": False,
            "error": f"No se pudo recargar el proceso para importar: {exc}",
            "hint": "El token ya se consumió. Volvé a preview_invoice_match → confirm → import.",
            "process_number": rec.process_number,
        }

    rows = normalize_rows_for_odoo_import(rows)

    try:
        result = _api().import_odoo(
            rows,
            empresa=empresa,
            skip_duplicates=skip_duplicates,
            import_id=erp_id,
            token=erp_tok,
        )
    except MatchingApiError as exc:
        # Re-issue is not automatic; user must preview+confirm again.
        return {
            "ok": False,
            "error": str(exc),
            "hint": "El token ya se consumió. Volvé a preview_invoice_match → confirm → import.",
            "process_number": rec.process_number,
        }

    failure = _import_failure_message(result)
    if failure:
        return {
            "ok": False,
            "error": failure,
            "hint": "El token ya se consumió. Corregí el preview y volvé a confirmar antes de importar.",
            "process_number": rec.process_number,
            "empresa": empresa,
            "odoo_profile": profile,
            "target_state": "draft",
            "import_result": result,
        }

    created = _created_moves(result)
    if not created:
        existing = _existing_move_bits(result)
        if existing:
            detail = (
                "No se creó un borrador nuevo. Ya existía: " + "; ".join(existing) + "."
            )
        else:
            detail = "No se creó un borrador en Odoo."
        return {
            "ok": False,
            "error": detail,
            "process_number": rec.process_number,
            "empresa": empresa,
            "odoo_profile": profile,
            "target_state": "draft",
            "import_result": result,
        }

    label = company_label(profile, empresa)
    bits = []
    for move in created:
        doc = str(move.get("document_number") or "").strip()
        bits.append(f"{doc} id {move.get('id')}".strip())
    return {
        "ok": True,
        "process_number": rec.process_number,
        "empresa": empresa,
        "odoo_profile": profile,
        "target_state": "draft",
        "created_ids": [move.get("id") for move in created],
        "erp_import_id": erp_id,
        "facturia_webhook_requested": bool(erp_id and erp_tok),
        "import_result": result,
        "message": f"Borrador creado en {label}: {', '.join(bits)}.",
    }


def _created_moves(result: Any) -> list:
    created = result.get("created") if isinstance(result, dict) else None
    if not isinstance(created, list):
        return []
    moves = []
    for item in created:
        if isinstance(item, dict) and item.get("id"):
            moves.append(item)
        elif isinstance(item, int):
            moves.append({"id": item, "state": "draft"})
    return moves


def _existing_move_bits(result: Any) -> list:
    if not isinstance(result, dict):
        return []
    bits = []
    for key in ("updated_taxes", "skipped"):
        items = result.get(key) or []
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            mid = item.get("move_id") or item.get("id")
            doc = str(item.get("document_number") or "").strip()
            state = str(item.get("state") or "").strip()
            if not mid and not doc:
                continue
            piece = " ".join(
                part
                for part in (
                    doc,
                    f"id {mid}" if mid else "",
                    f"estado {state}" if state else "",
                )
                if part
            )
            bits.append(piece)
    return bits


def _import_failure_message(result: Any) -> Optional[str]:
    """HTTP 200 con ok false o errors no es un import exitoso."""
    if not isinstance(result, dict):
        return None
    errors = result.get("errors") or []
    if result.get("ok") is False:
        err = result.get("error")
        if err:
            return str(err)
        if errors:
            return _format_import_error(errors[0])
        return "El import a Odoo no se completó."
    if errors:
        return _format_import_error(errors[0])
    return None


def _format_import_error(item: Any) -> str:
    if isinstance(item, dict):
        doc = str(item.get("document_number") or "").strip()
        msg = str(item.get("error") or "").strip()
        if doc and msg:
            return f"{doc}: {msg}"
        return msg or doc or "El import a Odoo devolvió un error."
    text = str(item or "").strip()
    return text or "El import a Odoo devolvió un error."
