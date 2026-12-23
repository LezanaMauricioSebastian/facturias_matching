"""Holistor: planes de cuentas y asiento resumen."""

import io
import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/padron-excel", tags=["padron-excel"])


class HolistorAsientoRequest(BaseModel):
    """Filas clasificadas (gastos) → asiento resumen Holistor.

    Padrón por estudio: preferí ``padron_rows`` (inline). Si no, path/env/package.
    """

    rows: List[Dict[str, Any]] = Field(default_factory=list)
    padron_rows: List[Dict[str, Any]] = Field(default_factory=list)
    year_month: Optional[str] = None  # YYYY-MM
    numero_asiento: int = 1
    tipo_cod: Optional[str] = None
    leyenda: Optional[str] = None
    proveedores_cuenta: Optional[str] = None
    iva_cuenta: Optional[str] = None
    default_cuenta: Optional[str] = None
    empresa: Optional[str] = None
    plan: Optional[str] = None
    company_id: Optional[int] = None
    padron_path: Optional[str] = None
    format: str = "xlsx"  # xlsx | csv | json
    include_xlsx_base64: bool = False  # solo con format=json


def _holistor_plan_or_error(
    empresa: str = "",
    *,
    plan: str = "",
    company_id: Optional[int] = None,
):
    from facturia_matching.padron.holistor.plan_selection import (
        needs_empresa_payload,
        resolve_plan_selection,
    )
    from facturia_matching.padron.holistor.plan_source import materialize_plan

    rec, err = resolve_plan_selection(
        empresa=(empresa or "").strip(),
        plan=(plan or "").strip(),
        company_id=company_id,
    )
    if err is not None or rec is None:
        return None, None, err or needs_empresa_payload(empresa, company_id=company_id)
    path = materialize_plan(record=rec, company_id=company_id)
    if path is None:
        return None, None, needs_empresa_payload(plan or empresa, company_id=company_id)
    return rec, path, None


@router.get("/holistor/planes")
def holistor_planes(
    empresa: str = Query(""),
    company_id: Optional[int] = Query(None),
    include_summary: bool = Query(True),
):
    """Lista planes de cuentas disponibles (Sheets FacturIA o fallback local)."""
    from facturia_matching.padron.holistor.plan_integrations import list_planes
    from facturia_matching.padron.holistor.plan_selection import configure_plan_guidance
    from facturia_matching.padron.holistor.plan_summary import summarize_plan

    who = (empresa or "").strip()
    items = list_planes(company_id=company_id, empresa=who or None)
    if include_summary:
        planes = [summarize_plan(item, company_id=company_id) for item in items]
    else:
        planes = [
            {
                "name": str(item.get("name") or ""),
                "slug": str(item.get("slug") or ""),
                "empresa": str(item.get("empresa") or item.get("slug") or ""),
                "suffix": str(item.get("suffix") or ""),
                "label": str(item.get("label") or ""),
                "source": str(item.get("source") or ""),
                "integration_id": item.get("integration_id"),
                "spreadsheet_id": str(item.get("spreadsheet_id") or ""),
                "sheet_title": str(item.get("sheet_title") or ""),
                "sheet_gid": str(item.get("sheet_gid") or ""),
                "hoja": str(item.get("hoja") or ""),
            }
            for item in items
        ]
    out: Dict[str, Any] = {
        "ok": True,
        "count": len(planes),
        "empresa_filtro": who or None,
        "planes": planes,
    }
    if not planes:
        guidance = configure_plan_guidance(who)
        out["configure_url"] = guidance["configure_url"]
        out["expected_name"] = guidance["expected_name"]
        out["next_step"] = guidance["next_step"]
    return out


