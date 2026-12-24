"""Clasificación de IVA por comprobante y totales (FacturIA vs líneas)."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any, Dict, List, Optional, Set

from facturia_matching.domain.amounts import amount_to_str, normalize_iva_pct_value, parse_amount_loose

_TAX_TOLERANCE = 0.02
_IVA_NO_CORRESPONDE = re.compile(r"no corresponde", re.I)
# Etiquetas especiales (no el "0" de modo header FacturIA) que anulan el pie 21 %.
_EXPLICIT_ZERO_IVA_LABELS = frozenset(
    {"IVA Exento", "IVA No Gravado", "IVA No Corresponde"}
)


def _normalize(raw: Any) -> str:
    if raw is None:
        return ""
    return " ".join(str(raw).strip().split())


def is_explicit_zero_iva_pct(raw: Any) -> bool:
    """True si Impuesto IVA es Exento / No Gravado / No Corresponde (no el '0' de header)."""
    label = _normalize(raw)
    if not label:
        return False
    if label in _EXPLICIT_ZERO_IVA_LABELS:
        return True
    return bool(_IVA_NO_CORRESPONDE.search(label))


def all_content_lines_explicit_zero_iva(group_rows: List[Dict[str, Any]]) -> bool:
    """Todas las líneas con contenido tienen IVA cero explícito (no encabezado FacturIA vacío)."""
    content = [r for r in group_rows if isinstance(r, dict) and _line_has_content(r)]
    if not content:
        return False
    return all(is_explicit_zero_iva_pct(r.get("iva_pct")) for r in content)


def clear_fac_iva_footer(group_rows: List[Dict[str, Any]]) -> None:
    """Borra montos IVA del pie (y iva_monto de líneas cero) para no mandar 21 % residual a Odoo."""
    first = _first_row(group_rows)
    if first:
        first.pop("__fac_iva_montos", None)
        first["__fac_iva_monto"] = ""
        first.pop("__fac_iva_monto_manual", None)
    for row in group_rows:
        if not isinstance(row, dict):
            continue
        if is_explicit_zero_iva_pct(row.get("iva_pct")):
            row["iva_monto"] = ""
            row.pop("__iva_monto_manual", None)


def iva_pct_to_rate(raw: Any) -> float:
    s = _normalize(raw).replace(",", ".")
    if not s or s == "0" or _IVA_NO_CORRESPONDE.search(s):
        return 0.0
    m = re.match(r"^(\d+(?:\.\d+)?)", s)
    if not m:
        return 0.0
    return float(m.group(1)) / 100.0


def line_base(row: Dict[str, Any]) -> float:
    qty = parse_amount_loose(row.get("invoice_line_ids/quantity"))
    price = parse_amount_loose(row.get("invoice_line_ids/price_unit"))
    if qty is None or price is None:
        return 0.0
    return float(qty) * float(price)


def line_iva_suggested(row: Dict[str, Any]) -> float:
    return line_base(row) * iva_pct_to_rate(row.get("iva_pct"))


def line_iva_monto(row: Dict[str, Any]) -> float:
    """Monto IVA de la fila: iva_monto guardado o sugerido (qty × precio × %)."""
    explicit = parse_amount_loose(row.get("iva_monto"))
    if explicit is not None and explicit > 0:
        return float(explicit)
    return line_iva_suggested(row)


def sum_line_iva_montos(group_rows: List[Dict[str, Any]]) -> float:
    return sum(line_iva_monto(r) for r in group_rows if isinstance(r, dict))


def sum_line_bases(group_rows: List[Dict[str, Any]]) -> float:
    return sum(line_base(r) for r in group_rows if isinstance(r, dict))


def sum_line_iva(group_rows: List[Dict[str, Any]]) -> float:
    return sum(line_iva_suggested(r) for r in group_rows if isinstance(r, dict))


def _first_row(group_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    for row in group_rows:
        if isinstance(row, dict):
            return row
    return {}


def fac_subtotal(group_rows: List[Dict[str, Any]]) -> Optional[float]:
    amt = parse_amount_loose(_first_row(group_rows).get("__fac_subtotal"))
    return amt if amt is not None and amt > 0 else None


def fac_iva_monto(group_rows: List[Dict[str, Any]]) -> Optional[float]:
    first = _first_row(group_rows)
    amt = parse_amount_loose(first.get("__fac_iva_monto"))
    if amt is not None and amt > 0:
        return amt
    legacy = parse_amount_loose(first.get("iva_monto"))
    if legacy is not None and legacy > 0 and first.get("__iva_monto_manual"):
        return legacy
    return None


def _iva_rate_key_from_pct(raw: Any) -> Optional[str]:
    rate = iva_pct_to_rate(raw) * 100
    if rate <= 0:
        return None
    if abs(rate - round(rate)) < 1e-9:
        return str(int(round(rate)))
    return str(rate).rstrip("0").rstrip(".")


def _line_declared_rate_keys(group_rows: List[Dict[str, Any]]) -> Optional[Set[str]]:
    """
    Alícuotas que declaran las líneas con contenido (IVA cero explícito no declara
    ninguna). None si alguna línea no declara nada: ahí el pie FacturIA sigue siendo
    autoritativo (modo header sin `iva_pct` por línea).
    """
    content = [r for r in group_rows if isinstance(r, dict) and _line_has_content(r)]
    if not content:
        return None
    keys: Set[str] = set()
    for row in content:
        if is_explicit_zero_iva_pct(row.get("iva_pct")):
            continue
        key = _iva_rate_key_from_pct(row.get("iva_pct"))
        if not key:
            return None
        keys.add(key)
    return keys


def _lines_cover_fac_subtotal(group_rows: List[Dict[str, Any]]) -> bool:
    """
    Las líneas suman el subtotal FacturIA, o sea que desglosan todo el comprobante.
    Si cubren menos, el pie puede tener alícuotas de la parte no desglosada.
    """
    subtotal = fac_subtotal(group_rows)
    if subtotal is None:
        return True
    bases = sum_line_bases(group_rows)
    return abs(bases - subtotal) <= max(_TAX_TOLERANCE, subtotal * 0.001)


def _realign_footer_rates(
    montos: Dict[str, float], group_rows: List[Dict[str, Any]]
) -> Dict[str, float]:
    """
    Re-etiqueta el pie cuando **ninguna** de sus alícuotas sigue en las líneas
    (el operador corrigió Impuesto IVA, p. ej. 21 → 10,5): el monto se conserva y
    pasa a la alícuota declarada, así el import no manda la alícuota vieja.

    No se toca nada si alguna alícuota del pie sigue en las líneas o si las líneas
    no cubren el subtotal FacturIA: ahí el pie multi-alícuota puede tener montos
    que ninguna línea desglosa (`test_header_partial_fac_iva_montos_matches_footer_total`).
    """
    declared = _line_declared_rate_keys(group_rows)
    if not declared or declared & set(montos):
        return montos
    if not _lines_cover_fac_subtotal(group_rows):
        return montos
    weights = {
        k: v
        for k, v in _suggested_iva_by_rate(group_rows, "header").items()
        if k in declared and v > 0
    }
    total = round(sum(montos.values()), 2)
    if not weights or total <= 0:
        return {}
    keys = sorted(weights, key=lambda k: float(k), reverse=True)
    weight_sum = sum(weights.values())
    out: Dict[str, float] = {}
    assigned = 0.0
    for key in keys[:-1]:
        amt = round(total * weights[key] / weight_sum, 2)
        out[key] = amt
        assigned += amt
    out[keys[-1]] = round(total - assigned, 2)
    return out


def _raw_fac_iva_montos(group_rows: List[Dict[str, Any]]) -> Dict[str, float]:
    """Montos tal cual están guardados en __fac_iva_montos (sin re-etiquetar)."""
    first = _first_row(group_rows)
    raw = first.get("__fac_iva_montos")
    if not raw:
        return {}
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(parsed, dict):
            return {}
        out: Dict[str, float] = {}
        for k, v in parsed.items():
            if str(k) == "_total":
                continue
            amt = _parse_amount_key(v)
            if amt is not None and amt > 0:
                out[str(k)] = amt
        return out
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}


def _explicit_fac_iva_montos(group_rows: List[Dict[str, Any]]) -> Dict[str, float]:
    """Montos vigentes del pie (__fac_iva_montos JSON, sin inferencia por línea)."""
    return _realign_footer_rates(_raw_fac_iva_montos(group_rows), group_rows)


def fac_iva_montos(group_rows: List[Dict[str, Any]]) -> Dict[str, float]:
    """Montos IVA por alícuota desde __fac_iva_montos o sugeridos por línea."""
    # Usuario eligió Exento/No Gravado/No Corresponde: no reutilizar pie FacturIA con 21 %.
    if all_content_lines_explicit_zero_iva(group_rows):
        return {}
    explicit = _explicit_fac_iva_montos(group_rows)
    header = fac_iva_monto(group_rows)
    mode = classify_comprobante_tax_mode(group_rows)

    if explicit and header is not None and header > 0:
        explicit_sum = round(sum(explicit.values()), 2)
        tol = max(_TAX_TOLERANCE, explicit_sum * 0.001)
        if abs(explicit_sum - header) > tol and mode in ("header", "mixed"):
            if len(explicit) == 1:
                key = next(iter(explicit))
                return {key: round(header, 2)}

    if explicit:
        return explicit
    suggested: Dict[str, float] = defaultdict(float)
    for row in group_rows:
        if not isinstance(row, dict) or not _line_has_content(row):
            continue
        key = _iva_rate_key_from_pct(row.get("iva_pct"))
        if not key:
            continue
        suggested[key] += line_iva_suggested(row)

    mode = classify_comprobante_tax_mode(group_rows)
    header = fac_iva_monto(group_rows)

    if mode == "header" and header is not None and header > 0:
        if len(suggested) == 1:
            key = next(iter(suggested))
            return {key: round(header, 2)}
        return {"21": round(header, 2)}

    if suggested:
        return {k: round(v, 2) for k, v in suggested.items()}

    if header is not None and header > 0:
        keys = list(suggested.keys())
        fallback = keys[0] if keys else "21"
        return {fallback: round(header, 2)}
    return {}


def _write_fac_iva_montos_from_line_amounts(group_rows: List[Dict[str, Any]]) -> None:
    montos: Dict[str, float] = defaultdict(float)
    for row in group_rows:
        if not isinstance(row, dict) or not _line_has_content(row):
            continue
        key = _iva_rate_key_from_pct(row.get("iva_pct"))
        if not key:
            continue
        montos[key] += line_iva_monto(row)
    if not montos:
        return
    first = _first_row(group_rows)
    clean = {
        k: (amount_to_str(v) or str(round(v, 2)))
        for k, v in montos.items()
        if v > 0
    }
    if not clean:
        return
    first["__fac_iva_montos"] = json.dumps(clean, ensure_ascii=False)
    total = sum(montos.values())
    first["__fac_iva_monto"] = amount_to_str(total) or str(round(total, 2))


def _persist_realigned_footer_rates(group_rows: List[Dict[str, Any]]) -> bool:
    """Guarda el pie re-etiquetado para que la alícuota vieja no vuelva desde el JSON."""
    raw = _raw_fac_iva_montos(group_rows)
    if not raw:
        return False
    realigned = _realign_footer_rates(raw, group_rows)
    if set(realigned) == set(raw):
        return False
    first = _first_row(group_rows)
    if not realigned:
        first.pop("__fac_iva_montos", None)
        return True
    clean = {k: (amount_to_str(v) or str(round(v, 2))) for k, v in realigned.items()}
    first["__fac_iva_montos"] = json.dumps(clean, ensure_ascii=False)
    total = sum(realigned.values())
    first["__fac_iva_monto"] = amount_to_str(total) or str(round(total, 2))
    return True


def _lines_with_iva_rate(group_rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    content = [r for r in group_rows if isinstance(r, dict) and _line_has_content(r)]
    return [r for r in content if iva_pct_to_rate(r.get("iva_pct")) > 0]


def _line_iva_differs_from_header(group_rows: List[Dict[str, Any]]) -> bool:
    """True cuando el IVA por fila no coincide con el encabezado FacturIA guardado."""
    lines_with_rate = _lines_with_iva_rate(group_rows)
    if not lines_with_rate:
        return False
    line_sum = sum_line_iva_montos(group_rows)
    if line_sum <= 0:
        return False
    if any(isinstance(r, dict) and r.get("__iva_monto_manual") for r in lines_with_rate):
        return True
    header_iva = fac_iva_monto(group_rows) or 0.0
    if header_iva <= 0:
        return True
    tol = max(_TAX_TOLERANCE, max(line_sum, header_iva) * 0.001)
    return abs(line_sum - header_iva) > tol


def fac_iva_monto_manual(group_rows: List[Dict[str, Any]]) -> bool:
    return bool(_first_row(group_rows).get("__fac_iva_monto_manual"))


def reconcile_fac_iva_for_import(group_rows: List[Dict[str, Any]]) -> None:
    """
    Import Odoo: alinea __fac_iva_monto(s) con iva_monto de filas cuando difieren
    del encabezado (p. ej. usuario editó la columna pero el JSON quedó viejo).

    En header/mixed el pie FacturIA es la fuente de verdad para sobreescribir Odoo.
    En modo line con __fac_iva_monto_manual el pie también manda.

    Si todas las líneas tienen IVA Exento / No Gravado / No Corresponde / 0,
    limpia el pie para no mandar montos 21 % residuales de FacturIA.
    """
    if all_content_lines_explicit_zero_iva(group_rows):
        clear_fac_iva_footer(group_rows)
        return
    _persist_realigned_footer_rates(group_rows)
    if fac_iva_monto_manual(group_rows):
        return
    line_manual = any(
        isinstance(r, dict) and r.get("__iva_monto_manual") for r in group_rows
    )
    if line_manual:
        _write_fac_iva_montos_from_line_amounts(group_rows)
        return
    mode = classify_comprobante_tax_mode(group_rows)
    if mode in ("header", "mixed"):
        if _explicit_fac_iva_montos(group_rows) or fac_iva_monto(group_rows):
            return
    if not _lines_with_iva_rate(group_rows):
        return
    if _line_iva_differs_from_header(group_rows) or mode == "line":
        _write_fac_iva_montos_from_line_amounts(group_rows)


def sync_fac_iva_montos_from_lines(group_rows: List[Dict[str, Any]]) -> None:
    """Alinea __fac_iva_montos con montos por línea (UI / autosave)."""
    if classify_comprobante_tax_mode(group_rows) != "line":
        return
    if fac_iva_monto_manual(group_rows):
        return
    _write_fac_iva_montos_from_line_amounts(group_rows)


def _parse_amount_key(raw: Any) -> Optional[float]:
    if isinstance(raw, (int, float)):
        return float(raw)
    return parse_amount_loose(raw)


def sum_otros_impuestos(group_rows: List[Dict[str, Any]]) -> float:
    total = 0.0
    for row in group_rows:
        if not isinstance(row, dict):
            continue
        amt = parse_amount_loose(row.get("otros_impuestos_monto"))
        if amt:
            total += amt
        for n in range(2, 21):
            extra = parse_amount_loose(row.get(f"otros_impuestos_{n}_monto"))
            if extra:
                total += extra
    return total


def all_lines_have_iva_pct(group_rows: List[Dict[str, Any]]) -> bool:
    content = [r for r in group_rows if isinstance(r, dict) and _line_has_content(r)]
    if not content:
        return False
    return all(iva_pct_to_rate(r.get("iva_pct")) > 0 for r in content)


def _line_has_content(row: Dict[str, Any]) -> bool:
    return bool(
        _normalize(row.get("invoice_line_ids/name"))
        or parse_amount_loose(row.get("invoice_line_ids/price_unit")) is not None
        or parse_amount_loose(row.get("invoice_line_ids/quantity")) is not None
    )


def _group_rows_by_comprobante(rows: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    groups: Dict[Any, List[Dict[str, Any]]] = {}
    order: List[Any] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = row.get("__comprobante_idx", 0)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(row)
    return [groups[k] for k in order]


def sanitize_inflated_line_amounts(rows: List[Dict[str, Any]]) -> int:
    """
    Corrige cantidad × precio cuando desborda el subtotal FacturIA
    (p. ej. código de producto interpretado como cantidad).
    """
    fixed = 0
    for group in _group_rows_by_comprobante(rows):
        base_fac = fac_subtotal(group)
        if base_fac is None or base_fac <= 0:
            continue
        cap = base_fac * 1.001 + _TAX_TOLERANCE
        for row in group:
            qty = parse_amount_loose(row.get("invoice_line_ids/quantity"))
            price = parse_amount_loose(row.get("invoice_line_ids/price_unit"))
            if qty is None or price is None or qty <= 0 or price <= 0:
                continue
            if qty * price <= cap:
                continue
            if price <= cap:
                row["invoice_line_ids/quantity"] = "1"
                fixed += 1
            elif qty <= cap:
                row["invoice_line_ids/price_unit"] = amount_to_str(base_fac / qty)
                fixed += 1
            else:
                row["invoice_line_ids/quantity"] = ""
                row["invoice_line_ids/price_unit"] = ""
                fixed += 1
    return fixed


def _rate_key_to_iva_pct(rate_key: str) -> str:
    key = _normalize(rate_key)
    if not key or key == "_total":
        return ""
    return normalize_iva_pct_value(key)


def _line_needs_footer_iva_fill(row: Dict[str, Any]) -> bool:
    cur = _normalize(row.get("iva_pct"))
    if is_explicit_zero_iva_pct(cur):
        return False
    return not cur or cur == "0"


def propagate_single_footer_iva_to_lines(rows: List[Dict[str, Any]]) -> int:
    """
    Si el pie tiene una sola alícuota IVA, la copia a Impuesto IVA de todas las
    líneas del comprobante sin tasa (vacío / \"0\"). No pisa Exento / No Gravado /
    No Corresponde. Paridad con JS propagateSingleFooterIvaToLines.
    """
    if not rows:
        return 0
    filled = 0
    for group in _group_rows_by_comprobante(rows):
        explicit = _explicit_fac_iva_montos(group)
        if len(explicit) != 1:
            continue
        rate_key = next(iter(explicit))
        iva_pct = _rate_key_to_iva_pct(rate_key)
        if not iva_pct:
            continue
        for row in group:
            if not _line_has_content(row) or not _line_needs_footer_iva_fill(row):
                continue
            row["iva_pct"] = iva_pct
            filled += 1
    return filled


def _suggested_iva_by_rate(group_rows: List[Dict[str, Any]], mode: str) -> Dict[str, float]:
    out: Dict[str, float] = defaultdict(float)
    for row in group_rows:
        if not isinstance(row, dict) or not _line_has_content(row):
            continue
        rate_key = _iva_rate_key_from_pct(row.get("iva_pct"))
        if not rate_key:
            continue
        add = line_iva_monto(row) if mode == "line" else line_iva_suggested(row)
        out[rate_key] += add
    return out


def compute_iva_breakdown(
    group_rows: List[Dict[str, Any]], *, mode: Optional[str] = None
) -> List[Dict[str, Any]]:
    """Desglose de IVA por alícuota (paridad con JS computeIvaBreakdown)."""
    tax_mode = mode or classify_comprobante_tax_mode(group_rows)
    stored = _explicit_fac_iva_montos(group_rows)
    suggested = _suggested_iva_by_rate(group_rows, tax_mode)
    rate_keys = set(suggested.keys()) | set(stored.keys())

    if not rate_keys:
        header_amt = fac_iva_monto(group_rows)
        if header_amt is not None and header_amt > 0:
            return [
                {
                    "rate_key": "_total",
                    "label": "IVA",
                    "amount": header_amt,
                    "suggested": header_amt,
                    # Pie siempre editable; en line el override marca __fac_iva_monto_manual.
                    "editable": True,
                }
            ]
        return []

    header_amt = fac_iva_monto(group_rows)
    single_rate = len(rate_keys) == 1
    rows: List[Dict[str, Any]] = []
    for rate_key in sorted(rate_keys, key=lambda k: float(k), reverse=True):
        sug = suggested.get(rate_key, 0.0)
        stored_amt = stored.get(rate_key, 0.0)
        if tax_mode == "line" and not fac_iva_monto_manual(group_rows):
            amount = sug
        elif stored_amt > 0:
            amount = stored_amt
        elif header_amt is not None and header_amt > 0 and single_rate:
            amount = header_amt
        else:
            amount = sug
        label = "IVA" if rate_key == "_total" else f"IVA {str(rate_key).replace('.', ',')}%"
        rows.append(
            {
                "rate_key": rate_key,
                "label": label,
                "amount": amount,
                "suggested": sug,
                # Pie siempre editable; en line el override marca __fac_iva_monto_manual.
                "editable": True,
            }
        )
    return rows


def classify_comprobante_tax_mode(group_rows: List[Dict[str, Any]]) -> str:
    """Return 'line', 'header', or 'mixed'."""
    if not group_rows:
        return "header"
    header_iva = fac_iva_monto(group_rows) or 0.0
    line_iva_sum = sum_line_iva_montos(group_rows)
    content = [r for r in group_rows if isinstance(r, dict) and _line_has_content(r)]
    lines_with_rate = [r for r in content if iva_pct_to_rate(r.get("iva_pct")) > 0]

    if header_iva <= 0 and not lines_with_rate:
        return "header"

    if (
        lines_with_rate
        and len(lines_with_rate) == len(content)
        and header_iva > 0
        and abs(line_iva_sum - header_iva) <= max(_TAX_TOLERANCE, header_iva * 0.001)
    ):
        return "line"

    if header_iva > 0 and not lines_with_rate:
        return "header"

    if header_iva > 0 and lines_with_rate:
        if abs(line_iva_sum - header_iva) <= max(_TAX_TOLERANCE, header_iva * 0.001):
            return "line"
        # Una sola línea: encabezado FacturIA si el % no cierra; salvo IVA editado en la fila.
        if len(content) == 1:
            row = lines_with_rate[0]
            explicit = parse_amount_loose(row.get("iva_monto"))
            sug = line_iva_suggested(row)
            if row.get("__iva_monto_manual"):
                return "line"
            if (
                explicit is not None
                and explicit > 0
                and sug > 0
                and abs(explicit - sug) > max(_TAX_TOLERANCE, sug * 0.001)
            ):
                return "line"
            return "header"
        return "mixed"

    if lines_with_rate and header_iva <= 0:
        return "line"

    return "header"


def compute_comprobante_totals(group_rows: List[Dict[str, Any]], mode: Optional[str] = None) -> Dict[str, Any]:
    mode = mode or classify_comprobante_tax_mode(group_rows)
    base_lines = sum_line_bases(group_rows)
    base_fac = fac_subtotal(group_rows)
    iva_fac = fac_iva_monto(group_rows)
    line_iva_sum = sum_line_iva(group_rows)
    otros = sum_otros_impuestos(group_rows)

    breakdown = compute_iva_breakdown(group_rows, mode=mode)
    if mode == "line" and not fac_iva_monto_manual(group_rows):
        iva_odoo = round(sum_line_iva_montos(group_rows), 2)
    elif breakdown:
        iva_odoo = round(sum(row["amount"] for row in breakdown), 2)
    elif iva_fac is not None and iva_fac > 0:
        iva_odoo = iva_fac
    else:
        iva_odoo = iva_fac or 0.0

    # header/mixed: Base = __fac_subtotal (no cambia al asignar IVA en líneas).
    # line: Base = Σ(qty×precio).
    if mode in ("header", "mixed") and base_fac is not None:
        base_odoo = base_fac
    else:
        base_odoo = base_lines
    total_fac = (base_fac if base_fac is not None else base_lines) + (iva_fac or 0.0) + otros
    total_odoo = base_odoo + iva_odoo + otros

    warnings: List[str] = []
    if (
        base_fac is not None
        and mode == "line"
        and abs(base_fac - base_lines) > max(_TAX_TOLERANCE, base_fac * 0.001)
    ):
        warnings.append(
            f"Base FacturIA ({base_fac:.2f}) ≠ suma de líneas ({base_lines:.2f})"
        )
    if iva_fac is not None and mode == "mixed":
        warnings.append(
            f"IVA por línea ({line_iva_sum:.2f}) ≠ total FacturIA ({iva_fac:.2f})"
        )

    return {
        "mode": mode,
        "base_lines": round(base_lines, 2),
        "base_fac": round(base_fac, 2) if base_fac is not None else None,
        "base_odoo": round(base_odoo, 2),
        "iva_fac": round(iva_fac, 2) if iva_fac is not None else None,
        "iva_odoo": round(iva_odoo, 2),
        "line_iva_sum": round(line_iva_sum, 2),
        "otros": round(otros, 2),
        "total_fac": round(total_fac, 2),
        "total_odoo": round(total_odoo, 2),
        "warnings": warnings,
    }
