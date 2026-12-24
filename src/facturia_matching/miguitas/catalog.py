"""Maestros de Miguitas con cache en memoria (TTL ``MIGUITAS_CATALOG_TTL``)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from facturia_matching.infra.cache import TtlCache
from facturia_matching.infra.settings import miguitas_settings
from facturia_matching.miguitas.client import MiguitasClient, get_client

_CATALOG = "catalog"  # una sola cuenta de Miguitas por servicio
_cache: TtlCache[Dict[str, List[Dict[str, Any]]]] = TtlCache("miguitas.catalog")


def _ttl() -> float:
    return miguitas_settings().catalog_ttl


def invalidate_catalog_cache() -> None:
    _cache.clear()


def _active(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [r for r in rows if r.get("activo", True) is not False]


def fetch_catalog(client: MiguitasClient) -> Dict[str, List[Dict[str, Any]]]:
    return {
        "proveedores": _active(client.list_proveedores(activo=True)),
        "categorias": _active(client.list_maestro("categorias-gasto")),
        "centros_costo": _active(client.list_maestro("centros-costo")),
        "tipos_comprobante": _active(client.list_maestro("tipos-comprobante")),
        "alicuotas_iva": client.list_maestro("alicuotas-iva"),
    }


def load_catalog(
    force: bool = False, *, client: Optional[MiguitasClient] = None
) -> Dict[str, List[Dict[str, Any]]]:
    """Maestros de Miguitas. Un ``client`` explícito evita el cache (tests)."""
    if client is not None:
        return fetch_catalog(client)
    cached = None if force else _cache.get(_CATALOG, ttl=_ttl())
    if cached is not None:
        return cached
    data = fetch_catalog(get_client())
    _cache.set(_CATALOG, data)
    return data
