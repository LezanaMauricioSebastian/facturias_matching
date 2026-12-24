"""Catálogo Odoo con el padrón como respaldo de rubros."""

from typing import Any, Dict, Optional, Tuple

from facturia_matching.odoo import catalog as odoo_catalog
from facturia_matching.padron.fiscal.postgres import padron_rubro_options


def get_catalog(
    force: bool = False, profile: Optional[str] = None
) -> Tuple[Optional[Dict[str, Any]], bool]:
    """``odoo.catalog.get_catalog``; si Odoo no tiene rubros, salen del padrón Postgres."""
    return odoo_catalog.get_catalog(force, profile, rubro_fallback=padron_rubro_options)
