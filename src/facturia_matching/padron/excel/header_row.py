"""Pick the column-header row when row 1 is a banner, not the headers.

A title band (logo, razón social, «Libro de gastos 2026») has few filled cells
and/or long text. A header row has several short labels. A data row has
dates (``d/m/yyyy``) and money (``$99.000,00``). If row 1 already looks like
headers, it wins so ordinary sheets stay on row 1.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Sequence

# fetch_first_row passes this as an explicit A1 range. Do not change
# ``_a1_sheet_range``'s own default (tests expect ``1:1``).
SCAN_ROWS = 15

_DATE_RE = re.compile(
    r"^(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})$"
)
# $99.000,00 / 99.000,00 / 113658,41
_MONEY_RE = re.compile(r"^\$?-?(?:\d{1,3}(?:\.\d{3})+|\d+),\d{2}$")

# Several short labels. Three covers Código/Nombre/CUIT and the
# Mes/Sucursal/Proveedores/CUIT fixture.
_HEADER_LABELS = 3
# A banner is only a handful of cells. A later row with this many labels
# is the real header underneath.
_BANNER_MAX_FILLED = 3
_CLEAR_HEADER_LABELS = 5
_LONG_TEXT = 48


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _is_money(text: str) -> bool:
    compact = re.sub(r"\s+", "", text)
    if _MONEY_RE.match(compact):
        return True
    return compact.startswith("$") and any(ch.isdigit() for ch in compact)


def _profile(row: Sequence[Any]) -> Dict[str, int]:
    labels = dates = money = long_n = filled = 0
    for raw in row:
        text = _cell_text(raw)
        if not text:
            continue
        filled += 1
        if _DATE_RE.match(text):
            dates += 1
        elif _is_money(text):
            money += 1
        elif "\n" in text or "\r" in text or len(text) > _LONG_TEXT:
            long_n += 1
        else:
            labels += 1
    return {
        "labels": labels,
        "dates": dates,
        "money": money,
        "long": long_n,
        "filled": filled,
    }


def _looks_like_header(profile: Dict[str, int]) -> bool:
    """Several short labels, and not a data row or a block of long text."""
    if profile["dates"] or profile["money"]:
        return False
    if profile["long"] and profile["labels"] < _CLEAR_HEADER_LABELS:
        return False
    if profile["long"] > profile["labels"]:
        return False
    return profile["labels"] >= _HEADER_LABELS


def _looks_like_modest_header(profile: Dict[str, int]) -> bool:
    """Two short labels (Cuenta / Descripción) with no data or banner signals."""
    if profile["dates"] or profile["money"] or profile["long"]:
        return False
    return profile["labels"] >= 2


def _is_banner_above_header(
    first: Dict[str, int],
    later: Sequence[Dict[str, int]],
) -> bool:
    """Short title row sitting above a denser header."""
    if first["dates"] or first["money"]:
        return False
    later_headers = [p for p in later if _looks_like_header(p)]
    if not later_headers:
        return False
    best = max(p["labels"] for p in later_headers)
    if first["long"] and first["labels"] < _CLEAR_HEADER_LABELS:
        return True
    return (
        first["filled"] <= _BANNER_MAX_FILLED
        and best >= _CLEAR_HEADER_LABELS
        and best >= first["labels"] + 2
    )


def select_header_row_index(
    rows: Sequence[Sequence[Any]],
    *,
    scan: int = SCAN_ROWS,
) -> int:
    """0-based index of the header row inside ``rows``. Falls back to 0."""
    window = list(rows[:scan])
    if not window:
        return 0
    profiles = [_profile(r) for r in window]
    later_headers = [i for i, p in enumerate(profiles) if i > 0 and _looks_like_header(p)]
    if _looks_like_header(profiles[0]) and not _is_banner_above_header(profiles[0], profiles[1:]):
        return 0
    if later_headers:
        return later_headers[0]
    if _looks_like_modest_header(profiles[0]):
        return 0
    return 0


def unique_header_labels(values: Sequence[str]) -> List[str]:
    """Keep sheet order. Only repeated names change.

    The first «Fecha de pago» stays. The second becomes «Fecha de pago (2)»
    so callers that key by header string do not collapse the two columns.
    """
    used: set[str] = set()
    counts: Dict[str, int] = {}
    out: List[str] = []
    for raw in values:
        label = raw
        if label and label in used:
            n = counts.get(label, 1) + 1
            candidate = f"{label} ({n})"
            while candidate in used:
                n += 1
                candidate = f"{label} ({n})"
            counts[label] = n
            label = candidate
        if label:
            used.add(label)
            counts.setdefault(raw, 1)
        out.append(label)
    return out


def headers_from_row(raw_row: Sequence[Any], *, skip_empty: bool = True) -> List[str]:
    values: List[str] = []
    for raw in raw_row:
        text = _cell_text(raw)
        if skip_empty and not text:
            continue
        values.append(text)
    return unique_header_labels(values)


def headers_from_rows(
    rows: Sequence[Sequence[Any]],
    *,
    skip_empty: bool = True,
    scan: int = SCAN_ROWS,
) -> Dict[str, Any]:
    """Values of the detected header row plus 1-based ``header_row``."""
    window = list(rows[:scan]) if rows else []
    idx = select_header_row_index(window, scan=scan)
    raw = window[idx] if window else []
    values = headers_from_row(raw, skip_empty=skip_empty)
    return {
        "values": values,
        "count": len(values),
        "header_row": idx + 1,
    }
