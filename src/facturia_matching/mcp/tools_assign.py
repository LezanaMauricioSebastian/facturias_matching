"""Tools MCP que editan el preview: línea, cabecera, cuenta y cuentas faltantes."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple, Union

from facturia_matching.mcp.api_client import MatchingApiError
from facturia_matching.mcp.confirm import ConfirmationError
from facturia_matching.mcp.preview_catalog import index_options
from facturia_matching.mcp.preview_destinations import DESTINATION_HOLISTOR
from facturia_matching.mcp.preview_otros import (
    canonical_otros_label,
    otros_candidates,
    otros_names_from_options,
    otros_slot_for_label,
)
from facturia_matching.mcp.preview_store import (
    _api,
    _err,
    _persist_preview_rows,
    _rebuild_preview_summary,
    _rows_for_comprobante,
    _store,
)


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
        from facturia_matching.domain.amounts import otros_impuesto_label_key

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