def _parse_queries_param(raw: str) -> List[str]:
    text = (raw or "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(item).strip() for item in parsed if str(item or "").strip()]
        except ValueError:
            pass
    return [part.strip() for part in text.split(",") if part.strip()]


@router.get("/holistor/plan-cuentas")
def holistor_plan_cuentas(
    q: str = Query(""),
    queries: str = Query(""),
    imputable_only: bool = Query(True),
    limit: int = Query(50, ge=1, le=500),
    empresa: str = Query(""),
    plan: str = Query(""),
    company_id: Optional[int] = Query(None),
):
    """Busca cuentas del plan de esa empresa/plan (uno o varios términos en una llamada)."""
    from facturia_matching.padron.holistor.plan_integrations import list_planes
    from facturia_matching.padron.holistor.plan_rows import imputable_accounts, plan_as_dicts
    from facturia_matching.padron.holistor.plan_search import suggest_codes, suggest_codes_multi

    who = (empresa or "").strip()
    want_plan = (plan or "").strip()
    if not who and not want_plan:
        empresas = [
            {
                "slug": item["slug"],
                "empresa": item.get("empresa") or item["slug"],
                "name": item.get("name") or "",
                "label": item["label"],
            }
            for item in list_planes(company_id=company_id)
        ]
        return {
            "ok": False,
            "needs_empresa": True,
            "empresas": empresas,
            "planes": empresas,
            "accounts": [],
            "count": 0,
            "message": "Elegí la empresa o plan de cuentas.",
        }
    rec, path, err = _holistor_plan_or_error(who, plan=want_plan, company_id=company_id)
    if err:
        return err

    terms = _parse_queries_param(queries)
    if terms:
        grouped = suggest_codes_multi(
            terms,
            limit=limit,
            path=path,
            imputable_only=imputable_only,
        )
        seen_codes: set[str] = set()
        merged: List[Dict[str, Any]] = []
        for items in grouped.values():
            for acc in items:
                code = str(acc.get("codigo") or "")
                if code and code not in seen_codes:
                    seen_codes.add(code)
                    merged.append(acc)
        return {
            "ok": True,
            "count": len(merged),
            "queries": terms,
            "results": grouped,
            "accounts": merged,
            "empresa": str((rec or {}).get("empresa") or who),
            "plan": str((rec or {}).get("name") or want_plan),
            "plan_path": str(path),
        }

    if q.strip():
        rows = suggest_codes(q, limit=limit, path=path, imputable_only=imputable_only)
    elif imputable_only:
        rows = imputable_accounts(path)[:limit]
    else:
        rows = plan_as_dicts(path)[:limit]
    return {
        "ok": True,
        "count": len(rows),
        "accounts": rows,
        "empresa": str((rec or {}).get("empresa") or who),
        "plan": str((rec or {}).get("name") or want_plan),
        "plan_path": str(path),
    }


def export_holistor_asiento_parts(
    body: HolistorAsientoRequest,
) -> tuple:
    """Arma el asiento sin HTTP.

    Devuelve ``(json_payload, raw_bytes, content_type, headers)``.
    JSON: payload y bytes en None. CSV/XLSX: payload None y los bytes.
    """
    import base64

    from facturia_matching.padron.holistor.asientos_export import (
        build_preview_payload,
        lines_to_csv_string,
        lines_to_xlsx_bytes,
    )
    from facturia_matching.padron.holistor.holistor_asientos import (
        build_asiento_resumen_compras,
        resolve_padron,
    )

    if not body.rows:
        raise HTTPException(400, "rows vacío")
    padron = resolve_padron(
        padron_rows=body.padron_rows or None,
        padron_path=body.padron_path,
        use_default_file=True,
    )
    resolved_plan_path = None
    if (body.plan or "").strip() or (body.empresa or "").strip():
        _rec, path, err = _holistor_plan_or_error(
            body.empresa or "",
            plan=body.plan or "",
            company_id=body.company_id,
        )
        if err is not None or path is None:
            raise HTTPException(400, detail=err)
        resolved_plan_path = path
    result = build_asiento_resumen_compras(
        body.rows,
        padron=padron,
        year_month=body.year_month,
        numero_asiento=body.numero_asiento,
        tipo_cod=body.tipo_cod,
        leyenda=body.leyenda,
        proveedores_cuenta=body.proveedores_cuenta,
        iva_cuenta=body.iva_cuenta,
        default_cuenta=body.default_cuenta,
        plan_path=resolved_plan_path,
        empresa=None if resolved_plan_path is not None else body.empresa,
        plan=None if resolved_plan_path is not None else body.plan,
        company_id=body.company_id,
    )
    balanced = "1" if result.balanced else "0"
    from facturia_matching.padron.holistor.asientos_export import holistor_asiento_filename

    meses_raw = str((result.totals or {}).get("meses") or "")
    meses = [m.strip() for m in meses_raw.split(",") if m.strip()]
    fname_xlsx = holistor_asiento_filename(
        fecha_s=(result.totals or {}).get("fecha"),
        year_month=body.year_month,
        meses=meses,
        ext="xlsx",
    )
    fname_csv = holistor_asiento_filename(
        fecha_s=(result.totals or {}).get("fecha"),
        year_month=body.year_month,
        meses=meses,
        ext="csv",
    )
    fmt = (body.format or "xlsx").strip().lower()
    if fmt == "json":
        payload = build_preview_payload(result)
        payload["padron_size"] = len(padron)
        if body.company_id:
            from facturia_matching.padron.holistor.asientos_export import apply_preview_number_format
            from facturia_matching.persistence.number_format_settings import (
                load_company_number_format,
            )

            payload = apply_preview_number_format(
                payload, load_company_number_format(body.company_id)
            )
        if body.include_xlsx_base64:
            raw = lines_to_xlsx_bytes(result.lines)
            payload["xlsx_base64"] = base64.b64encode(raw).decode("ascii")
            payload["filename"] = fname_xlsx
        return payload, None, "application/json", {}
    if fmt == "csv":
        data = lines_to_csv_string(result.lines).encode("utf-8")
        return (
            None,
            data,
            "text/csv",
            {
                "Content-Disposition": f'attachment; filename="{fname_csv}"',
                "X-Holistor-Balanced": balanced,
            },
        )
    raw = lines_to_xlsx_bytes(result.lines)
    return (
        None,
        raw,
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        {
            "Content-Disposition": f'attachment; filename="{fname_xlsx}"',
            "X-Holistor-Balanced": balanced,
            "X-Holistor-Warnings": str(len(result.warnings)),
        },
    )


@router.post("/holistor/asientos")
def holistor_asientos(body: HolistorAsientoRequest):
    """Arma el asiento resumen de compras y lo devuelve como XLSX/CSV/JSON."""
    payload, raw, ctype, headers = export_holistor_asiento_parts(body)
    if payload is not None:
        return payload
    return StreamingResponse(io.BytesIO(raw or b""), media_type=ctype, headers=headers)
