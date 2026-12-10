"""Cuerpos de tools MCP. server.py los registra y conserva ASGI/OAuth."""

from __future__ import annotations

import base64
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple, Union
from urllib.parse import urlparse

import requests

from facturia_matching.mcp.api_client import MatchingApiClient, MatchingApiError
from facturia_matching.mcp.confirm import ConfirmStore, ConfirmationError
from facturia_matching.mcp.facturia_client import (
    FacturiaApiClient,
    FacturiaApiError,
    coerce_process_number_meta,
    extract_init_callback,
    extract_process_number,
)
from facturia_matching.mcp.preview import (
    DESTINATION_EXCEL,
    DESTINATION_HOLISTOR,
    DESTINATION_ODOO,
    build_label_indexes,
    build_match_preview,
    index_options,
    canonical_otros_label,
    destination_choices,
    otros_candidates,
    next_step_after_confirm,
    normalize_rows_for_odoo_import,
    otros_names_from_options,
    otros_slot_for_label,
    parse_destination_choice,
)


def _api():
    from facturia_matching.mcp import server as _srv

    return _srv._api()


def _facturia_api():
    from facturia_matching.mcp import server as _srv

    return _srv._facturia_api()


def _err(exc: Exception) -> Dict[str, Any]:
    from facturia_matching.mcp import server as _srv

    return _srv._err(exc)


def _resolve_preview_labels(*args, **kwargs):
    from facturia_matching.mcp import server as _srv

    return _srv._resolve_preview_labels(*args, **kwargs)


def _persist_preview_rows(*args, **kwargs):
    from facturia_matching.mcp import server as _srv

    return _srv._persist_preview_rows(*args, **kwargs)


class _StoreProxy:
    def __getattr__(self, name: str):
        from facturia_matching.mcp import server as _srv

        return getattr(_srv._store, name)


_store = _StoreProxy()

def _rows_for_comprobante(rows: list, comprobante_idx: int) -> list:
    out = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        try:
            idx = int(row.get("__comprobante_idx") or 0)
        except (TypeError, ValueError):
            idx = 0
        if idx == int(comprobante_idx):
            out.append(row)
    return out


def _rebuild_preview_summary(rec) -> Dict[str, Any]:
    label_indexes = _resolve_preview_labels(
        rec.rows,
        empresa=rec.empresa if isinstance(rec.empresa, str) else None,
        odoo_profile=str(rec.odoo_profile or "default"),
    )
    prev = rec.summary if isinstance(getattr(rec, "summary", None), dict) else {}
    return build_match_preview(
        rec.rows,
        process_number=rec.process_number,
        odoo_profile=str(rec.odoo_profile or "default"),
        destination=str(getattr(rec, "destination", None) or "odoo"),
        label_indexes=label_indexes,
        vista=prev.get("vista"),
    )


def _reload_proceso_rows(rec) -> list:
    dest = str(getattr(rec, "destination", None) or "odoo")
    excel_user = dest in (DESTINATION_EXCEL, DESTINATION_HOLISTOR)
    from facturia_matching.mcp.tools_upload import (
        load_facturia_match_rows,
        resolve_session_empresa,
    )

    pn = str(rec.process_number or "")
    if dest == DESTINATION_HOLISTOR:
        facturia_rows = load_facturia_match_rows(pn)
        if facturia_rows:
            return facturia_rows
    empresa = resolve_session_empresa(rec.empresa if isinstance(rec.empresa, str) else None)
    try:
        proceso = _api().get_proceso(
            pn,
            empresa=empresa,
            odoo_profile=rec.odoo_profile,
            excel_user=excel_user,
        )
    except Exception:
        return load_facturia_match_rows(pn)
    rows = list(proceso.get("rows") or []) if isinstance(proceso, dict) else []
    if rows:
        return rows
    return load_facturia_match_rows(pn)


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


