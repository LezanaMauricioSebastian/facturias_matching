"""Qué empresas de FacturIA pueden usar el destino Miguitas.

El servicio guarda **una** credencial de Miguitas. Si el mismo despliegue sirve a otras
empresas (Odoo, Excel…), ``MIGUITAS_EMPRESAS`` evita que un proceso ajeno se cargue en
Miguitas. Sin la variable no hay restricción (desarrollo / despliegue dedicado).
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional, Set

from facturia_matching.infra.settings import miguitas_settings
from facturia_matching.odoo.empresa_profile import empresa_odoo_profile_map
from facturia_matching.persistence.company_erp_credentials import (
    fetch_company_odoo_credential_map,
)


def allowed_empresas() -> Optional[Set[int]]:
    """Ids de empresa habilitados, o ``None`` si no hay restricción."""
    raw = miguitas_settings().empresas
    if not raw:
        return None
    return {int(x) for x in re.split(r"[\s,;]+", raw) if x.isdigit()}


def process_company_id(process_row: Dict[str, Any], empresa: Optional[Any] = None) -> Optional[int]:
    """Empresa del proceso según MySQL; el parámetro del request solo es respaldo."""
    for raw in (process_row.get("company_id"), empresa):
        if raw is not None and str(raw).strip().isdigit():
            return int(str(raw).strip())
    return None


def odoo_blocked(empresa: Optional[Any]) -> bool:
    """True si es una empresa de Miguitas sin Odoo propio.

    Sin esto caería al Odoo por defecto (Dinner). Tiene Odoo propio si está en el
    mapa empresa → perfil o cargó la integración (``company_erp_credentials``).
    """
    cid = str(empresa or "").strip()
    allowed = allowed_empresas()
    if not allowed or not cid.isdigit() or int(cid) not in allowed:
        return False
    if cid in empresa_odoo_profile_map():
        return False
    return not fetch_company_odoo_credential_map(cid)


def empresa_allowed(process_row: Dict[str, Any], empresa: Optional[Any] = None) -> bool:
    allowed = allowed_empresas()
    if allowed is None:
        return True
    cid = process_company_id(process_row, empresa)
    return cid is not None and cid in allowed
