"""FacturIA ``json.factura`` → borrador + match contra los maestros de Miguitas.

Sin escritura. El payload se arma en ``export.py``. Ver docs/miguitas.md.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from facturia_matching.domain.amounts import _FAC_SUBTOTAL_KEYS, parse_amount_loose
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
_CENT = Decimal("0.01")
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
    item_rows: List[Dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        desc = normalize(it.get("descripcion") or it.get("nombre") or it.get("detalle"))
        if not desc:
            continue
        row: Dict[str, Any] = {"descripcion": desc}
        for k in (
            "codigo",
            "cantidad",
            "cant",
            "unidad_medida",
            "precio_unitario",
            "precio",
            "unitario",
            "importe",
            "total",
            "subtotal",
            "subtotal_sin_iva",
            "bonificacion",
        ):
            if it.get(k) is not None:
                row[k] = it.get(k)
        # Sembrar iva_pct si FacturIA trae alícuota en la línea.
        for src_key in ("iva_pct", "alicuota_iva", "porcentaje_iva", "iva"):
            raw_pct = it.get(src_key)
            if raw_pct is None or raw_pct == "":
                continue
            pct = parse_amount_loose(raw_pct)
            if pct is not None:
                row["iva_pct"] = float(pct)
                break
        item_rows.append(row)
    # Si hay una sola alícuota a nivel factura, aplicarla a todas las líneas sin %.
    if len(iva_por_tasa) == 1:
        only_rate = next(iter(iva_por_tasa))
        for row in item_rows:
            if row.get("iva_pct") is None:
                row["iva_pct"] = float(only_rate)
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
        "items": item_rows,
        "observaciones": normalize(
            fac.get("observacion") or fac.get("observaciones") or fac.get("nota")
        ),
    }


def _line_neto(it: Dict[str, Any]) -> float:
    for key in ("subtotal_sin_iva", "subtotal", "importe", "total"):
        val = parse_amount_loose(it.get(key))
        if val is not None:
            return round(float(val), 2)
    cant = parse_amount_loose(it.get("cantidad") if it.get("cantidad") is not None else it.get("cant"))
    pu = parse_amount_loose(
        it.get("precio_unitario")
        if it.get("precio_unitario") is not None
        else (it.get("precio") if it.get("precio") is not None else it.get("unitario"))
    )
    if cant is not None and pu is not None:
        return round(float(cant) * float(pu), 2)
    return 0.0


def rebuild_taxes_from_line_iva(draft: Dict[str, Any]) -> bool:
    """Si las líneas tienen ``iva_pct``, recalcula neto/IVA/total y ``iva_por_tasa``.

    Devuelve True si aplicó el recálculo. Miguitas recibe impuestos a nivel factura
    (``alicuotas_iva``); la UI por línea se agrega acá.
    """
    items = [it for it in (draft.get("items") or []) if isinstance(it, dict)]
    if not items:
        return False
    if not any(it.get("iva_pct") is not None and str(it.get("iva_pct")).strip() != "" for it in items):
        return False
    buckets: Dict[float, float] = {}
    for it in items:
        pct_raw = parse_amount_loose(it.get("iva_pct"))
        if pct_raw is None:
            continue
        pct = float(pct_raw)
        neto_line = _line_neto(it)
        it["subtotal_sin_iva"] = neto_line
        buckets[pct] = round(buckets.get(pct, 0.0) + neto_line, 2)
    if not buckets:
        return False
    iva_por_tasa = {pct: round(base * pct / 100.0, 2) for pct, base in buckets.items()}
    neto = round(sum(buckets.values()), 2)
    iva = round(sum(iva_por_tasa.values()), 2)
    perc = float(draft.get("importe_percepciones") or 0.0)
    intern = float(draft.get("importe_impuestos_internos") or 0.0)
    draft["importe_neto"] = neto
    draft["importe_iva"] = iva
    draft["iva_por_tasa"] = iva_por_tasa
    draft["importe_total"] = round(neto + iva + perc + intern, 2)
    return True


# -- proveedor -------------------------------------------------------------
# Debajo de este score el match por nombre es solo una sugerencia: el operador la confirma.
CONFIDENT_NAME_SCORE = 90.0


def _digits(value: Any) -> str:
    return "".join(ch for ch in normalize(value) if ch.isdigit())


def match_proveedor(
    nombre: str, cuit: str, proveedores: List[Dict[str, Any]]
) -> Optional[Dict[str, Any]]:
    """Reusa el matching del padrón Excel (nombre fuerte → CUIT → fuzzy) y devuelve el id.

    ``confident`` es True si el CUIT coincide o el nombre es muy fuerte (>= 90). Un match
    por similitud de nombre más débil (p. ej. «AVILA AGUSTIN» ~ «Zampa Santiago Agustin»)
    es solo sugerencia: no se asigna solo porque la factura se cargaría a otro proveedor.
    ``cuit_conflict`` marca que ambos CUIT existen y son distintos.
    """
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
    # CUIT exacto contra un único proveedor: es el dato más confiable (el nombre del OCR es ruidoso).
    want = _digits(cuit)
    if len(want) == 11:
        same = [r for r in rows if _digits(r["cuit"]) == want]
        if len(same) == 1:
            r = same[0]
            return {
                "id": r["__id"],
                "razon_social": r["razon_social"],
                "cuit": r["cuit"],
                "score": 100.0,
                "cuit_conflict": False,
                "confident": True,
            }
    hit = match_proveedor_excel(nombre, cuit, rows)
    if not hit:
        return None
    for r in rows:
        if r["razon_social"] == hit["razon_social"] and r["cuit"] == hit["cuit"]:
            score = float(hit.get("score") or 0)
            want, got = _digits(cuit), _digits(r["cuit"])
            cuit_equal = bool(want) and want == got
            return {
                "id": r["__id"],
                "razon_social": r["razon_social"],
                "cuit": r["cuit"],
                "score": score,
                "cuit_conflict": bool(want and got and want != got),
                "confident": cuit_equal or score >= CONFIDENT_NAME_SCORE,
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
        "importe_neto_ajustado": None,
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
            # Si el total de la factura ya cierra con las bases de IVA (sin el
            # residual), el neto de FacturIA venía inflado: no inventar «No gravado».
            total = draft.get("importe_total")
            perc = float(draft.get("importe_percepciones") or 0)
            intern = float(draft.get("importe_impuestos_internos") or 0)
            buckets_sum = round(sum(b[1] for b in buckets), 2)
            implied = (
                round(float(total) - float(iva) - perc - intern, 2)
                if total is not None
                else None
            )
            if implied is not None and abs(implied - buckets_sum) <= _ROUND_TOLERANCE:
                if buckets and abs(implied - buckets_sum) > 1e-9:
                    top = max(range(len(buckets)), key=lambda i: buckets[i][1])
                    row, val = buckets[top]
                    buckets[top] = (row, round(val + (implied - buckets_sum), 2))
                out["importe_neto_ajustado"] = implied
                out["warnings"].append(
                    f"Neto FacturIA ({neto:.2f}) no cierra con el total; "
                    f"se usa la base {implied:.2f} que sí cierra."
                )
            else:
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


def _decimal(value: Any) -> Optional[Decimal]:
    try:
        num = Decimal(str(value).strip())
    except InvalidOperation:
        return None
    return num.quantize(_CENT, ROUND_HALF_UP) if num.is_finite() and abs(num) < 10**12 else None


def iva_rows(draft: Dict[str, Any], alic: Dict[str, Any], alicuotas: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Filas para la pantalla: alícuota, neto y el IVA que trae la factura."""
    rows = alic["alicuotas_iva"]
    if len(rows) == 1:
        return [{**rows[0], "importe_iva": draft.get("importe_iva") or 0.0}]
    pct = {int(a["id"]): float(a.get("porcentaje") or 0) for a in alicuotas}
    montos = {float(k): v for k, v in (draft.get("iva_por_tasa") or {}).items()}
    return [{**r, "importe_iva": montos.get(pct[r["alicuota_iva_id"]], 0.0)} for r in rows]


