"""Empresa de la sesión FacturIA. El modelo no elige empresa ni perfil Odoo."""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from facturia_matching.infra.cache import TtlCache
from facturia_matching.odoo.empresa_profile import resolve_odoo_profile_from_empresa

_session_company_cache: TtlCache[str] = TtlCache("mcp.session_company", ttl=300.0)


def _facturia_api():
    from facturia_matching.mcp import server as _srv

    return _srv._facturia_api()


def session_company_id() -> Optional[str]:
    """company_id de GET /api/users/getuserdata (con cache TTL por cookie)."""
    from facturia_matching.mcp.auth_context import facturia_cookie_header

    cookie = facturia_cookie_header()
    if cookie:
        cached = _session_company_cache.get(cookie)
        if cached is not None:
            return cached
    try:
        raw = _facturia_api().session_company_id()
    except Exception:
        return None
    text = str(raw or "").strip()
    if cookie and text:
        _session_company_cache.set(cookie, text)
    return text or None


def session_company_number_format() -> Dict[str, str]:
    """Formato de números de la empresa de la sesión. Sin sesión: default FacturIA."""
    from facturia_matching.domain.number_format import DEFAULT_NUMBER_FORMAT
    from facturia_matching.mcp.auth_context import facturia_cookie_header
    from facturia_matching.persistence.number_format_settings import load_company_number_format

    try:
        if not facturia_cookie_header():
            return dict(DEFAULT_NUMBER_FORMAT)
        return load_company_number_format(session_company_id())
    except Exception:
        return dict(DEFAULT_NUMBER_FORMAT)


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


# Plan Holistor activo por (scope_sesion, empresa_slug) -> nombre del plan.
_ACTIVE_HOLISTOR_PLANS: Dict[Tuple[str, str], str] = {}


def _session_plan_scope(company_id: Optional[str] = None) -> str:
    from facturia_matching.mcp.auth_context import get_auth_context

    cid = str(company_id or "").strip() or (session_company_id() or "")
    ctx = get_auth_context()
    user = ctx.username if ctx else ""
    return f"{cid}:{user}" if (cid or user) else "default"


def _norm_empresa_key(empresa: str) -> str:
    from facturia_matching.padron.holistor.plan_integrations import slugify

    return slugify(empresa or "")


def set_active_holistor_plan(
    empresa: str,
    plan_name: str,
    *,
    company_id: Optional[str] = None,
) -> str:
    """Guarda el plan Holistor elegido para una empresa en la sesión MCP."""
    key = _norm_empresa_key(empresa)
    chosen = (plan_name or "").strip()
    if not key or not chosen:
        raise ValueError("empresa y plan son obligatorios")
    scope = _session_plan_scope(company_id=company_id)
    _ACTIVE_HOLISTOR_PLANS[(scope, key)] = chosen
    return chosen


def _is_excluded_active_plan(empresa_key: str, plan_name: str) -> bool:
    from facturia_matching.padron.holistor.plan_integrations import (
        _parse_plan_name_parts,
        is_plan_excluded,
    )

    slug, emp_slug, _ = _parse_plan_name_parts(plan_name)
    return is_plan_excluded(plan_name, slug=slug, empresa_slug=emp_slug or empresa_key)


def get_active_holistor_plan(
    empresa: str,
    *,
    company_id: Optional[str] = None,
) -> Optional[str]:
    """Plan Holistor activo para esa empresa en la sesión MCP, o None (limpia excluidos)."""
    key = _norm_empresa_key(empresa)
    if not key:
        return None
    scope = _session_plan_scope(company_id=company_id)
    chosen = _ACTIVE_HOLISTOR_PLANS.get((scope, key))
    if chosen and _is_excluded_active_plan(key, chosen):
        _ACTIVE_HOLISTOR_PLANS.pop((scope, key), None)
        return None
    return chosen


def list_active_holistor_plans(*, company_id: Optional[str] = None) -> Dict[str, str]:
    """Mapa ``{empresa_slug: plan_name}`` activo en esta sesión MCP (limpia excluidos)."""
    scope = _session_plan_scope(company_id=company_id)
    out: Dict[str, str] = {}
    for (sc, emp), plan in list(_ACTIVE_HOLISTOR_PLANS.items()):
        if sc != scope:
            continue
        if _is_excluded_active_plan(emp, plan):
            _ACTIVE_HOLISTOR_PLANS.pop((sc, emp), None)
            continue
        out[emp] = plan
    return out


def prune_active_holistor_plans(
    valid_plan_names: set[str],
    *,
    company_id: Optional[str] = None,
) -> Dict[str, str]:
    """Elimina de la sesión planes activos que ya no existen o fueron excluidos."""
    scope = _session_plan_scope(company_id=company_id)
    valid_cf = {str(v).casefold() for v in valid_plan_names if v}
    out: Dict[str, str] = {}
    for (sc, emp), plan in list(_ACTIVE_HOLISTOR_PLANS.items()):
        if sc != scope:
            continue
        if _is_excluded_active_plan(emp, plan) or plan.casefold() not in valid_cf:
            _ACTIVE_HOLISTOR_PLANS.pop((sc, emp), None)
            continue
        out[emp] = plan
    return out


def get_default_active_holistor_plan(
    *,
    company_id: Optional[str] = None,
) -> Optional[Tuple[str, str]]:
    """Si hay un único plan activo en la sesión MCP, devuelve ``(empresa, plan)``."""
    active = list_active_holistor_plans(company_id=company_id)
    if len(active) == 1:
        emp, plan = next(iter(active.items()))
        return emp, plan
    return None


def clear_active_holistor_plans() -> None:
    """Limpia selecciones activas y cache de company_id (útil en tests)."""
    _ACTIVE_HOLISTOR_PLANS.clear()
    _session_company_cache.clear()
