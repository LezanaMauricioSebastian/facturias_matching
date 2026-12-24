"""Amount parsing, formatting and comprobante-level tax helpers."""

import re
from typing import Any, Dict, List, Optional

from facturia_matching.domain.iva_options import IVA_OPTIONS, IVA_SPECIAL_OPTIONS
from facturia_matching.infra.normalization import normalize, pick

_FAC_SUBTOTAL_KEYS = [
    "subtotal",
    "subtotal_sin_iva",
    "subtotal_sin_ivas",
    "base_imponible",
    "importe_neto",
    "total_sin_iva",
    "total_neto",
    "neto",
    "importe_total_neto",
    "monto_neto",
]
_FAC_IVA_MONTO_KEYS = [
    "iva_monto",
    "iva_total",
    "importe_iva",
    "total_iva",
    "monto_iva",
    "impuesto_iva",
]
_FAC_IVA_RATE_KEYS = ["iva_21", "iva_10_5", "iva_27", "iva_2_5", "iva_5"]
_FAC_PERCEPCION_AMOUNT_KEYS = ["percepcion_iibb", "percepcion_iva", "otros_tributos"]
_FAC_TOTAL_KEYS = [
    "total",
    "importe_total",
    "monto_total",
    "total_factura",
    "monto",
    "importe",
]
_FAC_ITEM_DESC_KEYS = ("descripcion", "nombre", "detalle", "producto")
_FAC_ITEM_QTY_KEYS = ("cantidad", "cant")
_FAC_ITEM_PRICE_KEYS = ("precio_unitario", "precio", "unitario")
_FAC_ITEM_NET_KEYS = ("subtotal_sin_iva", "subtotal", "importe")

_RE_OTROS_TRIBUTOS = re.compile(
    r"impuesto\s*interno|impuestos\s*internos|internal\s*tax", re.I
)
_RE_PERCEPCION_IIBB = re.compile(r"iibb|ingresos\s*brutos", re.I)
_RE_PERCEPCION_IVA = re.compile(
    r"perc(?:epci[oó]n)?[\s._-]*iva|perc\s*iva|perc\s*vat", re.I
)


def amount_key_for_odoo_label(lab: Any) -> Optional[str]:
    """Odoo / UI label → amount_key FacturIA (`percepcion_iibb` / `percepcion_iva` / `otros_tributos`)."""
    s = str(lab or "").strip()
    if not s:
        return None
    if _RE_OTROS_TRIBUTOS.search(s):
        return "otros_tributos"
    if _RE_PERCEPCION_IIBB.search(s):
        return "percepcion_iibb"
    if _RE_PERCEPCION_IVA.search(s):
        return "percepcion_iva"
    return None


def default_fac_amount_key_for_slot(n: int) -> Optional[str]:
    if 1 <= n <= len(_FAC_PERCEPCION_AMOUNT_KEYS):
        return _FAC_PERCEPCION_AMOUNT_KEYS[n - 1]
    return None

_CSV_AMOUNT_ROW_KEYS = frozenset(
    {
        "invoice_line_ids/quantity",
        "invoice_line_ids/price_unit",
        "iva_monto",
        "otros_impuestos_monto",
    }
)


def normalize_iva_pct_value(raw: str) -> str:
    s = normalize(raw)
    if not s or s in IVA_SPECIAL_OPTIONS:
        return s
    if s in IVA_OPTIONS:
        return s
    cleaned = s.replace(" ", "")
    m = re.match(r"^(\d+)\.(\d+)$", cleaned)
    if m and "," not in cleaned:
        s = f"{m.group(1)},{m.group(2)}"
        if s in IVA_OPTIONS:
            return s
    return s


def iva_pct_for_odoo_tax_label(iva_pct: str) -> str:
    s = normalize(iva_pct)
    if re.match(r"^\d+,\d+$", s.replace(" ", "")):
        return s.replace(",", ".")
    return s


