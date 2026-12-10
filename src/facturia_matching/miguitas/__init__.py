"""Integración Miguitas Gastos: maestros por API, matching y alta de facturas.

Ver docs/miguitas.md. ``__init__`` no contiene lógica.
"""

from facturia_matching.miguitas.catalog import invalidate_catalog_cache, load_catalog
from facturia_matching.miguitas.client import (
    MiguitasClient,
    MiguitasError,
    MiguitasNotConfiguredError,
    get_client,
    reset_client,
)

__all__ = [
    "MiguitasClient",
    "MiguitasError",
    "MiguitasNotConfiguredError",
    "get_client",
    "reset_client",
    "load_catalog",
    "invalidate_catalog_cache",
]
