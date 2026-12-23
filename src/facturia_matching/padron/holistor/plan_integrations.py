"""Plan de cuentas Holistor (Google Sheets FacturIA + fallback Drive / CSV local).

Fuente principal: integraciones Google Sheets del cliente en FacturIA
(tabla ``company_google_sheets_integrations`` en ``PROCESS_SCHEMA``):
- Convención de nombre obligatoria: ``plan_cuentas_{empresa}`` o
  ``plan_cuentas_{empresa}_{sufijo}`` (permite varios planes por empresa, p. ej.
  ``plan_cuentas_tambo`` y ``plan_cuentas_tambo_inversiones``).
- Se descartan slugs genéricos/no-empresa (``demo``, ``imputables``) y nombres
  excluidos por defecto (``plan_cuentas_imputables``, ``Plan_Cluentas_imputables``)
  o vía ``HOLISTOR_PLAN_EXCLUDE`` (lista separada por comas).
- Las columnas en español (``Cuenta contable``, ``Descripción``, ``Nivel``,
  ``Imputabilidad``) se normalizan al leer la hoja, pero las hojas cuyo nombre
  no sigue ``plan_cuentas_{empresa}`` NO se incluyen como plan.

Fallback offline / tests (``HOLISTOR_PLAN_SKIP_DRIVE=1`` o sin MySQL):
``data/integrations.json`` + CSV locales (``plan_cuentas_{empresa}.csv``).
``plan_cuentas_demo.csv`` queda fuera del menú.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from facturia_matching.infra.cache import TtlCache
from facturia_matching.infra.paths import PROJECT_ROOT
from facturia_matching.infra.settings import holistor_settings
from facturia_matching.padron.holistor.paths import package_data_dir
from facturia_matching.padron.holistor.plan_rows import (
    _COL_CODE_KEYS,
    _COL_DESC_KEYS,
    _COL_IMPUTABLE_KEYS,
    _COL_NIVEL_KEYS,
    _fold,
)

logger = logging.getLogger(__name__)

_PLAN_PREFIX = "plan_cuentas_"

_HIDDEN_SLUGS = frozenset({"demo", "imputables"})

_DEFAULT_EXCLUDED_PLANS = frozenset(
    {
        "plan_cuentas_imputables",
        "plan_cluentas_imputables",
        "imputables",
    }
)

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,60}$")

_DRIVE_ID_RE = re.compile(r"(?:/file/d/|/d/|id=)([a-zA-Z0-9_-]{20,})")

_BARE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{20,}$")

_PKG_INTEGRATIONS = package_data_dir() / "integrations.json"

_OVERLAY_PATH = PROJECT_ROOT / "data" / "holistor" / "integrations.json"

_CACHE_DIR = PROJECT_ROOT / "data" / "holistor" / "cache"

_SHEETS_INTEGRATIONS_TABLE = "company_google_sheets_integrations"

# Caches en memoria con TTL para evitar re-leer MySQL / Google Sheets en cada búsqueda.
_integrations_cache: TtlCache[List[Dict[str, Any]]] = TtlCache("holistor.integrations")


def plan_cache_ttl() -> float:
    return holistor_settings().plan_cache_ttl


def slugify(raw: str) -> str:
    text = _fold(raw)
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return text[:41]


def drive_file_url(file_id: str) -> str:
    fid = (file_id or "").strip()
    if not fid:
        return ""
    return f"https://drive.google.com/file/d/{fid}/view"


def parse_drive_file_id(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    match = _DRIVE_ID_RE.search(text)
    if match:
        return match.group(1)
    if _BARE_ID_RE.fullmatch(text):
        return text
    return ""


def _read_integration_file(path: Path) -> Dict[str, Dict[str, object]]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("No se leyó %s: %s", path, exc)
        return {}
    if not isinstance(data, dict):
        return {}
    out: Dict[str, Dict[str, object]] = {}
    for key, row in data.items():
        if not isinstance(row, dict):
            continue
        slug = slugify(str(row.get("slug") or key))
        if not slug or slug in _HIDDEN_SLUGS or not _SLUG_RE.fullmatch(slug):
            continue
        aliases = row.get("aliases") or []
        if isinstance(aliases, str):
            aliases = [aliases]
        out[slug] = {
            "slug": slug,
            "label": str(row.get("label") or slug).strip() or slug,
            "aliases": [str(a).strip() for a in aliases if str(a).strip()],
            "drive_file_id": str(row.get("drive_file_id") or "").strip(),
            "filename": str(row.get("filename") or f"{_PLAN_PREFIX}{slug}.csv").strip(),
        }
    return out


def _plan_roots() -> List[Path]:
    roots = [package_data_dir()]
    repo = None
    here = Path(__file__).resolve().parent
    for parent in [here, *here.parents]:
        candidate = parent / "docs" / "fixtures" / "holistor"
        if candidate.is_dir():
            repo = candidate
            break
    if repo is not None:
        roots.append(repo)
    env = holistor_settings().plan_dir
    if env:
        extra = Path(env)
        if extra.is_dir():
            roots.append(extra)
    connected = _CACHE_DIR.parent / "planes"
    if connected.is_dir():
        roots.append(connected)
    return roots


def _local_plan_file(slug: str) -> Optional[Path]:
    name = f"{_PLAN_PREFIX}{slug}.csv"
    for root in _plan_roots():
        path = root / name
        if path.is_file():
            return path
    return None


def _skip_remote_plans() -> bool:
    return holistor_settings().plan_skip_remote


def _parse_selected_columns(raw: Any) -> List[str]:
    if isinstance(raw, (list, tuple)):
        return [str(c).strip() for c in raw if str(c or "").strip()]
    text = str(raw or "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(c).strip() for c in parsed if str(c or "").strip()]
        except ValueError:
            pass
    return [part.strip() for part in text.split(",") if part.strip()]


def _columns_look_like_plan(columns: Sequence[str]) -> bool:
    folded = {_fold(c) for c in columns if c}
    if not folded:
        return False
    return (
        bool(folded & _COL_CODE_KEYS)
        and bool(folded & _COL_DESC_KEYS)
        and bool(folded & _COL_NIVEL_KEYS)
        and bool(folded & _COL_IMPUTABLE_KEYS)
    )


def _parse_plan_name_parts(raw_name: str) -> Tuple[str, str, str]:
    """Devuelve ``(slug, empresa_slug, suffix)`` desde el nombre de la integración."""
    norm = slugify(raw_name)
    if norm.startswith(_PLAN_PREFIX):
        rest = norm[len(_PLAN_PREFIX):].strip("_")
        if not rest:
            return "", "", ""
        parts = rest.split("_", 1)
        empresa_slug = parts[0]
        suffix = parts[1] if len(parts) > 1 else ""
        return rest, empresa_slug, suffix
    return norm, norm, ""


def excluded_plan_tokens() -> frozenset[str]:
    """Nombres/slugs excluidos por defecto + env ``HOLISTOR_PLAN_EXCLUDE`` (CSV)."""
    tokens = set(_DEFAULT_EXCLUDED_PLANS)
    for item in holistor_settings().plan_exclude:
        tokens.add(_fold(item))
        slug = slugify(item)
        if slug:
            tokens.add(slug)
    return frozenset(tokens)


def is_plan_excluded(raw_name: str, *, slug: str = "", empresa_slug: str = "") -> bool:
    """True si el nombre, slug o empresa del plan está excluido o es genérico."""
    s = slugify(slug) if slug else ""
    e = slugify(empresa_slug) if empresa_slug else ""
    if s in _HIDDEN_SLUGS or e in _HIDDEN_SLUGS:
        return True
    excluded = excluded_plan_tokens()
    candidates = {_fold(raw_name), slugify(raw_name), s, e}
    if s:
        candidates.add(f"{_PLAN_PREFIX}{s}")
    return bool({c for c in candidates if c} & excluded)


def is_plan_integration(row: Dict[str, Any]) -> bool:
    """True si la integración Sheets de FacturIA sigue ``plan_cuentas_{empresa}[_{sufijo}]``
    y no está excluida (ni es un slug genérico como ``demo`` o ``imputables``).
    """
    if not isinstance(row, dict):
        return False
    if not str(row.get("spreadsheet_id") or "").strip():
        return False
    if row.get("is_active") is not None and int(row.get("is_active") or 0) == 0:
        return False
    if row.get("deleted_at") not in (None, ""):
        return False
    raw_name = str(row.get("name") or "").strip()
    norm_name = slugify(raw_name)
    if not norm_name.startswith(_PLAN_PREFIX):
        return False
    rest, empresa_slug, _suffix = _parse_plan_name_parts(raw_name)
    if not rest or not empresa_slug:
        return False
    if is_plan_excluded(raw_name, slug=rest, empresa_slug=empresa_slug):
        return False
    return True


def _coerce_company_id(company_id: Optional[int | str]) -> Optional[int]:
    if company_id is None or isinstance(company_id, bool):
        return None
    text = str(company_id).strip()
    if not text:
        return None
    try:
        val = int(text)
    except ValueError:
        return None
    return val if val > 0 else None


def _load_facturia_sheet_integrations(
    company_id: Optional[int | str] = None,
    *,
    force: bool = False,
) -> List[Dict[str, Any]]:
    """Lee integraciones Google Sheets activas desde MySQL FacturIA (con cache TTL)."""
    if _skip_remote_plans():
        return []
    cid = _coerce_company_id(company_id)
    cache_key = str(cid) if cid is not None else "all"
    ttl = plan_cache_ttl()
    fresh = None if force else _integrations_cache.get(cache_key, ttl=ttl)
    if fresh is not None:
        return [dict(r) for r in fresh]
    stale = _integrations_cache.get_stale(cache_key) or []
    try:
        from facturia_matching.infra.config import (
            PROCESS_SCHEMA,
            _mysql_table_ref,
            get_mysql_connection,
        )
    except Exception:
        return [dict(r) for r in stale]
    table = _mysql_table_ref(PROCESS_SCHEMA, _SHEETS_INTEGRATIONS_TABLE)
    where = [
        "`is_active` = 1",
        "`deleted_at` IS NULL",
        "`spreadsheet_id` IS NOT NULL",
        "`spreadsheet_id` != ''",
    ]
    params: List[Any] = []
    if cid is not None:
        where.append("`company_id` = %s")
        params.append(cid)
    sql = (
        f"SELECT id, company_id, name, spreadsheet_url, spreadsheet_id, "
        f"sheet_title, sheet_gid, selected_columns, is_active, deleted_at "
        f"FROM {table} WHERE {' AND '.join(where)} ORDER BY id ASC"
    )
    try:
        conn = get_mysql_connection()
    except Exception as exc:
        logger.debug("MySQL no disponible para planes Holistor: %s", exc)
        return [dict(r) for r in stale]
    try:
        cur = conn.cursor(dictionary=True)
        try:
            cur.execute(sql, tuple(params))
            rows = [row for row in (cur.fetchall() or []) if isinstance(row, dict)]
            if ttl > 0:
                _integrations_cache.set(cache_key, [dict(r) for r in rows])
            return rows
        finally:
            cur.close()
    except Exception as exc:
        logger.warning("Error leyendo %s: %s", _SHEETS_INTEGRATIONS_TABLE, exc)
        return [dict(r) for r in stale]
    finally:
        conn.close()


def _offline_fallback_planes() -> List[Dict[str, object]]:
    """Planes de respaldo local (integrations.json + CSV locales)."""
    merged = _read_integration_file(_PKG_INTEGRATIONS)
    merged.update(_read_integration_file(_OVERLAY_PATH))
    for root in _plan_roots():
        for path in sorted(root.glob(f"{_PLAN_PREFIX}*.csv")):
            slug = path.stem[len(_PLAN_PREFIX):]
            if not slug or slug in _HIDDEN_SLUGS or slug in merged:
                continue
            if not _SLUG_RE.fullmatch(slug):
                continue
            merged[slug] = {
                "slug": slug,
                "label": slug,
                "aliases": [slug],
                "drive_file_id": "",
                "filename": path.name,
            }
    rows: List[Dict[str, object]] = []
    for slug in sorted(merged):
        rec = dict(merged[slug])
        fid = str(rec.get("drive_file_id") or "")
        local = _local_plan_file(slug)
        _, empresa_slug, suffix = _parse_plan_name_parts(f"{_PLAN_PREFIX}{slug}")
        plan_name = f"{_PLAN_PREFIX}{slug}"
        if is_plan_excluded(plan_name, slug=slug, empresa_slug=empresa_slug or slug):
            continue
        rec["name"] = plan_name
        rec["empresa"] = empresa_slug or slug
        rec["suffix"] = suffix
        rec["integration_id"] = None
        rec["company_id"] = None
        rec["spreadsheet_id"] = ""
        rec["spreadsheet_url"] = ""
        rec["sheet_title"] = ""
        rec["sheet_gid"] = ""
        rec["hoja"] = str(rec.get("filename") or f"{_PLAN_PREFIX}{slug}.csv")
        rec["drive_url"] = drive_file_url(fid)
        rec["local_fallback"] = str(local) if local else ""
        rec["source"] = "drive" if fid else "archivo"
        rows.append(rec)
    return rows


def _plan_record_from_sheet_row(
    row: Dict[str, Any],
    meta_by_slug: Dict[str, Dict[str, object]],
) -> Optional[Dict[str, object]]:
    raw_name = str(row.get("name") or "").strip()
    slug, empresa_slug, suffix = _parse_plan_name_parts(raw_name)
    if not slug or slug in _HIDDEN_SLUGS:
        return None
    meta = meta_by_slug.get(slug) or {}
    label = str(meta.get("label") or raw_name or slug).strip()
    aliases = list(meta.get("aliases") or [])
    for candidate in (slug, raw_name, empresa_slug):
        if candidate and candidate not in aliases:
            aliases.append(candidate)
    sid = str(row.get("spreadsheet_id") or "").strip()
    gid = str(row.get("sheet_gid") or "").strip()
    sheet_title = str(row.get("sheet_title") or "").strip()
    local = _local_plan_file(slug)
    return {
        "name": raw_name or f"{_PLAN_PREFIX}{slug}",
        "slug": slug,
        "empresa": empresa_slug or slug,
        "suffix": suffix,
        "label": label,
        "aliases": aliases,
        "integration_id": row.get("id"),
        "company_id": row.get("company_id"),
        "spreadsheet_id": sid,
        "spreadsheet_url": str(row.get("spreadsheet_url") or "").strip(),
        "sheet_title": sheet_title,
        "sheet_gid": gid,
        "hoja": sheet_title or raw_name or slug,
        "selected_columns": _parse_selected_columns(row.get("selected_columns")),
        "drive_file_id": str(meta.get("drive_file_id") or ""),
        "drive_url": drive_file_url(str(meta.get("drive_file_id") or "")),
        "filename": str(meta.get("filename") or f"{_PLAN_PREFIX}{slug}.csv"),
        "local_fallback": str(local) if local else "",
        "source": "sheets",
    }


def list_planes(
    *,
    company_id: Optional[int | str] = None,
    empresa: Optional[str] = None,
) -> List[Dict[str, object]]:
    """Lista planes de cuentas disponibles (Sheets FacturIA o fallback local).

    Si se pasa ``empresa``, filtra los planes que matchean esa empresa.
    """
    meta_by_slug = _read_integration_file(_PKG_INTEGRATIONS)
    meta_by_slug.update(_read_integration_file(_OVERLAY_PATH))

    sheet_rows = _load_facturia_sheet_integrations(company_id=company_id)
    planes: List[Dict[str, object]] = []
    seen_slugs: set[str] = set()
    for row in sheet_rows:
        if not is_plan_integration(row):
            continue
        rec = _plan_record_from_sheet_row(row, meta_by_slug)
        if not rec:
            continue
        slug = str(rec["slug"])
        if slug in seen_slugs:
            # Si hay duplicados con mismo slug, gana el más reciente (id mayor).
            planes = [p for p in planes if p["slug"] != slug]
        seen_slugs.add(slug)
        planes.append(rec)

    if not planes:
        planes = _offline_fallback_planes()
    else:
        planes.sort(key=lambda item: (str(item.get("empresa") or ""), str(item.get("slug") or "")))

    if (empresa or "").strip():
        return matching_planes_for_empresa(str(empresa), planes)
    return planes


def list_empresas(company_id: Optional[int | str] = None) -> List[Dict[str, object]]:
    """Planes conectados. El demo no entra. Compatible con callers previos."""
    return list_planes(company_id=company_id)


def matching_planes_for_empresa(
    raw: str,
    planes: Sequence[Dict[str, object]],
) -> List[Dict[str, object]]:
    """Planes que corresponden a ``raw`` (slug empresa, nombre de plan o alias)."""
    query = (raw or "").strip()
    if not query:
        return []
    key = slugify(query)
    folded = _fold(query)
    matches: List[Dict[str, object]] = []
    for item in planes:
        slug = str(item.get("slug") or "")
        emp = str(item.get("empresa") or "")
        name = str(item.get("name") or "")
        if (
            slug == key
            or emp == key
            or (key and slug.startswith(f"{key}_"))
            or _fold(slug) == folded
            or _fold(name) == folded
        ):
            matches.append(dict(item))
            continue
        names = [str(item.get("label") or ""), *[str(a) for a in item.get("aliases") or []]]
        folded_names = {_fold(n) for n in names if n}
        slug_names = {slugify(n) for n in names if n}
        if folded in folded_names or key in slug_names:
            matches.append(dict(item))
    if matches:
        return matches
    if len(folded) < 4:
        return []
    hits: List[Dict[str, object]] = []
    for item in planes:
        blob_parts = [
            str(item.get("slug") or ""),
            str(item.get("name") or ""),
            str(item.get("empresa") or ""),
            str(item.get("label") or ""),
        ]
        blob_parts.extend(str(a) for a in item.get("aliases") or [])
        blob = _fold(" ".join(blob_parts))
        alias_hit = any(
            len(_fold(str(alias))) >= 4 and _fold(str(alias)) in folded
            for alias in item.get("aliases") or []
        )
        if folded in blob or alias_hit:
            hits.append(dict(item))
    return hits


def resolve_plan(
    raw: str,
    *,
    company_id: Optional[int | str] = None,
    planes: Optional[Sequence[Dict[str, object]]] = None,
) -> Optional[Dict[str, object]]:
    """Resuelve un plan específico por nombre exacto, slug o integration_id."""
    query = (raw or "").strip()
    if not query:
        return None
    items = list(planes) if planes is not None else list_planes(company_id=company_id)
    key = slugify(query)
    folded = _fold(query)
    for item in items:
        if (
            _fold(str(item.get("name") or "")) == folded
            or str(item.get("slug") or "") == key
            or (item.get("integration_id") is not None and str(item["integration_id"]) == query)
        ):
            return dict(item)
    matches = matching_planes_for_empresa(query, items)
    if len(matches) == 1:
        return matches[0]
    return None


def resolve_integration(
    raw: str,
    *,
    company_id: Optional[int | str] = None,
) -> Optional[Dict[str, object]]:
    """Slug, alias o nombre. Vacío o ambiguo → None (no cae al demo)."""
    query = (raw or "").strip()
    if not query:
        return None
    items = list_planes(company_id=company_id)
    matches = matching_planes_for_empresa(query, items)
    if len(matches) == 1:
        return matches[0]
    # Si hay varios planes de la misma empresa, exact match de nombre completo gana.
    folded = _fold(query)
    for item in matches:
        if _fold(str(item.get("name") or "")) == folded:
            return item
    return None