def build_tax_names(row: Dict[str, Any]) -> List[str]:
    names: List[str] = []

    iva_pct = normalize(row.get("iva_pct"))
    if iva_pct:
        if iva_pct in IVA_SPECIAL_OPTIONS:
            names.append(iva_pct)
        elif iva_pct != "0":
            names.append(f"IVA {iva_pct_for_odoo_tax_label(iva_pct)}%")

    for k, v in row.items():
        if not isinstance(k, str):
            continue
        if k == "otros_impuestos" or (k.startswith("otros_impuestos_") and not k.endswith("_monto")):
            n = normalize(v)
            if n:
                names.append(n)

    seen = set()
    out: List[str] = []
    for n in names:
        if n in seen:
            continue
        seen.add(n)
        out.append(n)

    return out


def parse_amount(raw: Any) -> Optional[float]:
    s = normalize(raw)
    if not s or s.lower() == "nan":
        return None
    s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _sanitize_hybrid_amount_string(s: str) -> str:
    """Corrige híbridos tipo 350.0,00 (punto decimal + coma es-AR)."""
    m = re.match(r"^([+-]?)(\d+)\.(\d{1,2}),(\d+)$", s)
    if m:
        return f"{m.group(1)}{m.group(2)},{m.group(4)}"
    return s


def _maybe_collapse_dot_thousands(s: str) -> str:
    """
    Colapsa miles es-AR (`1.234`, `45.000`, `1.657.755`).
    No toca decimales US con parte entera >3 dígitos (`1457.256` → se deja igual).
    """
    parts = s.split(".")
    if len(parts) < 2:
        return s
    sign = ""
    first = parts[0]
    if first.startswith(("+", "-")):
        sign, first = first[0], first[1:]
    if not first.isdigit():
        return s
    if not all(p.isdigit() and len(p) == 3 for p in parts[1:]):
        return s
    # Agrupación de miles inválida (máx. 3 dígitos antes del primer punto).
    if len(parts) == 2 and len(first) > 3:
        return s
    return sign + first + "".join(parts[1:])


def parse_amount_loose(raw: Any) -> Optional[float]:
    s = normalize(raw)
    if not s or s.lower() == "nan":
        return None
    s = s.replace("$", "").replace(" ", "").replace("\u00a0", "")
    if not s:
        return None
    s = _sanitize_hybrid_amount_string(s)
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif "." in s:
        s = _maybe_collapse_dot_thousands(s)
    try:
        return float(s)
    except ValueError:
        return None


def format_fac_amount_for_ui(raw: Any) -> str:
    """
    Número FacturIA → string inequívoco para la UI / parse_amount_loose.
    Usa coma decimal (sin separador de miles) para que `15.175` no se lea como 15175.
    Strings es-AR con miles (``1.550``) pasan por ``parse_amount_loose`` → ``1550``.
    """
    if raw is None:
        return ""
    if isinstance(raw, bool):
        return str(raw)
    if isinstance(raw, (int, float)):
        n = float(raw)
    else:
        s = normalize(raw)
        if not s or s.lower() == "nan":
            return ""
        # Con coma ya es UI inequívoca; no re-formatear (conserva decimales tipeados).
        if "," in s:
            # Igual colapsar miles si vino ``1.550,00`` → reescribir sin miles.
            n = parse_amount_loose(s)
            if n is None:
                return s
        else:
            # ``1.550`` (miles) o ``1457.256`` (decimal US): loose, no parse_amount.
            n = parse_amount_loose(s)
            if n is None:
                return s
    if abs(n) < 1e-12:
        return "0"
    formatted = f"{n:.6f}".rstrip("0").rstrip(".")
    if not formatted or formatted == "-":
        return "0"
    return formatted.replace(".", ",")


_AMOUNT_ROW_KEYS_CANON = (
    "invoice_line_ids/quantity",
    "invoice_line_ids/price_unit",
    "iva_monto",
    "otros_impuestos_monto",
)


def canonicalize_row_amounts(rows: List[Dict[str, Any]]) -> int:
    """Reescribe montos de conversión vieja a formato UI sin miles (CT 121: ``1.550``→``1550``)."""
    fixed = 0
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        keys = list(_AMOUNT_ROW_KEYS_CANON)
        for k in list(row.keys()):
            if is_otros_monto_row_key(str(k)) and k not in keys:
                keys.append(str(k))
        for key in keys:
            raw = row.get(key)
            if raw is None or str(raw).strip() == "":
                continue
            canon = format_fac_amount_for_ui(raw)
            if canon != str(raw).strip():
                row[key] = canon
                fixed += 1
    return fixed


