"""Qué empresas de FacturIA pueden usar el destino Miguitas.

El servicio guarda **una** credencial de Miguitas. Si el mismo despliegue sirve a otras
empresas (Odoo, Excel…), ``MIGUITAS_EMPRESAS`` evita que un proceso ajeno se cargue en
Miguitas. Sin la variable no hay restricción (desarrollo / despliegue dedicado).
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional, Set

from facturia_matching.infra.env import env_strip


def allowed_empresas() -> Optional[Set[int]]:
    """Ids de empresa habilitados, o ``None`` si no hay restricción."""
    raw = env_strip("MIGUITAS_EMPRESAS")
    if not raw:
        return None
    return {int(x) for x in re.split(r"[\s,;]+", raw) if x.isdigit()}


def process_company_id(process_row: Dict[str, Any], empresa: Optional[Any] = None) -> Optional[int]:
    """Empresa del proceso según MySQL; el parámetro del request solo es respaldo."""
    for raw in (process_row.get("company_id"), empresa):
        if raw is not None and str(raw).strip().isdigit():
            return int(str(raw).strip())
    return None


def empresa_allowed(process_row: Dict[str, Any], empresa: Optional[Any] = None) -> bool:
    allowed = allowed_empresas()
    if allowed is None:
        return True
    cid = process_company_id(process_row, empresa)
    return cid is not None and cid in allowed
