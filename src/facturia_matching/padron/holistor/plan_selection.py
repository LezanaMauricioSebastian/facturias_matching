"""Qué plan Holistor corresponde a un pedido y qué preguntarle al contador si es ambiguo."""

from __future__ import annotations

from typing import Dict, Optional, Sequence, Tuple

from facturia_matching.padron.holistor.plan_integrations import (
    _PLAN_PREFIX,
    list_planes,
    matching_planes_for_empresa,
    resolve_plan,
    slugify,
)


def facturia_integrations_url() -> str:
    """URL de integraciones Google Sheets de FacturIA (override: ``FACTURIA_BASE_URL``)."""
    try:
        from facturia_matching.facturia.erp_import_webhook import resolve_facturia_base_url

        base = (resolve_facturia_base_url() or "").strip().rstrip("/")
    except Exception:
        base = ""
    if not base:
        base = "https://facturia.sudata.co"
    return f"{base}/client/facturias/integrations"


def configure_plan_guidance(empresa: str = "") -> Dict[str, str]:
    """Mensaje y URL de FacturIA para configurar un plan de cuentas faltante."""
    url = facturia_integrations_url()
    who = (empresa or "").strip()
    if who:
        norm = slugify(who)
        if norm.startswith(_PLAN_PREFIX):
            slug = norm[len(_PLAN_PREFIX):].strip("_") or "{empresa}"
        else:
            slug = norm or "{empresa}"
    else:
        slug = "{empresa}"
    expected_name = f"{_PLAN_PREFIX}{slug}"
    target_label = who or "otra empresa"
    msg = (
        f"Para usar el plan de {target_label} hay que crear una integración de Google Sheets "
        f"en {url} con el nombre {expected_name}. "
        "Después de guardarla, volvé a pedir list_holistor_planes (aparece sola, sin deploy)."
    )
    return {
        "configure_url": url,
        "expected_name": expected_name,
        "next_step": msg,
    }


def needs_plan_payload(
    *,
    empresa: str = "",
    plan: str = "",
    candidates: Optional[Sequence[Dict[str, object]]] = None,
    company_id: Optional[int | str] = None,
) -> Dict[str, object]:
    items = list(candidates) if candidates is not None else list_planes(company_id=company_id)
    planes_out = [
        {
            "name": str(item.get("name") or ""),
            "slug": str(item.get("slug") or ""),
            "empresa": str(item.get("empresa") or ""),
            "label": str(item.get("label") or ""),
            "hoja": str(item.get("hoja") or ""),
            "source": str(item.get("source") or ""),
        }
        for item in items
    ]
    who = (empresa or "").strip()
    want_plan = (plan or "").strip()
    if want_plan:
        error = f"No se encontró un único plan de cuentas para {want_plan}."
        decir = f"No encontré el plan {want_plan}. ¿Cuál de estos uso?"
    elif who:
        error = f"Hay más de un plan de cuentas para {who}. Elegí cuál usar."
        decir = f"Hay más de un plan para {who}. ¿Cuál uso para el asiento?"
    else:
        error = "Elegí qué plan de cuentas usar."
        decir = "Hay más de un plan de cuentas. ¿Cuál uso para el asiento?"
    out: Dict[str, object] = {
        "ok": False,
        "needs_plan": True,
        "empresa": who,
        "planes": planes_out,
        "error": error,
        "decir": decir,
        "message": (
            "Decile al contador solo el texto de decir y la lista, en español. "
            "No menciones needs_plan ni el nombre del tool. "
            "Cuando elija, llamá select_holistor_plan(empresa=..., plan=...) "
            "o reintentá con plan=<nombre>."
        ),
    }
    if not planes_out:
        guidance = configure_plan_guidance(who or want_plan)
        out["configure_url"] = guidance["configure_url"]
        out["expected_name"] = guidance["expected_name"]
        out["next_step"] = guidance["next_step"]
        out["message"] = guidance["next_step"]
        out["decir"] = (
            "Ese plan de cuentas no está cargado. "
            f"Hay que crear la integración {guidance['expected_name']} en FacturIA."
        )
    return out


def needs_empresa_payload(
    raw: str = "",
    *,
    company_id: Optional[int | str] = None,
) -> Dict[str, object]:
    items = list_planes(company_id=company_id)
    empresas = [
        {
            "slug": item["slug"],
            "empresa": item.get("empresa") or item["slug"],
            "name": item.get("name") or f"{_PLAN_PREFIX}{item['slug']}",
            "label": item["label"],
        }
        for item in items
    ]
    who = (raw or "").strip()
    if who:
        error = f"No hay plan de cuentas para {who}."
        decir = f"No hay plan de cuentas para {who}. ¿Cuál de estos uso?"
    else:
        error = "Falta la empresa del plan de cuentas."
        decir = "Para armar el asiento necesito el plan de cuentas. ¿Cuál uso?"
    out: Dict[str, object] = {
        "ok": False,
        "needs_empresa": True,
        "empresas": empresas,
        "planes": empresas,
        "error": error,
        "decir": decir,
        "message": (
            "Decile al contador solo el texto de decir y la lista, en español. "
            "No menciones needs_empresa, ni que vas a probar sin empresa, "
            "ni el nombre del tool. No armes el Excel hasta que elija."
        ),
    }
    if who or not empresas:
        guidance = configure_plan_guidance(who)
        out["configure_url"] = guidance["configure_url"]
        out["expected_name"] = guidance["expected_name"]
        out["next_step"] = guidance["next_step"]
        if not empresas:
            out["message"] = guidance["next_step"]
            out["decir"] = (
                "Todavía no hay un plan de cuentas cargado. "
                f"Hay que crear la integración {guidance['expected_name']} en FacturIA."
            )
    return out


def resolve_plan_selection(
    *,
    empresa: str = "",
    plan: str = "",
    company_id: Optional[int | str] = None,
    active_plan: Optional[str] = None,
) -> Tuple[Optional[Dict[str, object]], Optional[Dict[str, object]]]:
    """Resuelve el plan a usar con precedencia: ``plan`` > ``active_plan`` > ``empresa``.

    Devuelve ``(record, error_payload)``. Si falta empresa devuelve ``needs_empresa``;
    si hay varios planes para la misma empresa sin selección devuelve ``needs_plan``.
    """
    items = list_planes(company_id=company_id)
    want_plan = (plan or "").strip()
    who = (empresa or "").strip()

    if want_plan:
        rec = resolve_plan(want_plan, company_id=company_id, planes=items)
        if rec is not None:
            return rec, None
        return None, needs_plan_payload(
            empresa=who, plan=want_plan, candidates=items, company_id=company_id
        )

    if active_plan and str(active_plan).strip():
        rec = resolve_plan(str(active_plan).strip(), company_id=company_id, planes=items)
        if rec is not None:
            return rec, None

    if not who:
        return None, needs_empresa_payload("", company_id=company_id)

    matches = matching_planes_for_empresa(who, items)
    if len(matches) == 1:
        return matches[0], None
    if len(matches) > 1:
        return None, needs_plan_payload(
            empresa=who, candidates=matches, company_id=company_id
        )
    return None, needs_empresa_payload(who, company_id=company_id)
