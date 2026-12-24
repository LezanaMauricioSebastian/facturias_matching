"""Cuerpos de tools MCP Holistor. server.py los registra y conserva ASGI/OAuth."""

from __future__ import annotations

import base64
from typing import Any, Dict, List, Optional

from facturia_matching.mcp.api_client import MatchingApiError


def _api():
    from facturia_matching.mcp import server as _srv

    return _srv._api()


def _err(exc: Exception) -> Dict[str, Any]:
    from facturia_matching.mcp import server as _srv

    return _srv._err(exc)


def _optional_session_company_int() -> Optional[int]:
    from facturia_matching.mcp.session_company import session_company_id

    raw = session_company_id()
    if not raw:
        return None
    try:
        val = int(str(raw).strip())
        return val if val > 0 else None
    except ValueError:
        return None


def resolve_holistor_plan_for_mcp(
    empresa: Optional[str] = None,
    plan: Optional[str] = None,
):
    """Resuelve ``(record, company_id, error_payload)`` con precedencia:
    ``plan`` explícito > plan activo elegido en sesión MCP > ``empresa``.
    """
    from facturia_matching.mcp.session_company import (
        get_active_holistor_plan,
        get_default_active_holistor_plan,
    )
    from facturia_matching.padron.holistor.plan_selection import resolve_plan_selection

    cid = _optional_session_company_int()
    cid_str = str(cid) if cid is not None else None
    who = (empresa or "").strip()
    want_plan = (plan or "").strip()
    active = None
    if who and not want_plan:
        active = get_active_holistor_plan(who, company_id=cid_str)
    elif not who and not want_plan:
        default_active = get_default_active_holistor_plan(company_id=cid_str)
        if default_active is not None:
            who, active = default_active
    rec, err = resolve_plan_selection(
        empresa=who,
        plan=want_plan,
        company_id=cid,
        active_plan=active,
    )
    return rec, cid, err


def tool_list_holistor_planes(empresa: Optional[str] = None) -> Dict[str, Any]:
    """
    Lista los planes de cuentas Holistor disponibles (integraciones Google Sheets
    de FacturIA del cliente y respaldo offline), indicando cuál está activo/en uso.

    Muestra nombre de integración, empresa, slug, hoja, cantidad de cuentas,
    ejemplos de primeras cuentas imputables y cuentas de sistema detectadas
    (IVA, Mercaderías, Proveedores).

    Llamalo cuando el usuario pida ver los planes disponibles o diga que el plan
    usado para una empresa es incorrecto.
    """
    from facturia_matching.mcp.session_company import (
        list_active_holistor_plans,
        prune_active_holistor_plans,
    )

    cid = _optional_session_company_int()
    cid_str = str(cid) if cid is not None else None
    try:
        data = _api().holistor_planes(
            empresa=(empresa or "").strip() or None,
            company_id=cid,
            include_summary=True,
        )
    except MatchingApiError as exc:
        return _err(exc)

    raw_planes = list(data.get("planes") or []) if isinstance(data, dict) else []
    if not (empresa or "").strip():
        valid_tokens = {
            str(p.get("name") or "") for p in raw_planes if p.get("name")
        } | {str(p.get("slug") or "") for p in raw_planes if p.get("slug")}
        active_map = prune_active_holistor_plans(valid_tokens, company_id=cid_str)
    else:
        active_map = list_active_holistor_plans(company_id=cid_str)

    # Contar cuántos planes tiene cada empresa para detectar default único.
    counts_by_emp: Dict[str, int] = {}
    for p in raw_planes:
        emp = str(p.get("empresa") or p.get("slug") or "")
        counts_by_emp[emp] = counts_by_emp.get(emp, 0) + 1

    planes_out: List[Dict[str, Any]] = []
    for p in raw_planes:
        item = dict(p)
        emp = str(item.get("empresa") or item.get("slug") or "")
        name = str(item.get("name") or "")
        slug = str(item.get("slug") or "")
        matched_empresas = [
            k
            for k, chosen in active_map.items()
            if chosen.casefold() in (name.casefold(), slug.casefold())
        ]
        selected_manual = bool(matched_empresas)
        sole_default = (emp not in active_map) and (counts_by_emp.get(emp, 0) == 1)
        item["activo"] = selected_manual or sole_default
        item["seleccionado_manual"] = selected_manual
        if matched_empresas:
            item["activo_para_empresas"] = matched_empresas
        planes_out.append(item)

    out: Dict[str, Any] = {
        "ok": True,
        "empresa_filtro": (empresa or "").strip() or None,
        "count": len(planes_out),
        "planes": planes_out,
        "activos": active_map,
        "next_step": (
            "Mostrá los planes con nombre, empresa, hoja, cantidad de cuentas, "
            "ejemplos, cuentas de sistema y cuál está activo. Si el contador "
            "elige otro, llamá select_holistor_plan(empresa=..., plan=...)."
        ),
    }
    if not planes_out:
        from facturia_matching.padron.holistor.plan_selection import configure_plan_guidance

        guidance = configure_plan_guidance((empresa or "").strip())
        out["configure_url"] = (
            (data.get("configure_url") if isinstance(data, dict) else None)
            or guidance["configure_url"]
        )
        out["expected_name"] = (
            (data.get("expected_name") if isinstance(data, dict) else None)
            or guidance["expected_name"]
        )
        out["next_step"] = (
            (data.get("next_step") if isinstance(data, dict) else None)
            or guidance["next_step"]
        )
    return out


