"""Cuerpos de tools MCP. server.py los registra y conserva ASGI/OAuth."""

from __future__ import annotations

import base64
import os
import time
from typing import Any, Dict, Optional, Tuple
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
from facturia_matching.mcp.preview import build_label_indexes, build_match_preview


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

def _odoo_company():
    from facturia_matching.mcp.session_company import require_odoo_company

    return require_odoo_company()


def tool_odoo_health() -> Dict[str, Any]:
    """Chequea el Odoo de la empresa de la sesión. No acepta un perfil a mano."""
    empresa, profile, gate = _odoo_company()
    if gate:
        return gate
    try:
        data = _api().odoo_health(empresa=empresa)
        return {"ok": True, "health": data, "empresa": empresa, "odoo_profile": profile}
    except MatchingApiError as exc:
        return _err(exc)


def tool_search_proveedor(query: str, limit: int = 20) -> Dict[str, Any]:
    """Busca proveedores en el Odoo de la empresa de la sesión. Mínimo 2 caracteres."""
    q = (query or "").strip()
    if len(q) < 2:
        return {"ok": False, "error": "query debe tener al menos 2 caracteres"}
    empresa, _profile, gate = _odoo_company()
    if gate:
        return gate
    try:
        data = _api().search_partners(q, limit=limit, empresa=empresa)
        return {"ok": True, "empresa": empresa, **(data if isinstance(data, dict) else {"result": data})}
    except MatchingApiError as exc:
        return _err(exc)


def tool_search_producto(query: str, limit: int = 20) -> Dict[str, Any]:
    """Busca productos en el Odoo de la empresa de la sesión. Mínimo 2 caracteres."""
    q = (query or "").strip()
    if len(q) < 2:
        return {"ok": False, "error": "query debe tener al menos 2 caracteres"}
    empresa, _profile, gate = _odoo_company()
    if gate:
        return gate
    try:
        data = _api().search_products(q, limit=limit, empresa=empresa)
        return {"ok": True, "empresa": empresa, **(data if isinstance(data, dict) else {"result": data})}
    except MatchingApiError as exc:
        return _err(exc)


def tool_search_diario(query: str, limit: int = 20) -> Dict[str, Any]:
    """Busca diarios del Odoo de la empresa de la sesión (nombre o id)."""
    q = (query or "").strip()
    if not q:
        return {"ok": False, "error": "query vacío"}
    empresa, _profile, gate = _odoo_company()
    if gate:
        return gate
    try:
        options = _api().get_options(empresa=empresa)
    except MatchingApiError as exc:
        return _err(exc)
    journals = options.get("journals") if isinstance(options, dict) else []
    folded = q.casefold()
    hits = []
    for item in journals or []:
        if not isinstance(item, dict) or item.get("id") is None:
            continue
        oid = str(item["id"]).strip()
        name = str(item.get("name") or item.get("label") or "").strip()
        if not oid:
            continue
        if oid == q or folded in name.casefold():
            hits.append({"id": oid, "name": name})
        if len(hits) >= max(1, int(limit or 20)):
            break
    return {"ok": True, "empresa": empresa, "journals": hits}


def tool_search_otros_impuestos(query: str = "", limit: int = 30) -> Dict[str, Any]:
    """
    Lista el desplegable Otros impuestos del Odoo de la sesión.
    IIBB, percepción e impuesto interno están acá, no en search_cuenta.
    query filtra por palabras (IIBB, Chaco, Interno). Vacío devuelve el
    principio del catálogo y el total. El nombre elegido va a
    assign_line_fields(otros_impuestos=ese nombre).
    """
    empresa, _profile, gate = _odoo_company()
    if gate:
        return gate
    try:
        options = _api().get_options(empresa=empresa)
    except MatchingApiError as exc:
        return _err(exc)
    from facturia_matching.mcp.preview import otros_candidates, otros_names_from_options

    catalog = otros_names_from_options(options if isinstance(options, dict) else None)
    cap = max(1, min(int(limit or 30), 80))
    matched = otros_candidates(catalog, query, limit=max(len(catalog), 1))
    # Sin coincidencias el modelo no puede adivinar: devolver el desplegable entero.
    if str(query or "").strip() and not matched:
        names = list(catalog)
        truncated = False
    else:
        names = matched[:cap]
        truncated = len(matched) > len(names)
    return {
        "ok": True,
        "empresa": empresa,
        "query": str(query or "").strip(),
        "total": len(catalog),
        "coincidencias": len(matched),
        "truncated": truncated,
        "nombres": names,
        "next_step": (
            "Elegí un nombre de la lista y pasalo tal cual a "
            "assign_line_fields(otros_impuestos=...). No uses search_cuenta para esto."
        ),
    }


def tool_search_cuenta(query: str, limit: int = 20) -> Dict[str, Any]:
    """Busca cuentas contables (nombre / código / id). IIBB y percepciones no son cuentas: usá search_otros_impuestos."""
    q = (query or "").strip()
    if len(q) < 1:
        return {"ok": False, "error": "query vacío"}
    empresa, _profile, gate = _odoo_company()
    if gate:
        return gate
    try:
        data = _api().search_accounts(q, limit=limit, empresa=empresa)
    except MatchingApiError as exc:
        return _err(exc)
    out: Dict[str, Any] = {"ok": True, "empresa": empresa}
    if isinstance(data, dict):
        out.update(data)
    else:
        out["result"] = data
    count = out.get("count")
    if count == 0 or not out.get("cuentas"):
        try:
            options = _api().get_options(empresa=empresa)
        except MatchingApiError:
            options = None
        from facturia_matching.mcp.preview import otros_candidates, otros_names_from_options

        catalog = otros_names_from_options(options if isinstance(options, dict) else None)
        nombres = otros_candidates(catalog, q, limit=20)
        if nombres:
            out["otros_impuestos"] = nombres
            out["nota"] = (
                "No hay cuentas con ese texto. Estos nombres son el desplegable "
                "Otros impuestos. Pasá uno tal cual a assign_line_fields(otros_impuestos=...)."
            )
    return out