def format_amount_for_odoo_csv(raw: Any, *, money: bool = False) -> str:
    n = parse_amount_loose(raw)
    if n is None:
        return normalize(raw)
    if money:
        return f"{round(n, 2):.2f}"
    s = f"{round(n, 6):.6f}".rstrip("0").rstrip(".")
    return s or "0"


def is_otros_monto_row_key(key: str) -> bool:
    return key == "otros_impuestos_monto" or (
        key.startswith("otros_impuestos_") and key.endswith("_monto")
    )


def csv_export_cell(row: Dict[str, Any], key: str) -> str:
    val = row.get(key, "")
    if key in _CSV_AMOUNT_ROW_KEYS or is_otros_monto_row_key(key):
        return format_amount_for_odoo_csv(val, money=key != "invoice_line_ids/quantity")
    return "" if val is None else str(val)


def rows_prepared_for_odoo_csv(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = [dict(r) for r in rows if isinstance(r, dict)]
    header_keys = (
        "l10n_latam_document_number",
        "partner_id",
        "l10n_latam_document_type_id",
        "invoice_date",
        "invoice_date_due",
        "x_studio_category",
        "journal_id",
        "invoice_line_ids/account_id",
    )
    for i in range(1, len(out)):
        cur, prev = out[i], out[i - 1]
        same_inv = (
            cur.get("__comprobante_idx") is not None
            and cur.get("__comprobante_idx") == prev.get("__comprobante_idx")
        ) or (
            not normalize(cur.get("l10n_latam_document_number"))
            and normalize(prev.get("l10n_latam_document_number"))
        )
        if not same_inv:
            continue
        for k in header_keys:
            if not normalize(cur.get(k)) and normalize(prev.get(k)):
                cur[k] = prev[k]
    return out


def amount_to_str(val: float) -> str:
    if abs(val) < 1e-12:
        return ""
    return f"{round(val, 2):.2f}"


def resolve_fac_item_qty_price(item: Dict[str, Any]) -> tuple[str, str]:
    """
    Cantidad y precio unitario para fila UI desde ítem FacturIA.
    Si precio_unitario falta, deriva de subtotal_sin_iva ÷ cantidad.
    Si OCR dejó ``cantidad=1`` pero el neto de línea implica otra cantidad
    (CT 121 PICADA: 1 × 12257,92 vs subtotal ~161559), corrige la cantidad.
    """
    if not isinstance(item, dict):
        return "", ""

    qty_raw = item.get("cantidad")
    price_raw = item.get("precio_unitario")

    qty = parse_amount(qty_raw)
    price = parse_amount(price_raw)

    line_net = parse_amount(item.get("subtotal_sin_iva"))
    if line_net is None:
        line_net = parse_amount(item.get("subtotal"))

    if (
        price is not None
        and price != 0
        and line_net is not None
        and line_net > 0
        and qty is not None
        and abs(qty - 1.0) < 1e-9
    ):
        implied_qty = round(line_net / price, 4)
        product = qty * price
        if implied_qty > 1.5 and abs(product - line_net) / line_net > 0.05:
            qty = implied_qty
            qty_raw = implied_qty

    if price is not None and price != 0:
        q_out = (
            ""
            if qty_raw is None and qty is None
            else format_fac_amount_for_ui(qty_raw if qty_raw is not None else qty)
        )
        p_out = format_fac_amount_for_ui(price_raw if price_raw is not None else price)
        return q_out, p_out

    if line_net is not None and line_net != 0:
        if qty is not None and qty != 0:
            unit = line_net / qty
            q_out = format_fac_amount_for_ui(qty_raw if qty_raw is not None else qty)
            p_out = amount_to_str(unit) or f"{unit:.6f}".rstrip("0").rstrip(".")
            return q_out, format_fac_amount_for_ui(p_out)
        return "1", format_fac_amount_for_ui(amount_to_str(line_net) or line_net)

    if qty_raw is not None:
        return format_fac_amount_for_ui(qty_raw), (
            "" if price_raw is None else format_fac_amount_for_ui(price_raw)
        )
    return "", "" if price_raw is None else format_fac_amount_for_ui(price_raw)


def _fac_first_positive_amount(fac: Dict[str, Any], keys: List[str]) -> Optional[float]:
    """Primer monto > 0 entre claves de encabezado (0 / vacío no cuentan)."""
    if not isinstance(fac, dict):
        return None
    lower_map = {str(k).lower(): k for k in fac.keys()}
    for cand in keys:
        key = lower_map.get(str(cand).lower())
        if key is None:
            continue
        amount = parse_amount_loose(fac.get(key))
        if amount is not None and amount > 0:
            return float(amount)
    return None


def _item_field_present_nonzero(item: Dict[str, Any], keys: tuple) -> bool:
    for key in keys:
        raw = item.get(key)
        if raw is None:
            continue
        text = str(raw).strip()
        if not text:
            continue
        amount = parse_amount_loose(raw)
        if amount is None:
            return True
        if abs(amount) > 1e-12:
            return True
    return False


def fac_item_is_usable(item: Any) -> bool:
    """True si el ítem trae descripción, cantidad, precio o neto de línea."""
    if not isinstance(item, dict) or not item:
        return False
    for key in _FAC_ITEM_DESC_KEYS:
        if normalize(item.get(key)):
            return True
    if _item_field_present_nonzero(item, _FAC_ITEM_QTY_KEYS):
        return True
    if _item_field_present_nonzero(item, _FAC_ITEM_PRICE_KEYS):
        return True
    if _item_field_present_nonzero(item, _FAC_ITEM_NET_KEYS):
        return True
    return False


def fac_items_need_header_amount_fallback(items: Any) -> bool:
    """
    Solo cuando no hay líneas usables: lista vacía/ausente, o un único
    placeholder sin qty/precio/neto/descripción. Varias líneas vacías no
    reciben el encabezado (duplicaría el monto).
    """
    if not isinstance(items, list) or not items:
        return True
    if len(items) != 1:
        return False
    return not fac_item_is_usable(items[0])


def fac_empty_items_qty_price(fac: Dict[str, Any]) -> tuple[str, str]:
    """
    Cantidad/precio de la única línea cuando ARCA/FacturIA no trae ítems.

    - Neto/subtotal > 0 (Factura A, C con subtotal): precio = neto. El IVA
      queda en el encabezado; no usar el total (la UI sumaría IVA otra vez).
    - Neto e IVA en 0 y total > 0 (Factura B, tique 109, C sin subtotal):
      precio = total (IVA incluido, no discriminado).
    - Neto ausente, IVA > 0 y total > IVA: precio = total − IVA − percepciones,
      para no inflar la base.
    """
    if not isinstance(fac, dict):
        return "", ""

    neto = _fac_first_positive_amount(fac, _FAC_SUBTOTAL_KEYS)
    if neto is not None:
        return "1", format_fac_amount_for_ui(neto)

    total = _fac_first_positive_amount(fac, _FAC_TOTAL_KEYS)
    if total is None:
        return "", ""

    iva = parse_amount_loose(fac_iva_monto_str(fac)) or 0.0
    if iva > 0:
        derived = float(total) - float(iva)
        for key in _FAC_PERCEPCION_AMOUNT_KEYS:
            extra = _fac_first_positive_amount(fac, [key])
            if extra:
                derived -= extra
        if derived > 0:
            return "1", format_fac_amount_for_ui(derived)
        return "", ""

    return "1", format_fac_amount_for_ui(total)


def fac_header_amount_str(fac: Dict[str, Any], candidates: List[str]) -> str:
    if not isinstance(fac, dict):
        return ""
    return pick(fac, candidates)


_FAC_IVA_RATE_MAP = {
    "iva_21": "21",
    "iva_10_5": "10.5",
    "iva_27": "27",
    "iva_2_5": "2.5",
    "iva_5": "5",
}


def fac_iva_montos_dict(fac: Dict[str, Any]) -> Dict[str, str]:
    """Montos IVA por alícuota desde JSON FacturIA (iva_21, iva_10_5, …)."""
    if not isinstance(fac, dict):
        return {}
    out: Dict[str, str] = {}
    for fac_key, rate in _FAC_IVA_RATE_MAP.items():
        amt = parse_amount(pick(fac, [fac_key]))
        if amt is not None and amt > 0:
            out[rate] = amount_to_str(amt) or str(amt)
    return out


def fac_iva_monto_str(fac: Dict[str, Any]) -> str:
    if not isinstance(fac, dict):
        return ""
    total = 0.0
    found = False
    for key in _FAC_IVA_RATE_KEYS:
        amt = parse_amount(pick(fac, [key]))
        if amt is not None and amt > 0:
            total += amt
            found = True
    if found:
        return amount_to_str(total)
    return fac_header_amount_str(fac, _FAC_IVA_MONTO_KEYS)


def otros_impuesto_monto_key(n: int) -> str:
    return "otros_impuestos_monto" if n == 1 else f"otros_impuestos_{n}_monto"


def otros_impuesto_label_key(n: int) -> str:
    return "otros_impuestos" if n == 1 else f"otros_impuestos_{n}"


FAC_AMOUNT_LABELS: Dict[str, str] = {
    "percepcion_iibb": "IIBB",
    "percepcion_iva": "Percepción IVA",
    "otros_tributos": "Impuesto Interno",
}


def _slot_n_from_monto_key(mk: Any) -> Optional[int]:
    key = str(mk or "").strip()
    if key == "otros_impuestos_monto":
        return 1
    m = re.match(r"^otros_impuestos_(\d+)_monto$", key)
    return int(m.group(1)) if m else None


def _slot_label(row: Dict[str, Any], n: int) -> str:
    return normalize(row.get(otros_impuesto_label_key(n)))


def _is_pie_mirror_slot(row: Dict[str, Any], n: int, group_rows: List[Dict[str, Any]]) -> bool:
    if not group_rows or row is not group_rows[0]:
        return False
    return bool(row.get(f"__otros_pie_mirror_{n}"))


def _slot_covers_fac_amount_key(
    group_rows: List[Dict[str, Any]],
    slot_n: int,
    amount_key: str,
) -> bool:
    for row in group_rows:
        if not isinstance(row, dict):
            continue
        if _is_pie_mirror_slot(row, slot_n, group_rows):
            continue
        lab = _slot_label(row, slot_n)
        if not lab:
            continue
        key = amount_key_for_odoo_label(lab)
        if not key or key == amount_key:
            return True
    return False


def missing_fac_otros_assignments(group_rows: List[Dict[str, Any]]) -> List[str]:
    """
    Impuestos FacturIA (__fac_percepciones) sin label Odoo cubriendo el amount_key.
    Paridad con missingFacOtrosAssignments (static/js/comprobanteTax/otrosBreakdown.js).
    """
    if not group_rows:
        return []
    first = group_rows[0]
    if not isinstance(first, dict):
        return []
    percs = first.get("__fac_percepciones")
    if not isinstance(percs, list) or not percs:
        return []

    covered: set = set()
    for row in group_rows:
        if not isinstance(row, dict):
            continue
        for n in range(1, 21):
            if _is_pie_mirror_slot(row, n, group_rows):
                continue
            lab = _slot_label(row, n)
            if not lab:
                continue
            key = amount_key_for_odoo_label(lab)
            if key:
                covered.add(key)

    missing: List[str] = []
    for p in percs:
        if not isinstance(p, dict):
            continue
        monto = parse_amount(p.get("monto"))
        if monto is None or monto <= 0:
            continue
        key = p.get("amount_key")
        if not key or key in covered:
            continue
        slot_n = _slot_n_from_monto_key(p.get("ui_monto_key"))
        if slot_n and _slot_covers_fac_amount_key(group_rows, slot_n, str(key)):
            continue
        missing.append(FAC_AMOUNT_LABELS.get(str(key), str(key)))
    return missing


def apply_fac_percepciones_to_row(fac: Dict[str, Any], row_out: Dict[str, Any]) -> None:
    if not isinstance(fac, dict) or not isinstance(row_out, dict):
        return
    percepciones: List[Dict[str, str]] = []
    slot = 1
    for fac_key in _FAC_PERCEPCION_AMOUNT_KEYS:
        amt = parse_amount(pick(fac, [fac_key]))
        if amt is None or amt <= 0:
            continue
        monto_key = otros_impuesto_monto_key(slot)
        monto_str = amount_to_str(amt)
        if not normalize(row_out.get(monto_key)):
            row_out[monto_key] = monto_str
        percepciones.append(
            {"amount_key": fac_key, "monto": monto_str, "ui_monto_key": monto_key}
        )
        slot += 1
    if percepciones:
        row_out["__fac_percepciones"] = percepciones
