"""FacturIA ``json.factura`` → borrador + match contra los maestros de Miguitas.

Sin escritura. El payload se arma en ``export.py``. Ver docs/miguitas.md.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from facturia_matching.core.amounts import _FAC_SUBTOTAL_KEYS, parse_amount_loose
from facturia_matching.infra.normalization import normalize, normalize_date_ddmmyyyy, pick
from facturia_matching.padron.excel import match_many, match_proveedor_excel

_TOTAL_KEYS = ["total", "importe_total", "monto_total", "total_factura", "monto", "importe"]
_IVA_TOTAL_KEYS = ["iva_monto", "iva_total", "importe_iva", "total_iva", "monto_iva", "impuesto_iva"]
_IVA_RATE_KEYS = {
    "iva_27": 27.0,
    "iva_21": 21.0,
    "iva_10_5": 10.5,
    "iva_5": 5.0,
    "iva_2_5": 2.5,
}
_PERCEPCION_KEYS = ["percepcion_iibb", "percepcion_iva"]
_INTERNOS_KEYS = ["otros_tributos"]
_ROUND_TOLERANCE = 0.10
CATEGORY_MIN_SCORE = 80.0


def _amount(fac: Dict[str, Any], keys: List[str]) -> Optional[float]:
    val = parse_amount_loose(pick(fac, keys))
    return None if val is None else round(val, 2)


def _iso_date(raw: Any) -> str:
    dmy = normalize_date_ddmmyyyy(raw)
    m = re.match(r"^(\d{2})/(\d{2})/(\d{4})$", dmy)
    if not m:
        return ""
    try:
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()
    except ValueError:
        return ""


def _pad_pv(pv: str) -> str:
    """Punto de venta: sin ceros de más y mínimo 4 dígitos (``00005`` → ``0005``)."""
    return str(int(pv)).zfill(4) if pv.isdigit() else pv


def _pad_num(num: str) -> str:
    return str(int(num)).zfill(8) if num.isdigit() else num


def split_numero(raw: Any) -> Tuple[str, str]:
    """``0001-00001234`` → (``0001``, ``00001234``). Vacío si no se puede separar."""
    groups = re.findall(r"\d+", normalize(raw))
    if len(groups) >= 2:
        pv, num = groups[0], groups[1]
    elif len(groups) == 1 and len(groups[0]) > 8:
        pv, num = groups[0][:-8], groups[0][-8:]
    else:
        return "", ""
    if len(pv) > 5 or len(num) > 8:
        return "", ""
    return _pad_pv(pv), _pad_num(num)


def parse_factura(fac: Dict[str, Any]) -> Dict[str, Any]:
    """Borrador neutro (importes numéricos, fechas ISO) desde un ``factura`` FacturIA."""
    prov = fac.get("proveedor") if isinstance(fac.get("proveedor"), dict) else {}
    pv, num = split_numero(fac.get("numero_factura"))
    iva_por_tasa: Dict[float, float] = {}
    for key, rate in _IVA_RATE_KEYS.items():
        amt = _amount(fac, [key])
        if amt is not None and amt > 0:
            iva_por_tasa[rate] = amt
    iva = sum(iva_por_tasa.values()) if iva_por_tasa else _amount(fac, _IVA_TOTAL_KEYS)
    perc = sum(a for a in (_amount(fac, [k]) for k in _PERCEPCION_KEYS) if a and a > 0)
    internos = sum(a for a in (_amount(fac, [k]) for k in _INTERNOS_KEYS) if a and a > 0)
    neto = _amount(fac, list(_FAC_SUBTOTAL_KEYS))
    total = _amount(fac, _TOTAL_KEYS)
    iva_v = round(iva or 0.0, 2)
    perc_v = round(perc, 2)
    int_v = round(internos, 2)
    if neto is None and total is not None:
        neto = round(total - iva_v - perc_v - int_v, 2)
    if total is None and neto is not None:
        total = round(neto + iva_v + perc_v + int_v, 2)
    items = fac.get("items") if isinstance(fac.get("items"), list) else []
    descs = [
        normalize(it.get("descripcion") or it.get("nombre") or it.get("detalle"))
        for it in items
        if isinstance(it, dict)
    ]
    return {
        "proveedor_nombre": normalize(prov.get("razon_social") or prov.get("nombre")),
        "cuit": normalize(prov.get("cuit")),
        "tipo_raw": normalize(fac.get("tipo_comprobante")),
        "punto_venta": pv,
        "numero": num,
        "numero_raw": normalize(fac.get("numero_factura")),
        "fecha_emision": _iso_date(fac.get("fecha")),
        "fecha_vencimiento": _iso_date(
            fac.get("fecha_de_vencimiento") or fac.get("fecha_vencimiento")
        ),
        "importe_neto": neto,
        "importe_iva": iva_v,
        "iva_por_tasa": iva_por_tasa,
        "importe_percepciones": perc_v,
        "importe_impuestos_internos": int_v,
        "importe_total": total,
        "items": [d for d in descs if d],
        "observaciones": normalize(
            fac.get("observacion") or fac.get("observaciones") or fac.get("nota")
        ),
    }


# -- proveedor -------------------------------------------------------------
def match_proveedor(
    nombre: str, cuit: str, proveedores: List[Dict[str, Any]]
) -> Optional[Dict[str, Any]]:
    """Reusa el matching del padrón Excel (nombre fuerte → CUIT → fuzzy) y devuelve el id."""
    rows = [
        {
            "razon_social": normalize(p.get("razon_social")),
            "nombre_fantasia": normalize(p.get("nombre_fantasia")),
            "cuit": normalize(p.get("cuit")),
            "__id": p.get("id"),
        }
        for p in proveedores
    ]
    if not (nombre or cuit):
        return None
    hit = match_proveedor_excel(nombre, cuit, rows)
    if not hit:
        return None
    for r in rows:
        if r["razon_social"] == hit["razon_social"] and r["cuit"] == hit["cuit"]:
            return {
                "id": r["__id"],
                "razon_social": r["razon_social"],
                "cuit": r["cuit"],
                "score": float(hit.get("score") or 0),
            }
    return None


# -- tipo de comprobante ---------------------------------------------------
def match_tipo_comprobante(
    raw: str, tipos: List[Dict[str, Any]]
) -> Optional[Dict[str, Any]]:
    """Letra (A/B/C, M→A) + clase (factura / nota de crédito / débito) → maestro."""
    text = normalize(raw)
    if not text:
        return None
    low = text.lower()
    if "cr\u00e9dito" in low or "credito" in low:
        kind = "nota_credito"
    elif "d\u00e9bito" in low or "debito" in low:
        kind = "nota_debito"
    else:
        kind = "factura"
    letters = re.findall(r"\b([ABCM])\b", text.upper())
    if not letters:
        return None
    letter = "A" if letters[-1] == "M" else letters[-1]
    for t in tipos:
        if t.get("tipo") == kind and str(t.get("letra") or "").upper() == letter:
            return t
    return None


# -- alícuotas -------------------------------------------------------------
def _zero_rate_row(alicuotas: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    zero = [a for a in alicuotas if float(a.get("porcentaje") or 0) == 0.0]
    for a in zero:
        if "no gravado" in normalize(a.get("descripcion")).lower():
            return a
    return zero[0] if zero else None


def resolve_alicuotas(
    draft: Dict[str, Any], alicuotas: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """Buckets ``[{alicuota_iva_id, importe_neto}]`` o importes no discriminados.

    Devuelve ``{"alicuotas_iva", "neto_nd", "iva_nd", "warnings", "issues"}``.
    """
    neto = draft.get("importe_neto")
    iva = draft.get("importe_iva") or 0.0
    out: Dict[str, Any] = {
        "alicuotas_iva": [],
        "neto_nd": 0.0,
        "iva_nd": 0.0,
        "warnings": [],
        "issues": [],
    }
    if neto is None:
        out["issues"].append("Falta el importe neto.")
        return out
    by_pct = {float(a["porcentaje"]): a for a in alicuotas if float(a.get("porcentaje") or 0) > 0}
    buckets: List[Tuple[Dict[str, Any], float]] = []

    rates = draft.get("iva_por_tasa") or {}
    if rates:
        for rate, monto in sorted(rates.items(), reverse=True):
            row = by_pct.get(float(rate))
            if row is None:
                out["issues"].append(f"No existe la alícuota {rate}% en Miguitas.")
                continue
            buckets.append((row, round(monto / rate * 100.0, 2)))
        if out["issues"]:
            return out
        residual = round(neto - sum(b[1] for b in buckets), 2)
        if abs(residual) <= _ROUND_TOLERANCE and buckets:
            top = max(range(len(buckets)), key=lambda i: buckets[i][1])
            row, val = buckets[top]
            buckets[top] = (row, round(val + residual, 2))
        elif residual > _ROUND_TOLERANCE:
            zero = _zero_rate_row(alicuotas)
            if zero is None:
                out["issues"].append("El neto no cierra con las alícuotas de IVA.")
                return out
            buckets.append((zero, residual))
            out["warnings"].append(
                f"Neto no gravado/exento de {residual:.2f} agregado como «{zero.get('descripcion')}»."
            )
        else:
            out["issues"].append("El neto es menor que la base imponible implícita en el IVA.")
            return out
    elif iva == 0:
        zero = _zero_rate_row(alicuotas)
        if zero is not None and neto > 0:
            buckets.append((zero, neto))
    elif neto > 0:
        pct = iva / neto * 100.0
        near = min(by_pct, key=lambda p: abs(p - pct)) if by_pct else None
        if near is not None and abs(near - pct) <= 0.6:
            buckets.append((by_pct[near], neto))
            out["warnings"].append(f"Alícuota {near}% inferida de IVA/neto.")
        else:
            out["neto_nd"], out["iva_nd"] = neto, iva
            out["warnings"].append("IVA sin desglose por alícuota: se carga como no discriminado.")
    out["alicuotas_iva"] = [
        {"alicuota_iva_id": int(row["id"]), "importe_neto": val} for row, val in buckets
    ]
    return out


# -- categoría / centro de costo -------------------------------------------
def suggest_from_history(client: Any, proveedor_id: int, limit: int = 5) -> Dict[str, Optional[int]]:
    """Categoría y centro de costo más usados en las últimas facturas del proveedor."""
    try:
        facs = client.list_facturas(proveedor_id=proveedor_id)
    except Exception:  # noqa: BLE001 - la sugerencia es best-effort
        return {"categoria_id": None, "centro_costo_id": None}
    facs = [f for f in facs if f.get("estado") != "anulada"]
    facs.sort(key=lambda f: (f.get("fecha_emision") or "", f.get("id") or 0), reverse=True)
    cats: Counter = Counter()
    ccs: Counter = Counter()
    for f in facs[:limit]:
        try:
            det = client.get_factura(int(f["id"]))
        except Exception:  # noqa: BLE001
            continue
        for c in det.get("categorias") or []:
            if c.get("categoria_id") is not None:
                cats[int(c["categoria_id"])] += 1
        for c in det.get("centros_costo") or []:
            if c.get("centro_costo_id") is not None:
                ccs[int(c["centro_costo_id"])] += 1
    return {
        "categoria_id": cats.most_common(1)[0][0] if cats else None,
        "centro_costo_id": ccs.most_common(1)[0][0] if ccs else None,
    }


def match_categoria_by_items(
    items: List[str], categorias: List[Dict[str, Any]]
) -> Optional[Dict[str, Any]]:
    names = [normalize(c.get("nombre")) for c in categorias if normalize(c.get("nombre"))]
    best: Optional[Tuple[str, float]] = None
    for desc in items:
        for name, score in match_many(desc, names, min_score=CATEGORY_MIN_SCORE, limit=1):
            if best is None or score > best[1]:
                best = (name, score)
    if not best:
        return None
    for c in categorias:
        if normalize(c.get("nombre")) == best[0]:
            return c
    return None
