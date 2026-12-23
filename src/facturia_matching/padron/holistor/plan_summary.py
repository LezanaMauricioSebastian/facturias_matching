"""Resumen de un plan Holistor: capítulos, cuentas frecuentes y de sistema."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Sequence

from facturia_matching.padron.holistor.plan_rows import (
    _fold,
    account_by_code,
    imputable_accounts,
    plan_as_dicts,
    role_code,
)
from facturia_matching.padron.holistor.plan_source import materialize_plan

_FREQUENT_ACCOUNT_KEYWORDS = (
    "iva credito fiscal",
    "mercader",
    "proveedor",
    "caja",
    "banco",
    "tarjeta",
    "acreedor",
    "deuda",
    "embalaje",
    "flete",
    "gastos varios",
    "servicios",
    "alquiler",
    "sueldo",
    "honorario",
)


def _system_accounts_detail(path: Path) -> Dict[str, Dict[str, str]]:
    out: Dict[str, Dict[str, str]] = {}
    for role in ("iva", "mercaderia", "proveedores"):
        code = role_code(role, path)
        acc = account_by_code(code, path) if code else None
        out[role] = {
            "codigo": code,
            "descripcion": str((acc or {}).get("descripcion") or ""),
        }
    return out


def _frequent_accounts(imp_rows: Sequence[Dict[str, object]], *, limit: int = 20) -> List[Dict[str, str]]:
    found: List[Dict[str, str]] = []
    seen: set[str] = set()
    for kw in _FREQUENT_ACCOUNT_KEYWORDS:
        for r in imp_rows:
            code = str(r.get("codigo") or "")
            if not code or code in seen:
                continue
            blob = _fold(f"{r.get('descripcion')} {r.get('alias')}")
            if kw in blob:
                seen.add(code)
                found.append(
                    {
                        "codigo": code,
                        "descripcion": str(r.get("descripcion") or ""),
                        "capitulo": str(r.get("capitulo") or ""),
                    }
                )
                break
        if len(found) >= limit:
            break
    return found


def _chapters_summary(imp_rows: Sequence[Dict[str, object]]) -> List[Dict[str, object]]:
    by_cap: Dict[str, List[Dict[str, object]]] = {}
    for r in imp_rows:
        cap = str(r.get("capitulo") or "").strip() or "Sin capítulo"
        by_cap.setdefault(cap, []).append(r)
    out: List[Dict[str, object]] = []
    for cap, rows in by_cap.items():
        out.append(
            {
                "capitulo": cap,
                "imputables": len(rows),
                "ejemplos": [
                    {"codigo": str(x.get("codigo") or ""), "descripcion": str(x.get("descripcion") or "")}
                    for x in rows[:4]
                ],
            }
        )
    return out


def summarize_plan(
    rec: Dict[str, object],
    *,
    company_id: Optional[int | str] = None,
    sample_size: int = 5,
    include_details: bool = False,
) -> Dict[str, object]:
    """Resumen de un plan: cantidad de cuentas, ejemplos y cuentas de sistema."""
    out: Dict[str, object] = {
        "name": str(rec.get("name") or ""),
        "slug": str(rec.get("slug") or ""),
        "empresa": str(rec.get("empresa") or rec.get("slug") or ""),
        "suffix": str(rec.get("suffix") or ""),
        "label": str(rec.get("label") or rec.get("name") or rec.get("slug") or ""),
        "source": str(rec.get("source") or ""),
        "integration_id": rec.get("integration_id"),
        "spreadsheet_id": str(rec.get("spreadsheet_id") or ""),
        "sheet_title": str(rec.get("sheet_title") or ""),
        "sheet_gid": str(rec.get("sheet_gid") or ""),
        "hoja": str(rec.get("hoja") or rec.get("sheet_title") or rec.get("filename") or ""),
    }
    path = materialize_plan(record=rec, company_id=company_id)
    if path is None:
        out.update(
            {
                "cuentas_total": 0,
                "cuentas_imputables": 0,
                "ejemplos": [],
                "cuentas_sistema": {"iva": "", "mercaderia": "", "proveedores": ""},
                "cuentas_sistema_detalle": {
                    "iva": {"codigo": "", "descripcion": ""},
                    "mercaderia": {"codigo": "", "descripcion": ""},
                    "proveedores": {"codigo": "", "descripcion": ""},
                },
                "error": "No se pudo leer la hoja ni un CSV local de respaldo.",
            }
        )
        return out
    all_rows = plan_as_dicts(path)
    imp_rows = imputable_accounts(path)
    sys_detail = _system_accounts_detail(path)
    out.update(
        {
            "cuentas_total": len(all_rows),
            "cuentas_imputables": len(imp_rows),
            "ejemplos": [
                {"codigo": str(r.get("codigo") or ""), "descripcion": str(r.get("descripcion") or "")}
                for r in imp_rows[: max(1, int(sample_size or 5))]
            ],
            "cuentas_sistema": {k: v["codigo"] for k, v in sys_detail.items()},
            "cuentas_sistema_detalle": sys_detail,
        }
    )
    if include_details:
        out["capitulos"] = _chapters_summary(imp_rows)
        out["cuentas_frecuentes"] = _frequent_accounts(imp_rows)
    return out
