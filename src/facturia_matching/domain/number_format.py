"""Formato de números de FacturIA (separador decimal y de miles por empresa).

Los montos se guardan canónicos (punto decimal). El ajuste de Ajustes → Formato
de números solo cambia cómo se muestran, copian o exportan a CSV. El Excel de
Holistor sigue llevando números.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Mapping, Optional

DECIMAL_OPTIONS = (".", ",")
THOUSANDS_OPTIONS = ("", ".", ",", " ")

# Igual que FacturIA cuando la empresa todavía no guardó el ajuste.
DEFAULT_NUMBER_FORMAT = {"decimal": ".", "thousands": ""}

# Formato histórico de Holistor / preview MCP (coma decimal, punto de miles).
LEGACY_HOLISTOR_FORMAT = {"decimal": ",", "thousands": "."}

_MONEY_Q = Decimal("0.01")


def normalize_number_format(fmt: Optional[Mapping[str, Any]]) -> dict:
    raw = fmt or {}
    decimal = str(
        raw.get("decimal")
        if raw.get("decimal") is not None
        else DEFAULT_NUMBER_FORMAT["decimal"]
    )
    thousands = raw.get("thousands")
    thousands = "" if thousands is None else str(thousands)
    if decimal not in DECIMAL_OPTIONS:
        decimal = DEFAULT_NUMBER_FORMAT["decimal"]
    if thousands not in THOUSANDS_OPTIONS:
        thousands = DEFAULT_NUMBER_FORMAT["thousands"]
    if thousands == decimal:
        thousands = ""
    return {"decimal": decimal, "thousands": thousands}


def parse_display_amount(raw: Any) -> Optional[Decimal]:
    """Interpreta un monto ya mostrado o canónico. None si no es número."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, Decimal):
        return raw
    if isinstance(raw, (int, float)):
        return Decimal(str(raw))
    text = str(raw).strip().replace("$", "").replace(" ", "").replace("\u00a0", "")
    if not text:
        return None
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(".", "").replace(",", ".")
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def format_amount(
    value: Any,
    fmt: Optional[Mapping[str, Any]] = None,
    *,
    decimals: int = 2,
) -> str:
    """Formatea un monto con los separadores de la empresa. Vacío si no hay número."""
    amount = parse_display_amount(value)
    if amount is None:
        return ""
    quant = Decimal("1") if decimals <= 0 else Decimal("0.1") ** decimals
    amount = amount.quantize(quant, rounding=ROUND_HALF_UP)
    cfg = normalize_number_format(fmt)
    neg = amount < 0
    amount = abs(amount)
    text = f"{amount:.{max(decimals, 0)}f}"
    if "." in text:
        ints, frac = text.split(".", 1)
    else:
        ints, frac = text, ""
    thousands = cfg["thousands"]
    if thousands:
        groups = []
        while ints:
            groups.insert(0, ints[-3:])
            ints = ints[:-3]
        ints = thousands.join(groups)
    body = ints if decimals <= 0 else ints + cfg["decimal"] + frac
    return ("-" if neg else "") + body


def format_money(value: Any, fmt: Optional[Mapping[str, Any]] = None) -> str:
    """Monto con 2 decimales. Si no es número, devuelve el texto original."""
    if value is None or value == "":
        return ""
    amount = parse_display_amount(value)
    if amount is None:
        return str(value).strip()
    return format_amount(amount.quantize(_MONEY_Q, rounding=ROUND_HALF_UP), fmt, decimals=2)
