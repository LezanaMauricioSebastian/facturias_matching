"""Empresa de la sesión FacturIA. El modelo no elige empresa ni perfil Odoo."""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from facturia_matching.odoo.empresa_profile import resolve_odoo_profile_from_empresa


def _facturia_api():
    from facturia_matching.mcp import server as _srv

    return _srv._facturia_api()


def session_company_id() -> Optional[str]:
    """company_id de GET /api/users/getuserdata. Vacío si no hay sesión."""
    try:
        raw = _facturia_api().session_company_id()
    except Exception:
        return None
    text = str(raw or "").strip()
    return text or None


def company_label(profile: Optional[str], empresa: Optional[str]) -> str:
    names = {"default": "Dinner", "aliare": "Aliare", "sudata": "Sudata"}
    name = names.get(str(profile or "").strip(), str(profile or "").strip() or "Odoo")
    if empresa:
        return f"{name} (empresa {empresa})"
    return name


def odoo_unconfigured_error(empresa: Optional[str]) -> Dict[str, Any]:
    if not empresa:
        return {
            "ok": False,
            "error": (
                "La sesión no tiene empresa. Entrá a FacturIA con un usuario "
                "de una empresa y volvé a conectar el MCP. No se elige la empresa a mano."
            ),
        }
    return {
        "ok": False,
        "empresa": empresa,
        "error": (
            f"La empresa {empresa} no tiene Odoo habilitado. "
            "No importo a otra empresa. CSV, planilla y Holistor siguen disponibles."
        ),
    }


def require_session_company() -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    cid = session_company_id()
    if not cid:
        return None, odoo_unconfigured_error(None)
    return cid, None


def require_odoo_company() -> Tuple[Optional[str], Optional[str], Optional[Dict[str, Any]]]:
    """(empresa, perfil del mapa, error). Sin mapa no hay fallback a Dinner."""
    cid, err = require_session_company()
    if err:
        return None, None, err
    profile = resolve_odoo_profile_from_empresa(cid)
    if not profile:
        return cid, None, odoo_unconfigured_error(cid)
    return cid, profile, None