def _resolve_otros_label(rec, raw: str) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """Nombre canónico del catálogo, o un error con candidatos. No inventa impuestos."""
    label = str(raw or "").strip()
    if not label:
        return None, {"ok": False, "error": "Falta el nombre de otros_impuestos"}
    try:
        options = _api().get_options(empresa=rec.empresa, odoo_profile=rec.odoo_profile)
    except MatchingApiError as exc:
        return None, {
            "ok": False,
            "error": (
                "No pude leer el catálogo de otros impuestos "
                f"({exc}). No asigno un nombre que no esté en Odoo."
            ),
        }
    catalog = otros_names_from_options(options if isinstance(options, dict) else None)
    if not catalog:
        return None, {
            "ok": False,
            "error": (
                "El catálogo de otros impuestos está vacío. "
                "No asigno un nombre que no esté en Odoo."
            ),
        }
    canonical = canonical_otros_label(label, catalog)
    if canonical:
        return canonical, None
    candidatos = otros_candidates(catalog, label, limit=max(len(catalog), 1))
    if candidatos:
        lista = "; ".join(candidatos)
        error = (
            f"«{label}» no está en Otros impuestos. "
            f"Nombres del desplegable que coinciden: {lista}."
        )
        nombres = candidatos
    else:
        lista = "; ".join(catalog)
        error = (
            f"«{label}» no está en Otros impuestos y ninguna opción contiene esas palabras. "
            f"Catálogo completo ({len(catalog)}): {lista}."
        )
        nombres = list(catalog)
    return None, {
        "ok": False,
        "error": error,
        "candidatos": nombres,
        "nombres": nombres,
        "catalogo_total": len(catalog),
        "next_step": "Usá uno de esos nombres tal cual en assign_line_fields(otros_impuestos=...).",
    }


def tool_assign_line_fields(
    preview_id: str,
    line: int,
    product_id: Optional[str] = None,
    account_id: Optional[str] = None,
    otros_impuestos: Optional[str] = None,
    comprobante_idx: int = 0,
) -> Dict[str, Any]:
    """
    Asigna producto, cuenta y/u otros_impuestos a una línea del preview
    (line = 1, 2, 3… como en el resumen).
    Buscá antes con search_producto / search_cuenta. otros_impuestos es un
    nombre del desplegable (search_otros_impuestos), no una cuenta: IIBB,
    percepción e impuesto interno no salen de search_cuenta. Persiste la
    conversión y renueva el summary.
    Hay que volver a pedir confirmación al contador antes de importar.
    """
    try:
        rec = _store.get_preview(preview_id)
    except ConfirmationError as exc:
        return _err(exc)
    if product_id is None and account_id is None and otros_impuestos is None:
        return {"ok": False, "error": "Pasá product_id, account_id y/o otros_impuestos"}
    group = _rows_for_comprobante(rec.rows, comprobante_idx)
    if not group:
        return {
            "ok": False,
            "error": f"No hay líneas en comprobante_idx={comprobante_idx}",
        }
    if line < 1 or line > len(group):
        return {
            "ok": False,
            "error": f"line fuera de rango (1..{len(group)}) para este comprobante",
        }
    otros_label: Optional[str] = None
    otros_row: Optional[dict] = None
    otros_slot: Optional[int] = None
    if otros_impuestos is not None:
        otros_label, otros_err = _resolve_otros_label(rec, otros_impuestos)
        if otros_err:
            return otros_err
        otros_row, otros_slot, slot_err = otros_slot_for_label(
            group, line, otros_label or ""
        )
        if slot_err:
            return {"ok": False, "error": slot_err}

    target = group[line - 1]
    if product_id is not None:
        target["invoice_line_ids/product_id"] = str(product_id).strip()
    if account_id is not None:
        target["invoice_line_ids/account_id"] = str(account_id).strip()
    if otros_label and otros_row is not None and otros_slot:
        from facturia_matching.core.amounts import otros_impuesto_label_key

        otros_row[otros_impuesto_label_key(otros_slot)] = otros_label

    summary = _rebuild_preview_summary(rec)
    try:
        rec = _store.update_preview_rows(preview_id, rec.rows, summary)
    except ConfirmationError as exc:
        return _err(exc)
    persist_err = _persist_preview_rows(rec)
    return {
        "ok": True,
        "preview_id": preview_id,
        "comprobante_idx": comprobante_idx,
        "line": line,
        "product_id": product_id,
        "account_id": account_id,
        "otros_impuestos": otros_label,
        "saved_conversion": persist_err is None,
        "save_error": persist_err,
        "summary": summary,
        "next_step": (
            "Mostrá el summary actualizado. Si el contador OK → confirm_invoice_preview."
        ),
    }


def _resolve_catalog_ref(options: Any, raw: str, kind: str) -> Tuple[Optional[str], Optional[str]]:
    """Id del catálogo, o el nombre exacto. Vacío si no se pidió ese campo."""
    text = str(raw or "").strip()
    if not text:
        return None, None
    by_id = index_options(options if isinstance(options, list) else [])
    if text in by_id:
        return text, None
    folded = text.casefold()
    hits = [oid for oid, name in by_id.items() if str(name or "").casefold() == folded]
    if len(hits) == 1:
        return hits[0], None
    if len(hits) > 1:
        return None, f"«{text}» coincide con más de un {kind}. Pasá el id."
    return None, f"«{text}» no está en el catálogo de {kind}."


