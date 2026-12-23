"""Búsqueda de cuentas en un plan Holistor."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Sequence

from facturia_matching.padron.holistor.plan_rows import _fold, imputable_accounts, plan_as_dicts


def _match_rows_for_query(
    rows: Sequence[Dict[str, object]],
    query: str,
    *,
    limit: int = 20,
) -> List[Dict[str, object]]:
    q = _fold(query or "")
    if not q:
        return list(rows[:limit])
    scored: List[tuple] = []
    for r in rows:
        hay = _fold(f"{r.get('codigo')} {r.get('descripcion')} {r.get('alias')}")
        if q in hay:
            scored.append((0 if hay.startswith(q) else 1, r))
    scored.sort(key=lambda t: (t[0], str(t[1].get("codigo"))))
    return [r for _, r in scored[:limit]]


def suggest_codes(
    query: str,
    *,
    limit: int = 20,
    path: Optional[Path] = None,
    imputable_only: bool = True,
) -> List[Dict[str, object]]:
    rows = imputable_accounts(path) if imputable_only else plan_as_dicts(path)
    return _match_rows_for_query(rows, query, limit=limit)


def suggest_codes_multi(
    queries: Sequence[str],
    *,
    limit: int = 20,
    path: Optional[Path] = None,
    imputable_only: bool = True,
) -> Dict[str, List[Dict[str, object]]]:
    """Busca varios términos en una sola lectura en memoria del plan."""
    rows = imputable_accounts(path) if imputable_only else plan_as_dicts(path)
    out: Dict[str, List[Dict[str, object]]] = {}
    for raw in queries or []:
        term = str(raw or "").strip()
        if not term or term in out:
            continue
        out[term] = _match_rows_for_query(rows, term, limit=limit)
    return out