def _iva_of(neto: Optional[Decimal], pct: Any) -> Decimal:
    return ((neto or Decimal(0)) * Decimal(str(pct or 0)) / 100).quantize(_CENT, ROUND_HALF_UP)


def align_iva(draft: Dict[str, Any], alic: Dict[str, Any], alicuotas: List[Dict[str, Any]]) -> None:
    """Si el IVA de la factura no es neto × alícuota, usa el calculado y avisa.

    Miguitas rechaza (422) una diferencia mayor a $0,02. El total se corre lo mismo.
    """
    rows = alic["alicuotas_iva"]
    if not rows or alic["issues"]:
        return
    pct = {int(a["id"]): float(a.get("porcentaje") or 0) for a in alicuotas}
    montos = {pct[r["alicuota_iva_id"]]: _iva_of(_decimal(r["importe_neto"]), pct[r["alicuota_iva_id"]]) for r in rows}
    iva = float(sum(montos.values()))
    original = float(draft.get("importe_iva") or 0)
    if abs(round(iva - original, 2)) <= float(2 * _CENT):
        return
    draft["importe_iva"] = iva
    if draft.get("iva_por_tasa"):
        draft["iva_por_tasa"] = {k: float(v) for k, v in montos.items() if k}
    if draft.get("importe_total") is not None:
        draft["importe_total"] = round(float(draft["importe_total"]) + iva - original, 2)
    alic["warnings"].append(
        f"El IVA de la factura ({original:.2f}) no coincide con neto × alícuota; "
        f"se usa {iva:.2f}, que es lo que acepta Miguitas."
    )