def tool_assign_comprobante_header(
    preview_id: str,
    comprobante_idx: int = 0,
    partner_id: str = "",
    journal_id: str = "",
    document_number: str = "",
) -> Dict[str, Any]:
    """
    Vincula el proveedor, el diario y/o el número de comprobante,
    igual que la pantalla de matching.
    partner_id y journal_id pueden ser el id (search_proveedor / search_diario)
    o el nombre exacto del catálogo. Se copian a todas las líneas de ese
    comprobante. document_number es el número AFIP (00027-00003587 o
    99999-99999999): se normaliza a punto de venta de 5 dígitos y número de 8,
    y se escribe en la cabecera. Las líneas siguientes que venían vacías siguen
    vacías (son el mismo comprobante). Hay que volver a pedir confirmación
    antes de importar.
    """
    want_partner = bool(str(partner_id or "").strip())
    want_journal = bool(str(journal_id or "").strip())
    want_doc = bool(str(document_number or "").strip())
    if not (want_partner or want_journal or want_doc):
        return {"ok": False, "error": "Pasá partner_id, journal_id y/o document_number"}
    normalized_doc = ""
    if want_doc:
        from facturia_matching.infra.normalization import normalize_comprobante_number

        normalized_doc = normalize_comprobante_number(document_number)
        if not re.fullmatch(r"\d{5}-\d{8}", normalized_doc or ""):
            return {
                "ok": False,
                "error": (
                    "El número de comprobante tiene que quedar como 00001-00000001 "
                    "(punto de venta de 5 dígitos y número de 8)."
                ),
            }
    try:
        rec = _store.get_preview(preview_id)
    except ConfirmationError as exc:
        return _err(exc)
    group = _rows_for_comprobante(rec.rows, comprobante_idx)
    if not group:
        return {
            "ok": False,
            "error": f"No hay líneas en comprobante_idx={comprobante_idx}",
        }
    resolved_partner = None
    resolved_journal = None
    if want_partner or want_journal:
        try:
            options = _api().get_options(empresa=rec.empresa, odoo_profile=rec.odoo_profile)
        except MatchingApiError as exc:
            return {
                "ok": False,
                "error": (
                    "No pude leer el catálogo de Odoo "
                    f"({exc}). No vinculo un proveedor ni un diario que no esté ahí."
                ),
            }
        catalog = options if isinstance(options, dict) else {}
        resolved_partner, partner_err = _resolve_catalog_ref(
            catalog.get("proveedores"), partner_id, "proveedor"
        )
        if partner_err:
            return {"ok": False, "error": partner_err}
        resolved_journal, journal_err = _resolve_catalog_ref(
            catalog.get("journals"), journal_id, "diario"
        )
        if journal_err:
            return {"ok": False, "error": journal_err}
    for i, row in enumerate(group):
        if resolved_partner:
            row["partner_id"] = resolved_partner
        if resolved_journal:
            row["journal_id"] = resolved_journal
        if normalized_doc:
            current = str(row.get("l10n_latam_document_number") or "").strip()
            if i == 0 or current:
                row["l10n_latam_document_number"] = normalized_doc
    summary = _rebuild_preview_summary(rec)
    try:
        rec = _store.update_preview_rows(preview_id, rec.rows, summary)
    except ConfirmationError as exc:
        return _err(exc)
    persist_err = _persist_preview_rows(rec)
    return {
        "ok": True,
        "preview_id": preview_id,
        "comprobante_idx": comprobante_idx,
        "partner_id": resolved_partner,
        "journal_id": resolved_journal,
        "document_number": normalized_doc or None,
        "saved_conversion": persist_err is None,
        "save_error": persist_err,
        "summary": summary,
        "next_step": (
            "Mostrá el summary actualizado. Si el contador OK → confirm_invoice_preview."
        ),
    }


def tool_fill_missing_accounts(
    preview_id: str,
    account_id: str,
    comprobante_idx: Optional[int] = None,
    only_missing: bool = True,
) -> Dict[str, Any]:
    """
    Aplica account_id a las líneas del preview (por defecto solo las que no tienen cuenta).
    comprobante_idx=None → todos los comprobantes. Usá search_cuenta antes si hace falta.
    """
    aid = str(account_id or "").strip()
    if not aid:
        return {"ok": False, "error": "Falta account_id"}
    try:
        rec = _store.get_preview(preview_id)
    except ConfirmationError as exc:
        return _err(exc)

    updated = 0
    for row in rec.rows or []:
        if not isinstance(row, dict):
            continue
        try:
            idx = int(row.get("__comprobante_idx") or 0)
        except (TypeError, ValueError):
            idx = 0
        if comprobante_idx is not None and idx != int(comprobante_idx):
            continue
        current = str(row.get("invoice_line_ids/account_id") or "").strip()
        if only_missing and current:
            continue
        row["invoice_line_ids/account_id"] = aid
        updated += 1

    summary = _rebuild_preview_summary(rec)
    try:
        rec = _store.update_preview_rows(preview_id, rec.rows, summary)
    except ConfirmationError as exc:
        return _err(exc)
    persist_err = _persist_preview_rows(rec)
    return {
        "ok": True,
        "preview_id": preview_id,
        "account_id": aid,
        "lines_updated": updated,
        "saved_conversion": persist_err is None,
        "save_error": persist_err,
        "summary": summary,
        "next_step": (
            "Mostrá el summary. Si falta producto → search_producto + assign_line_fields. "
            "Si faltan IIBB / percepción / interno → assign_line_fields(otros_impuestos=nombre del catálogo)."
        ),
    }


