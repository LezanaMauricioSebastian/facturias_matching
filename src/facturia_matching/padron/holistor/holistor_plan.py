"""Plan de cuentas Holistor (CSV / fixture) para matching e import de asientos."""

from __future__ import annotations

import csv
from functools import lru_cache
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from facturia_matching.padron.holistor.paths import resolve_holistor_file


def default_plan_path() -> Path:
    """Plan CSV: ``HOLISTOR_PLAN_CUENTAS`` → package data → docs/fixtures."""
    return resolve_holistor_file(
        "plan_cuentas_demo.csv",
        "plan_cuentas_tambo.csv",
        env_var="HOLISTOR_PLAN_CUENTAS",
    )


def _row_from_csv(raw: Dict[str, str]) -> Dict[str, object]:
    return {
        "codigo": (raw.get("codigo") or "").strip(),
        "descripcion": (raw.get("descripcion") or "").strip(),
        "nivel": int(raw.get("nivel") or 0),
        "imputable": str(raw.get("imputable") or "").strip() in ("1", "true", "True", "sí", "si"),
        "alias": (raw.get("alias") or "").strip(),
        "capitulo": (raw.get("capitulo") or "").strip(),
    }


def load_plan_cuentas(path: Optional[Path] = None) -> List[Dict[str, object]]:
    """Carga el plan de cuentas CSV (default: package/demo o env)."""
    p = Path(path) if path else default_plan_path()
    if not p.is_file():
        return []
    with p.open(newline="", encoding="utf-8") as f:
        return [_row_from_csv(r) for r in csv.DictReader(f) if (r.get("codigo") or "").strip()]


@lru_cache(maxsize=4)
def _cached_plan(path_str: str) -> tuple:
    rows = load_plan_cuentas(Path(path_str) if path_str else None)
    return tuple(tuple(sorted(r.items())) for r in rows)


def plan_as_dicts(path: Optional[Path] = None) -> List[Dict[str, object]]:
    key = str(path) if path else str(default_plan_path())
    return [dict(items) for items in _cached_plan(key)]


def plan_loaded(path: Optional[Path] = None) -> bool:
    return bool(plan_as_dicts(path))


def imputable_accounts(path: Optional[Path] = None) -> List[Dict[str, object]]:
    return [r for r in plan_as_dicts(path) if r.get("imputable")]


def account_by_code(codigo: str, path: Optional[Path] = None) -> Optional[Dict[str, object]]:
    code = (codigo or "").strip()
    if not code:
        return None
    for r in plan_as_dicts(path):
        if r.get("codigo") == code:
            return r
    return None


def is_imputable(codigo: str, path: Optional[Path] = None) -> bool:
    acc = account_by_code(codigo, path)
    return bool(acc and acc.get("imputable"))


def index_by_alias(path: Optional[Path] = None) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for r in imputable_accounts(path):
        alias = str(r.get("alias") or "").strip().upper()
        if alias:
            out[alias] = str(r["codigo"])
    return out


def suggest_codes(query: str, *, limit: int = 20, path: Optional[Path] = None) -> List[Dict[str, object]]:
    q = (query or "").strip().lower()
    rows = imputable_accounts(path)
    if not q:
        return rows[:limit]
    scored: List[tuple] = []
    for r in rows:
        hay = f"{r.get('codigo')} {r.get('descripcion')} {r.get('alias')}".lower()
        if q in hay:
            scored.append((0 if hay.startswith(q) else 1, r))
    scored.sort(key=lambda t: (t[0], str(t[1].get("codigo"))))
    return [r for _, r in scored[:limit]]


def clear_plan_cache() -> None:
    _cached_plan.cache_clear()