def tool_select_holistor_plan(
    empresa: str = "",
    plan: str = "",
) -> Dict[str, Any]:
    """
    Elige y guarda el plan de cuentas Holistor activo para una empresa en esta
    sesión MCP. Devuelve las cuentas de sistema resueltas (IVA, Mercaderías,
    Proveedores), cuentas frecuentes (Caja, Banco, Tarjeta, Acreedores, Gastos)
    y resumen de capítulos para evitar búsquedas repetidas.
    """
    from facturia_matching.mcp.session_company import set_active_holistor_plan
    from facturia_matching.padron.holistor.plan_integrations import (
        list_planes,
        matching_planes_for_empresa,
        resolve_plan,
        slugify,
    )
    from facturia_matching.padron.holistor.plan_selection import (
        configure_plan_guidance,
        needs_empresa_payload,
        needs_plan_payload,
    )
    from facturia_matching.padron.holistor.plan_source import invalidate_plan_cache
    from facturia_matching.padron.holistor.plan_summary import summarize_plan

    cid = _optional_session_company_int()
    cid_str = str(cid) if cid is not None else None
    want_plan = (plan or "").strip()
    who = (empresa or "").strip()
    all_planes = list_planes(company_id=cid)

    if not want_plan:
        if who:
            matches = matching_planes_for_empresa(who, all_planes)
            if not matches:
                return needs_empresa_payload(who, company_id=cid)
            return needs_plan_payload(empresa=who, candidates=matches, company_id=cid)
        return needs_plan_payload(empresa=who, candidates=all_planes, company_id=cid)

    rec = resolve_plan(want_plan, company_id=cid, planes=all_planes)
    if rec is None:
        matches = matching_planes_for_empresa(who, all_planes) if who else []
        if who and not matches:
            return needs_empresa_payload(who, company_id=cid)
        payload = needs_plan_payload(
            empresa=who,
            plan=want_plan,
            candidates=matches or all_planes,
            company_id=cid,
        )
        if not matches:
            guidance = configure_plan_guidance(who or want_plan)
            payload["configure_url"] = guidance["configure_url"]
            payload["expected_name"] = guidance["expected_name"]
            payload["next_step"] = guidance["next_step"]
        return payload

    target_empresa = slugify(who) if who else str(rec.get("empresa") or rec["slug"])
    chosen_name = str(rec.get("name") or rec["slug"])
    set_active_holistor_plan(target_empresa, chosen_name, company_id=cid_str)
    invalidate_plan_cache(str(rec.get("slug") or ""))
    summary = summarize_plan(rec, company_id=cid, include_details=True)
    return {
        "ok": True,
        "empresa": target_empresa,
        "plan": chosen_name,
        "slug": str(rec.get("slug") or ""),
        "hoja": summary.get("hoja") or "",
        "cuentas_total": summary.get("cuentas_total", 0),
        "cuentas_imputables": summary.get("cuentas_imputables", 0),
        "cuentas_sistema": summary.get("cuentas_sistema") or {},
        "cuentas_sistema_detalle": summary.get("cuentas_sistema_detalle") or {},
        "cuentas_frecuentes": summary.get("cuentas_frecuentes") or [],
        "capitulos": summary.get("capitulos") or [],
        "ejemplos": summary.get("ejemplos") or [],
        "message": (
            f"Plan activo para {target_empresa}: {chosen_name}. "
            "Ya tenés cuentas_sistema_detalle, cuentas_frecuentes y capitulos en esta respuesta."
        ),
        "next_step": (
            "Usá cuentas_sistema_detalle y cuentas_frecuentes directamente sin buscarlas una por una. "
            "Si necesitás otras cuentas, llamá search_holistor_cuenta(queries=[...], empresa="
            + target_empresa
            + ") en una sola llamada. Para generar el asiento, llamá armar_asiento_holistor "
            "o export_holistor_asientos. Al contador decile que armás el asiento."
        ),
    }


