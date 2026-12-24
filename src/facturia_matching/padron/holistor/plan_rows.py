"""Plan de cuentas Holistor: leer y normalizar filas (CSV / Sheet) e indexarlas."""

from __future__ import annotations

import csv
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

from facturia_matching.padron.holistor.paths import resolve_holistor_file

_COL_CODE_KEYS = frozenset({"codigo", "cuenta contable", "cuenta_cod", "cuenta", "cod_cuenta"})

_COL_DESC_KEYS = frozenset({"descripcion", "nombre", "cuenta_nombre"})

_COL_NIVEL_KEYS = frozenset({"nivel"})

_COL_IMPUTABLE_KEYS = frozenset({"imputable", "imputabilidad"})

_COL_ALIAS_KEYS = frozenset({"alias"})

_COL_CAPITULO_KEYS = frozenset({"capitulo"})


def default_plan_path() -> Path:
    """Plan CSV legado: ``HOLISTOR_PLAN_CUENTAS`` → demo de package → fixture Tambo.

    El asiento por empresa no usa esto: va por :func:`materialize_plan`.
    """
    return resolve_holistor_file(
        "plan_cuentas_demo.csv",
        "plan_cuentas_tambo.csv",
        env_var="HOLISTOR_PLAN_CUENTAS",
    )


def _fold(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", text).casefold().strip()


def _pick_col(folded_row: Dict[str, Any], candidates: frozenset[str]) -> str:
    for key in candidates:
        if key in folded_row and folded_row[key] not in (None, ""):
            return str(folded_row[key]).strip()
    return ""


def _parse_imputable(raw: Any) -> bool:
    val = _fold(str(raw or ""))
    if not val:
        return False
    if val in ("0", "false", "no", "no imputable", "n"):
        return False
    if val in ("1", "true", "si", "imputable", "yes", "s", "x"):
        return True
    return False


def _row_from_csv(raw: Dict[str, Any]) -> Dict[str, object]:
    folded_row = {_fold(str(k or "")): v for k, v in (raw or {}).items()}
    codigo = _pick_col(folded_row, _COL_CODE_KEYS)
    descripcion = _pick_col(folded_row, _COL_DESC_KEYS)
    nivel_raw = _pick_col(folded_row, _COL_NIVEL_KEYS)
    try:
        nivel = int(float(nivel_raw)) if nivel_raw else 0
    except ValueError:
        nivel = 0
    imputable_raw = _pick_col(folded_row, _COL_IMPUTABLE_KEYS)
    alias = _pick_col(folded_row, _COL_ALIAS_KEYS)
    capitulo = _pick_col(folded_row, _COL_CAPITULO_KEYS)
    return {
        "codigo": codigo,
        "descripcion": descripcion,
        "nivel": nivel,
        "imputable": _parse_imputable(imputable_raw),
        "alias": alias,
        "capitulo": capitulo,
    }


def load_plan_cuentas(path: Optional[Path] = None) -> List[Dict[str, object]]:
    """Carga el plan de cuentas CSV (default: package/demo o env)."""
    p = Path(path) if path else default_plan_path()
    if not p.is_file():
        return []
    with p.open(newline="", encoding="utf-8") as f:
        rows = [_row_from_csv(r) for r in csv.DictReader(f)]
        return [r for r in rows if r.get("codigo")]


def _cache_key(path: Optional[Path]) -> tuple:
    p = Path(path) if path else default_plan_path()
    try:
        st = p.stat()
        return (str(p), st.st_mtime_ns, st.st_size)
    except OSError:
        return (str(p), 0, 0)


@lru_cache(maxsize=32)
def _cached_plan(path_str: str, mtime_ns: int, size: int) -> tuple:
    del mtime_ns, size
    rows = load_plan_cuentas(Path(path_str) if path_str else None)
    return tuple(tuple(sorted(r.items())) for r in rows)


def plan_as_dicts(path: Optional[Path] = None) -> List[Dict[str, object]]:
    key = _cache_key(path)
    return [dict(items) for items in _cached_plan(*key)]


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


def role_code(role: str, path: Optional[Path] = None) -> str:
    """Código imputable del rol en ese plan. Vacío si el plan no lo trae."""
    want = (role or "").strip().lower()
    rows = imputable_accounts(path)
    for row in rows:
        desc = _fold(str(row.get("descripcion") or ""))
        alias = _fold(str(row.get("alias") or ""))
        if want == "iva" and desc == "iva credito fiscal":
            return str(row["codigo"])
        if want == "mercaderia" and (alias == "merc" or desc in ("mercaderias", "mercadarias")):
            return str(row["codigo"])
        if want == "proveedores" and desc == "proveedor 1":
            return str(row["codigo"])
    if want == "proveedores":
        for row in rows:
            if _fold(str(row.get("descripcion") or "")) == "proveedores":
                return str(row["codigo"])
    return ""
