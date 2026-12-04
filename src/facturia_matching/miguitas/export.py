"""Arma, valida y envía facturas a Miguitas (``POST /api/facturas``).

Pipeline: proceso FacturIA → borrador → match de maestros → payload → validar →
deduplicar → crear. Ver docs/miguitas.md.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from facturia_matching.infra.normalization import normalize
from facturia_matching.miguitas import matching
from facturia_matching.miguitas.catalog import load_catalog
from facturia_matching.miguitas.client import MiguitasClient, MiguitasError, get_client
from facturia_matching.padron.excel.process_to_invoice import parse_process_json_data

AMOUNT_TOLERANCE = 0.02
SPLIT_TOLERANCE = 0.01
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
OVERRIDE_KEYS = (
    "proveedor_id",
    "tipo_comprobante_id",
    "categoria_id",
    "centro_costo_id",
    "punto_venta",
    "numero",
    "fecha_emision",
    "fecha_vencimiento",
    "observaciones",
)


def _by_id(rows: List[Dict[str, Any]], value: Any) -> Optional[Dict[str, Any]]:
    try:
        wanted = int(value)
    except (TypeError, ValueError):
        return None
    for r in rows:
        if int(r.get("id", -1)) == wanted:
            return r
    return None


def _int_or_none(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def validate_payload(payload: Dict[str, Any]) -> List[str]:
    """Mismas reglas que valida el front de Miguitas antes de guardar."""
    issues: List[str] = []
    if not payload.get("proveedor_id"):
        issues.append("Falta el proveedor (sin match en Miguitas).")
    if not payload.get("tipo_comprobante_id"):
        issues.append("No se pudo identificar el tipo de comprobante.")
    pv, num = str(payload.get("punto_venta") or ""), str(payload.get("numero") or "")
    if not re.fullmatch(r"\d{1,5}", pv):
        issues.append("El punto de venta debe tener entre 1 y 5 dígitos.")
    if not re.fullmatch(r"\d{1,8}", num):
        issues.append("El número debe tener entre 1 y 8 dígitos.")
    if not _ISO_DATE.match(str(payload.get("fecha_emision") or "")):
        issues.append("Falta la fecha de emisión.")
    for key, label in (
        ("importe_neto", "El importe neto"),
        ("importe_iva", "El IVA"),
        ("importe_percepciones", "Las percepciones"),
        ("importe_impuestos_internos", "Los impuestos internos"),
    ):
        val = payload.get(key)
        if val is None or val < 0:
            issues.append(f"{label} debe ser cero o mayor.")
    total = payload.get("importe_total")
    if total is None or total <= 0:
        issues.append("El importe total debe ser mayor que cero.")
        return issues
    parts = [
        payload.get(k) or 0.0
        for k in ("importe_neto", "importe_iva", "importe_percepciones", "importe_impuestos_internos")
    ]
    if abs(total - sum(parts)) > AMOUNT_TOLERANCE:
        issues.append(
            "El total no coincide con neto, IVA y otros impuestos "
            f"(total {total:.2f} vs {sum(parts):.2f})."
        )
    ids = [a["alicuota_iva_id"] for a in payload.get("alicuotas_iva") or []]
    if len(set(ids)) != len(ids):
        issues.append("Alícuota de IVA repetida.")
    if any((a.get("importe_neto") or 0) <= 0 for a in payload.get("alicuotas_iva") or []):
        issues.append("Cada fila de IVA debe tener un neto mayor que cero.")
    for key, label in (("categorias", "categorías"), ("centros_costo", "centros de costo")):
        rows = payload.get(key) or []
        if rows and abs(sum(r["importe"] for r in rows) - total) > SPLIT_TOLERANCE:
            issues.append(f"Las {label} no cierran con el total.")
    return issues


def build_payload(
    draft: Dict[str, Any],
    *,
    proveedor_id: Optional[int],
    tipo_comprobante_id: Optional[int],
    categoria_id: Optional[int],
    centro_costo_id: Optional[int],
    alic: Dict[str, Any],
) -> Dict[str, Any]:
    total = draft.get("importe_total")
    alicuotas = alic["alicuotas_iva"]
    payload: Dict[str, Any] = {
        "proveedor_id": proveedor_id,
        "tipo_comprobante_id": tipo_comprobante_id,
        "punto_venta": draft.get("punto_venta"),
        "numero": draft.get("numero"),
        "fecha_emision": draft.get("fecha_emision"),
        "fecha_recepcion": None,
        "fecha_vencimiento": draft.get("fecha_vencimiento") or None,
        "importe_neto": draft.get("importe_neto"),
        "importe_iva": draft.get("importe_iva") or 0.0,
        "importe_percepciones": draft.get("importe_percepciones") or 0.0,
        "importe_impuestos_internos": draft.get("importe_impuestos_internos") or 0.0,
        "importe_total": total,
        "alicuota_iva_id": alicuotas[0]["alicuota_iva_id"] if len(alicuotas) == 1 else None,
        "alicuotas_iva": alicuotas,
        "importe_neto_no_discriminado": alic["neto_nd"],
        "importe_iva_no_discriminado": alic["iva_nd"],
        "observaciones": draft.get("observaciones") or "",
        "categorias": [{"categoria_id": categoria_id, "importe": total}]
        if categoria_id and total
        else [],
        "centros_costo": [{"centro_costo_id": centro_costo_id, "importe": total}]
        if centro_costo_id and total
        else [],
    }
    return payload


def resolve_comprobante(
    draft: Dict[str, Any],
    catalog: Dict[str, List[Dict[str, Any]]],
    *,
    client: Optional[MiguitasClient] = None,
    overrides: Optional[Dict[str, Any]] = None,
    use_history: bool = True,
) -> Dict[str, Any]:
    """Match de maestros + payload + issues para un comprobante."""
    ov = {k: v for k, v in (overrides or {}).items() if k in OVERRIDE_KEYS}
    draft = dict(draft)
    for key in ("punto_venta", "numero", "fecha_emision", "fecha_vencimiento", "observaciones"):
        if key in ov and ov[key] is not None:
            draft[key] = normalize(ov[key])
    if draft.get("punto_venta"):
        draft["punto_venta"] = matching._pad_pv(str(draft["punto_venta"]).strip())
    if draft.get("numero"):
        draft["numero"] = matching._pad_num(str(draft["numero"]).strip())
    warnings: List[str] = []

    # proveedor
    prov: Optional[Dict[str, Any]] = None
    prov_score: Optional[float] = None
    if _int_or_none(ov.get("proveedor_id")) is not None:
        row = _by_id(catalog["proveedores"], ov["proveedor_id"])
        if row:
            prov = {"id": row["id"], "razon_social": normalize(row.get("razon_social")),
                    "cuit": normalize(row.get("cuit"))}
    else:
        hit = matching.match_proveedor(
            draft.get("proveedor_nombre", ""), draft.get("cuit", ""), catalog["proveedores"]
        )
        if hit:
            prov, prov_score = hit, hit["score"]
    proveedor_id = int(prov["id"]) if prov else None

    # tipo
    tipo = (
        _by_id(catalog["tipos_comprobante"], ov["tipo_comprobante_id"])
        if _int_or_none(ov.get("tipo_comprobante_id")) is not None
        else matching.match_tipo_comprobante(draft.get("tipo_raw", ""), catalog["tipos_comprobante"])
    )

    # categoría / centro de costo
    hist: Dict[str, Optional[int]] = {"categoria_id": None, "centro_costo_id": None}
    if "categoria_id" in ov and ov["categoria_id"] is not None:
        categoria_id = _int_or_none(ov["categoria_id"])
    else:
        categoria_id = None
    if "centro_costo_id" in ov and ov["centro_costo_id"] is not None:
        centro_id = _int_or_none(ov["centro_costo_id"])
    else:
        centro_id = None
    need_cat = "categoria_id" not in ov or ov["categoria_id"] is None
    need_cc = "centro_costo_id" not in ov or ov["centro_costo_id"] is None
    if proveedor_id and use_history and (need_cat or need_cc):
        hist = matching.suggest_from_history(client or get_client(), proveedor_id)
    cat_source = "override" if not need_cat else ""
    if need_cat:
        categoria_id = hist["categoria_id"]
        cat_source = "historial" if categoria_id else ""
        if not categoria_id:
            fz = matching.match_categoria_by_items(draft.get("items") or [], catalog["categorias"])
            if fz:
                categoria_id, cat_source = int(fz["id"]), "descripción"
    if need_cc:
        centro_id = hist["centro_costo_id"]
    if categoria_id and not _by_id(catalog["categorias"], categoria_id):
        categoria_id = None
        warnings.append("La categoría elegida no existe o está inactiva.")
    if centro_id and not _by_id(catalog["centros_costo"], centro_id):
        centro_id = None
        warnings.append("El centro de costo elegido no existe o está inactivo.")
    if not categoria_id:
        warnings.append("Sin categoría de gasto: elegila antes de importar para los reportes.")
    if not centro_id:
        warnings.append("Sin centro de costo: elegilo antes de importar para los reportes.")

    alic = matching.resolve_alicuotas(draft, catalog["alicuotas_iva"])
    payload = build_payload(
        draft,
        proveedor_id=proveedor_id,
        tipo_comprobante_id=int(tipo["id"]) if tipo else None,
        categoria_id=categoria_id,
        centro_costo_id=centro_id,
        alic=alic,
    )
    issues = list(alic["issues"]) + validate_payload(payload)
    return {
        "draft": {k: draft.get(k) for k in (
            "proveedor_nombre", "cuit", "tipo_raw", "numero_raw", "items")},
        "proveedor": prov,
        "proveedor_score": prov_score,
        "tipo": {"id": tipo["id"], "nombre": tipo.get("nombre")} if tipo else None,
        "categoria_id": categoria_id,
        "categoria_source": cat_source,
        "centro_costo_id": centro_id,
        "payload": payload,
        "issues": issues,
        "warnings": warnings + alic["warnings"],
        "importable": not issues,
    }


def find_duplicate(
    client: MiguitasClient, payload: Dict[str, Any], tipo_nombre: str
) -> Optional[Dict[str, Any]]:
    """Factura existente del mismo proveedor con igual tipo + punto de venta + número."""
    try:
        existing = client.list_facturas(proveedor_id=payload.get("proveedor_id"))
    except MiguitasError:
        return None
    try:
        pv, num = int(payload["punto_venta"]), int(payload["numero"])
    except (KeyError, TypeError, ValueError):
        return None
    for f in existing:
        if f.get("estado") == "anulada":
            continue
        try:
            same_num = int(f.get("punto_venta")) == pv and int(f.get("numero")) == num
        except (TypeError, ValueError):
            continue
        if same_num and normalize(f.get("tipo_comprobante")) == normalize(tipo_nombre):
            return f
    return None


def drafts_from_process_row(process_row: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [
        matching.parse_factura(fac)
        for fac in parse_process_json_data(process_row.get("json_data"))
    ]


def preview_process(
    process_row: Dict[str, Any],
    *,
    overrides: Optional[Dict[int, Dict[str, Any]]] = None,
    client: Optional[MiguitasClient] = None,
    catalog: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    use_history: bool = True,
    check_duplicates: bool = True,
) -> Dict[str, Any]:
    """Preview de todos los comprobantes del proceso. No escribe en Miguitas."""
    cli = client or get_client()
    cat = catalog if catalog is not None else load_catalog(client=client)
    out: List[Dict[str, Any]] = []
    for idx, draft in enumerate(drafts_from_process_row(process_row)):
        comp = resolve_comprobante(
            draft, cat, client=cli, overrides=(overrides or {}).get(idx), use_history=use_history
        )
        comp["index"] = idx
        comp["duplicate"] = None
        if check_duplicates and comp["importable"]:
            dup = find_duplicate(cli, comp["payload"], (comp["tipo"] or {}).get("nombre") or "")
            if dup:
                comp["duplicate"] = {"id": dup.get("id"), "estado": dup.get("estado")}
                comp["importable"] = False
                comp["issues"].append(f"Ya existe en Miguitas (factura {dup.get('id')}).")
        out.append(comp)
    return {"comprobantes": out, "catalog": cat}


def import_process(
    process_row: Dict[str, Any],
    *,
    confirm: bool,
    overrides: Optional[Dict[int, Dict[str, Any]]] = None,
    only: Optional[List[int]] = None,
    client: Optional[MiguitasClient] = None,
    catalog: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """Crea en Miguitas los comprobantes importables. Exige ``confirm=True``.

    Un error en un comprobante no frena a los demás.
    """
    if not confirm:
        raise ValueError("confirm=true es obligatorio para escribir en Miguitas.")
    cli = client or get_client()
    prev = preview_process(process_row, overrides=overrides, client=cli, catalog=catalog)
    created: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    for comp in prev["comprobantes"]:
        idx = comp["index"]
        if only is not None and idx not in only:
            continue
        if comp["duplicate"]:
            skipped.append({"index": idx, "reason": "duplicate", "factura_id": comp["duplicate"]["id"]})
            continue
        if not comp["importable"]:
            errors.append({"index": idx, "error": "; ".join(comp["issues"]), "stage": "validation"})
            continue
        try:
            res = cli.create_factura(comp["payload"])
            created.append({"index": idx, "factura_id": res.get("id"), "response": res})
        except MiguitasError as exc:
            errors.append({"index": idx, "error": str(exc), "status": exc.status, "stage": "api"})
    return {
        "ok": bool(created) and not errors,
        "created": created,
        "skipped_duplicates": skipped,
        "errors": errors,
    }