def tool_assign_comprobante_cuenta(
    preview_id: str,
    cuenta_cod: str,
    comprobante_idx: Optional[int] = None,
    comprobante_idxs: Optional[Union[List[int], str]] = None,
    cuenta_nombre: str = "",
) -> Dict[str, Any]:
    """
    Clasificación opcional: asigna cuenta Holistor a uno o más comprobantes del preview.
    Escribe cuenta_cod, cuenta_nombre e invoice_line_ids/account_id en todas las
    líneas de esos comprobantes (el asiento Holistor las toma como cuenta explícita).
    Pasá comprobante_idx (uno) o comprobante_idxs (lista / "1,5,7").
    Buscá el código con search_holistor_cuenta antes si hace falta.
    Si el contador no clasifica, no llames este tool.
    """
    cod = str(cuenta_cod or "").strip()
    if not cod:
        return {"ok": False, "error": "Falta cuenta_cod"}
    idxs: List[int] = []
    if comprobante_idxs is not None and str(comprobante_idxs).strip() != "":
        raw = comprobante_idxs
        if isinstance(raw, str):
            parts = [p.strip() for p in raw.replace(";", ",").split(",") if p.strip()]
            try:
                idxs = [int(p) for p in parts]
            except ValueError:
                return {
                    "ok": False,
                    "error": "comprobante_idxs debe ser una lista de enteros o '1,5,7'.",
                }
        elif isinstance(raw, list):
            try:
                idxs = [int(x) for x in raw]
            except (TypeError, ValueError):
                return {"ok": False, "error": "comprobante_idxs inválido."}
        else:
            return {"ok": False, "error": "comprobante_idxs inválido."}
    elif comprobante_idx is not None:
        idxs = [int(comprobante_idx)]
    else:
        return {
            "ok": False,
            "error": "Pasá comprobante_idx o comprobante_idxs (números # de la tabla).",
        }
    name = str(cuenta_nombre or "").strip()
    try:
        rec = _store.get_preview(preview_id)
    except ConfirmationError as exc:
        return _err(exc)

    wanted = set(idxs)
    updated_rows = 0
    touched = set()
    for row in rec.rows or []:
        if not isinstance(row, dict):
            continue
        try:
            idx = int(row.get("__comprobante_idx") or 0)
        except (TypeError, ValueError):
            idx = 0
        if idx not in wanted:
            continue
        row["cuenta_cod"] = cod
        row["invoice_line_ids/account_id"] = cod
        if name:
            row["cuenta_nombre"] = name
        updated_rows += 1
        touched.add(idx)
    missing = sorted(wanted - touched)
    if not touched:
        return {
            "ok": False,
            "error": f"No hay filas para comprobante_idx(s)={sorted(wanted)}",
        }
    summary = _rebuild_preview_summary(rec)
    try:
        rec = _store.update_preview_rows(preview_id, rec.rows, summary)
    except ConfirmationError as exc:
        return _err(exc)
    persist_err = _persist_preview_rows(rec)
    next_hol = (
        "Mostrá summary.tabla_markdown actualizado. "
        "Si el contador OK → armar_asiento_holistor(preview_id=...) sin year_month."
    )
    next_other = (
        "Mostrá el summary actualizado. Si el contador OK → confirm_invoice_preview."
    )
    dest = str(getattr(rec, "destination", None) or "")
    return {
        "ok": True,
        "preview_id": preview_id,
        "cuenta_cod": cod,
        "cuenta_nombre": name or None,
        "comprobante_idxs": sorted(touched),
        "comprobantes_faltantes": missing,
        "lines_updated": updated_rows,
        "saved_conversion": persist_err is None,
        "save_error": persist_err,
        "summary": summary,
        "next_step": next_hol if dest == DESTINATION_HOLISTOR else next_other,
    }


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
            from facturia_matching.mcp.preview import browse_process_overview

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