def tool_export_holistor_asientos(
    rows: Optional[list] = None,
    process_number: Optional[int] = None,
    year_month: Optional[str] = None,
    numero_asiento: int = 1,
    leyenda: Optional[str] = None,
    empresa: Optional[str] = None,
    plan: Optional[str] = None,
    padron_rows: Optional[list] = None,
    proveedores_cuenta: Optional[str] = None,
    iva_cuenta: Optional[str] = None,
    default_cuenta: Optional[str] = None,
    include_xlsx: bool = True,
) -> Dict[str, Any]:
    """
    Arma el asiento resumen Holistor (Importar → Asientos) para cualquier estudio.

    Pasá ``rows`` (facturas del período) y preferí ``padron_rows`` con el mapeo
    proveedor→cuenta del estudio:
      [{cuit, razon_social, cuenta_cod, cuenta_nombre}, ...]

    Sin ``year_month`` arma **todos** los meses de ``rows`` en un solo XLSX
    (varios asientos). Solo pasá ``year_month=YYYY-MM`` si pedís un mes.

    Notas de crédito: en cada row poné ``tipo_comprobante="Nota de Crédito"``
    o ``es_nc=true`` (montos en positivo). Si mandás montos negativos, también
    se tratan como NC, sin doble inversión.

    ``empresa`` y/o ``plan`` eligen el plan de cuentas (integración Sheets de
    FacturIA, p. ej. ``plan_cuentas_tambo``). Si pasás ``plan`` toma precedencia;
    si se eligió un plan con ``select_holistor_plan`` para esa empresa, se usa
    ese. Si falta o es ambiguo, no armes el Excel: devolvé la lista y ``decir``.
    Al contador decile solo ``decir``, en español. No menciones needs_empresa
    ni needs_plan.

    Sin ``padron_rows`` usa el padrón default del server (package/env) si existe.
    Con ``include_xlsx=true`` (default) devolvé ``xlsx_base64`` listo para que el
    contador lo baje y lo suba en Holistor Útiles → Importar → Asiento.

    Mostrá siempre las ``lines`` (Debe / Haber) y los totales; un solo
    ``download_url`` corto. Al contador: markdown
    ``[Descargar Excel](<download_url>)`` — NUNCA la URL cruda.
    En el chat, cada cuenta es código (cuenta_nombre). El
    Excel no lleva esos paréntesis: Cuenta Cód. es solo el código.
    No armes planillas inventadas ni secciones de “sin clasificar” como entregable:
    el entregable es el XLSX de asiento (hojas Asientos + Tipos de asiento).
    """
    from facturia_matching.padron.holistor.asientos_export import (
        build_preview_payload,
        holistor_asiento_filename,
        lines_to_xlsx_bytes,
    )
    from facturia_matching.padron.holistor.holistor_asientos import (
        build_asiento_resumen_compras,
        resolve_padron,
    )

    classified: List[Any] = list(rows or [])
    if not classified and process_number is not None:
        try:
            from facturia_matching.mcp.tools_upload import resolve_session_empresa

            data = _api().get_proceso(
                int(process_number),
                empresa=resolve_session_empresa(empresa),
                excel_user=True,
            )
        except MatchingApiError as exc:
            return _err(exc)
        classified = list(data.get("rows") or []) if isinstance(data, dict) else []
    if not classified:
        return {
            "ok": False,
            "error": "Pasá rows (facturas) o process_number. Para matching real, también padron_rows.",
        }

    rec, cid, err = resolve_holistor_plan_for_mcp(empresa=empresa, plan=plan)
    if err is not None or rec is None:
        return err

    chosen_empresa = str(rec.get("empresa") or rec["slug"])
    chosen_plan = str(rec.get("name") or rec["slug"])

    padron = resolve_padron(
        padron_rows=padron_rows or None,
        use_default_file=True,
    )
    result = build_asiento_resumen_compras(
        classified,
        padron=padron,
        year_month=year_month,
        numero_asiento=int(numero_asiento or 1),
        leyenda=leyenda,
        proveedores_cuenta=proveedores_cuenta,
        iva_cuenta=iva_cuenta,
        default_cuenta=default_cuenta,
        empresa=chosen_empresa,
        plan=chosen_plan,
        company_id=cid,
    )
    payload = build_preview_payload(result)
    from facturia_matching.padron.holistor.asientos_export import apply_preview_number_format
    from facturia_matching.mcp.session_company import session_company_number_format
    from facturia_matching.persistence.number_format_settings import load_company_number_format

    company_for_fmt = cid or _optional_session_company_int()
    number_fmt = (
        load_company_number_format(company_for_fmt)
        if company_for_fmt
        else session_company_number_format()
    )
    payload = apply_preview_number_format(payload, number_fmt)
    payload["empresa"] = chosen_empresa
    payload["plan"] = chosen_plan
    payload["process_number"] = process_number
    payload["padron_size"] = len(padron)
    payload["padron_source"] = (
        "padron_rows" if padron_rows else ("default_file" if padron else "empty")
    )
    if include_xlsx:
        from facturia_matching.mcp.holistor_download import (
            DOWNLOAD_MARKDOWN_HINT,
            aviso_no_loop_por_mes,
            decir_asiento_listo,
            months_from_rows,
            publish_xlsx,
        )

        raw = lines_to_xlsx_bytes(result.lines)
        meses_raw = str((result.totals or {}).get("meses") or "")
        meses = [m.strip() for m in meses_raw.split(",") if m.strip()]
        if year_month and not meses:
            meses = [str(year_month).strip()]
        aviso = aviso_no_loop_por_mes(
            year_month=year_month,
            meses_en_resultado=meses,
            meses_en_preview=months_from_rows(classified),
        )
        fname = holistor_asiento_filename(
            fecha_s=(result.totals or {}).get("fecha"),
            year_month=year_month,
            meses=meses,
        )
        payload["xlsx_base64"] = base64.b64encode(raw).decode("ascii")
        payload["filename"] = fname
        payload.update(
            publish_xlsx(
                raw,
                fname,
                sheet_rows=[ln.as_dict() for ln in result.lines],
            )
        )

        payload["decir"] = decir_asiento_listo(year_month, meses=meses)
        payload["next_step"] = (
            (f"{aviso} " if aviso else "")
            + f"Decile el texto de decir y el único link del Excel. {DOWNLOAD_MARKDOWN_HINT} "
            "No armes un Excel por mes ni una tabla con un Bajar por mes. "
            "En el chat, cada cuenta es código (cuenta_nombre). "
            "El Excel no lleva esos paréntesis. "
            "Si balanced=true, ese archivo va a Holistor → Útiles → Importar → Asiento → Validar. "
            "No inventes otra planilla y no menciones un vencimiento."
        )
    else:
        payload["next_step"] = (
            "Mostrá lines y totales. Para el XLSX pedí include_xlsx=true "
            "o usá armar_asiento_holistor(preview_id=...)."
        )
    return payload