def apply_alicuotas_override(
    draft: Dict[str, Any],
    rows: List[Any],
    alicuotas: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Alícuotas elegidas por el operador: ``[{alicuota_iva_id, importe_neto}]``.

    El IVA siempre es neto × alícuota: Miguitas rechaza otro monto. Pisa neto, IVA y
    total del ``draft`` y devuelve lo mismo que ``resolve_alicuotas`` más ``rows``.
    """
    by_id = {str(a["id"]): a for a in alicuotas}
    out: List[Dict[str, Any]] = []
    issues: List[str] = []
    neto = iva = Decimal(0)
    for raw in rows:
        row = raw if isinstance(raw, dict) else {}
        base = _decimal(row.get("importe_neto"))
        alicuota = by_id.get(str(row.get("alicuota_iva_id")))
        if alicuota is None and not issues:
            issues.append("Elegí la alícuota de IVA.")
        monto = _iva_of(base, (alicuota or {}).get("porcentaje"))
        neto += base or 0
        iva += monto
        out.append(
            {
                "alicuota_iva_id": int(alicuota["id"]) if alicuota else None,
                "importe_neto": float(base) if base is not None else None,
                "importe_iva": float(monto),
            }
        )
    draft["importe_neto"], draft["importe_iva"] = float(neto), float(iva)
    draft["importe_total"] = round(
        float(neto + iva)
        + float(draft.get("importe_percepciones") or 0)
        + float(draft.get("importe_impuestos_internos") or 0),
        2,
    )
    return {
        "alicuotas_iva": [{k: r[k] for k in ("alicuota_iva_id", "importe_neto")} for r in out],
        "rows": out,
        "neto_nd": 0.0,
        "iva_nd": 0.0,
        "importe_neto_ajustado": float(neto),
        "warnings": [],
        "issues": issues,
    }


def usable_alicuotas(rows: Any, importe_neto: Any = None) -> List[Any]:
    """Filas de IVA a aplicar; vacío si no hay o si no cierran con ``importe_neto``.

    La pantalla manda el neto de la factura. Un desglose guardado a medio cargar (de cuando
    se podían agregar filas) no se puede corregir ahí: se descarta y vuelve el detectado.
    """
    if not isinstance(rows, list):
        return []
    neto = _decimal(importe_neto)
    if neto is None or len(rows) < 2:
        return rows
    netos = [_decimal(r.get("importe_neto")) if isinstance(r, dict) else None for r in rows]
    if abs(neto - sum((n or Decimal(0)) for n in netos)) > 2 * _CENT:
        return []
    return [r for r, n in zip(rows, netos) if n]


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
    items: List[Any], categorias: List[Dict[str, Any]]
) -> Optional[Dict[str, Any]]:
    names = [normalize(c.get("nombre")) for c in categorias if normalize(c.get("nombre"))]
    best: Optional[Tuple[str, float]] = None
    for raw in items or []:
        if isinstance(raw, dict):
            desc = normalize(raw.get("descripcion") or raw.get("nombre") or raw.get("detalle"))
        else:
            desc = normalize(raw)
        if not desc:
            continue
        for name, score in match_many(desc, names, min_score=CATEGORY_MIN_SCORE, limit=1):
            if best is None or score > best[1]:
                best = (name, score)
    if not best:
        return None
    for c in categorias:
        if normalize(c.get("nombre")) == best[0]:
            return c
    return None
