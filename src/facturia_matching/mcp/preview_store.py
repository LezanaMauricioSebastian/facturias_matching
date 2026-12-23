"""Acceso de las tools de preview al store, la API y las filas del proceso."""

from __future__ import annotations

from typing import Any, Dict

from facturia_matching.mcp.preview import build_match_preview
from facturia_matching.mcp.preview_destinations import DESTINATION_EXCEL, DESTINATION_HOLISTOR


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
