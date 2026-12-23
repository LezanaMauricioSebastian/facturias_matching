"""Maestros de Miguitas con cache en memoria (TTL ``MIGUITAS_CATALOG_TTL``)."""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional

from facturia_matching.infra.settings import miguitas_settings
from facturia_matching.miguitas.client import MiguitasClient, get_client

_cache: Dict[str, Any] = {"data": None, "at": 0.0}
_lock = threading.Lock()


def _ttl() -> float:
    return miguitas_settings().catalog_ttl


def invalidate_catalog_cache() -> None:
    with _lock:
        _cache["data"] = None
        _cache["at"] = 0.0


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
    with _lock:
        fresh = _cache["data"] is not None and (time.time() - _cache["at"]) < _ttl()
        if fresh and not force:
            return _cache["data"]
    data = fetch_catalog(get_client())
    with _lock:
        _cache["data"] = data
        _cache["at"] = time.time()
    return data
