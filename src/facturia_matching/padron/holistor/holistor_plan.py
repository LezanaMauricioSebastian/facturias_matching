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

import csv
import io
import json
import logging
import os
import re
import time
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from facturia_matching.infra.paths import PROJECT_ROOT
from facturia_matching.padron.holistor.paths import package_data_dir, resolve_holistor_file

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

_COL_CODE_KEYS = frozenset({"codigo", "cuenta contable", "cuenta_cod", "cuenta", "cod_cuenta"})
_COL_DESC_KEYS = frozenset({"descripcion", "nombre", "cuenta_nombre"})
_COL_NIVEL_KEYS = frozenset({"nivel"})
_COL_IMPUTABLE_KEYS = frozenset({"imputable", "imputabilidad"})
_COL_ALIAS_KEYS = frozenset({"alias"})
_COL_CAPITULO_KEYS = frozenset({"capitulo"})

DEFAULT_PLAN_CACHE_TTL = 300  # 5 min

# Caches en memoria con TTL para evitar re-leer MySQL / Google Sheets en cada búsqueda.
_INTEGRATIONS_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_MATERIALIZED_PLAN_CACHE: Dict[str, Tuple[float, Path]] = {}

_FREQUENT_ACCOUNT_KEYWORDS = (
    "iva credito fiscal",
    "mercader",
    "proveedor",
    "caja",
    "banco",
    "tarjeta",
    "acreedor",
    "deuda",
    "embalaje",
    "flete",
    "gastos varios",
    "servicios",
    "alquiler",
    "sueldo",
    "honorario",
)


def plan_cache_ttl() -> float:
    raw = (os.getenv("HOLISTOR_PLAN_CACHE_TTL") or "").strip()
    if not raw:
        return float(DEFAULT_PLAN_CACHE_TTL)
    try:
        return max(0.0, float(raw))
    except ValueError:
        return float(DEFAULT_PLAN_CACHE_TTL)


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
    env = (os.getenv("HOLISTOR_PLAN_DIR") or "").strip()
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
    for var in ("HOLISTOR_PLAN_SKIP_DRIVE", "HOLISTOR_PLAN_SKIP_SHEETS"):
        if (os.getenv(var) or "").strip().lower() in ("1", "true", "yes"):
            return True
    return False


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
    raw = (os.getenv("HOLISTOR_PLAN_EXCLUDE") or "").strip()
    if raw:
        for part in raw.split(","):
            item = part.strip()
            if not item:
                continue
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
    now = time.monotonic()
    cached = _INTEGRATIONS_CACHE.get(cache_key)
    if not force and ttl > 0 and cached is not None and (now - cached[0]) < ttl:
        return [dict(r) for r in cached[1]]
    try:
        from facturia_matching.infra.config import (
            PROCESS_SCHEMA,
            _mysql_table_ref,
            get_mysql_connection,
        )
    except Exception:
        return [dict(r) for r in cached[1]] if cached is not None else []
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
        return [dict(r) for r in cached[1]] if cached is not None else []
    try:
        cur = conn.cursor(dictionary=True)
        try:
            cur.execute(sql, tuple(params))
            rows = [row for row in (cur.fetchall() or []) if isinstance(row, dict)]
            if ttl > 0:
                _INTEGRATIONS_CACHE[cache_key] = (now, [dict(r) for r in rows])
            return rows
        finally:
            cur.close()
    except Exception as exc:
        logger.warning("Error leyendo %s: %s", _SHEETS_INTEGRATIONS_TABLE, exc)
        return [dict(r) for r in cached[1]] if cached is not None else []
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


def facturia_integrations_url() -> str:
    """URL de integraciones Google Sheets de FacturIA (override: ``FACTURIA_BASE_URL``)."""
    try:
        from facturia_matching.facturia.erp_import_webhook import resolve_facturia_base_url

        base = (resolve_facturia_base_url() or "").strip().rstrip("/")
    except Exception:
        base = ""
    if not base:
        base = "https://facturia.sudata.co"
    return f"{base}/client/facturias/integrations"


def configure_plan_guidance(empresa: str = "") -> Dict[str, str]:
    """Mensaje y URL de FacturIA para configurar un plan de cuentas faltante."""
    url = facturia_integrations_url()
    who = (empresa or "").strip()
    if who:
        norm = slugify(who)
        if norm.startswith(_PLAN_PREFIX):
            slug = norm[len(_PLAN_PREFIX):].strip("_") or "{empresa}"
        else:
            slug = norm or "{empresa}"
    else:
        slug = "{empresa}"
    expected_name = f"{_PLAN_PREFIX}{slug}"
    target_label = who or "otra empresa"
    msg = (
        f"Para usar el plan de {target_label} hay que crear una integración de Google Sheets "
        f"en {url} con el nombre {expected_name}. "
        "Después de guardarla, volvé a pedir list_holistor_planes (aparece sola, sin deploy)."
    )
    return {
        "configure_url": url,
        "expected_name": expected_name,
        "next_step": msg,
    }


def needs_plan_payload(
    *,
    empresa: str = "",
    plan: str = "",
    candidates: Optional[Sequence[Dict[str, object]]] = None,
    company_id: Optional[int | str] = None,
) -> Dict[str, object]:
    items = list(candidates) if candidates is not None else list_planes(company_id=company_id)
    planes_out = [
        {
            "name": str(item.get("name") or ""),
            "slug": str(item.get("slug") or ""),
            "empresa": str(item.get("empresa") or ""),
            "label": str(item.get("label") or ""),
            "hoja": str(item.get("hoja") or ""),
            "source": str(item.get("source") or ""),
        }
        for item in items
    ]
    who = (empresa or "").strip()
    want_plan = (plan or "").strip()
    if want_plan:
        error = f"No se encontró un único plan de cuentas para {want_plan}."
        decir = f"No encontré el plan {want_plan}. ¿Cuál de estos uso?"
    elif who:
        error = f"Hay más de un plan de cuentas para {who}. Elegí cuál usar."
        decir = f"Hay más de un plan para {who}. ¿Cuál uso para el asiento?"
    else:
        error = "Elegí qué plan de cuentas usar."
        decir = "Hay más de un plan de cuentas. ¿Cuál uso para el asiento?"
    out: Dict[str, object] = {
        "ok": False,
        "needs_plan": True,
        "empresa": who,
        "planes": planes_out,
        "error": error,
        "decir": decir,
        "message": (
            "Decile al contador solo el texto de decir y la lista, en español. "
            "No menciones needs_plan ni el nombre del tool. "
            "Cuando elija, llamá select_holistor_plan(empresa=..., plan=...) "
            "o reintentá con plan=<nombre>."
        ),
    }
    if not planes_out:
        guidance = configure_plan_guidance(who or want_plan)
        out["configure_url"] = guidance["configure_url"]
        out["expected_name"] = guidance["expected_name"]
        out["next_step"] = guidance["next_step"]
        out["message"] = guidance["next_step"]
        out["decir"] = (
            "Ese plan de cuentas no está cargado. "
            f"Hay que crear la integración {guidance['expected_name']} en FacturIA."
        )
    return out


def needs_empresa_payload(
    raw: str = "",
    *,
    company_id: Optional[int | str] = None,
) -> Dict[str, object]:
    items = list_planes(company_id=company_id)
    empresas = [
        {
            "slug": item["slug"],
            "empresa": item.get("empresa") or item["slug"],
            "name": item.get("name") or f"{_PLAN_PREFIX}{item['slug']}",
            "label": item["label"],
        }
        for item in items
    ]
    who = (raw or "").strip()
    if who:
        error = f"No hay plan de cuentas para {who}."
        decir = f"No hay plan de cuentas para {who}. ¿Cuál de estos uso?"
    else:
        error = "Falta la empresa del plan de cuentas."
        decir = "Para armar el asiento necesito el plan de cuentas. ¿Cuál uso?"
    out: Dict[str, object] = {
        "ok": False,
        "needs_empresa": True,
        "empresas": empresas,
        "planes": empresas,
        "error": error,
        "decir": decir,
        "message": (
            "Decile al contador solo el texto de decir y la lista, en español. "
            "No menciones needs_empresa, ni que vas a probar sin empresa, "
            "ni el nombre del tool. No armes el Excel hasta que elija."
        ),
    }
    if who or not empresas:
        guidance = configure_plan_guidance(who)
        out["configure_url"] = guidance["configure_url"]
        out["expected_name"] = guidance["expected_name"]
        out["next_step"] = guidance["next_step"]
        if not empresas:
            out["message"] = guidance["next_step"]
            out["decir"] = (
                "Todavía no hay un plan de cuentas cargado. "
                f"Hay que crear la integración {guidance['expected_name']} en FacturIA."
            )
    return out


def resolve_plan_selection(
    *,
    empresa: str = "",
    plan: str = "",
    company_id: Optional[int | str] = None,
    active_plan: Optional[str] = None,
) -> Tuple[Optional[Dict[str, object]], Optional[Dict[str, object]]]:
    """Resuelve el plan a usar con precedencia: ``plan`` > ``active_plan`` > ``empresa``.

    Devuelve ``(record, error_payload)``. Si falta empresa devuelve ``needs_empresa``;
    si hay varios planes para la misma empresa sin selección devuelve ``needs_plan``.
    """
    items = list_planes(company_id=company_id)
    want_plan = (plan or "").strip()
    who = (empresa or "").strip()

    if want_plan:
        rec = resolve_plan(want_plan, company_id=company_id, planes=items)
        if rec is not None:
            return rec, None
        return None, needs_plan_payload(
            empresa=who, plan=want_plan, candidates=items, company_id=company_id
        )

    if active_plan and str(active_plan).strip():
        rec = resolve_plan(str(active_plan).strip(), company_id=company_id, planes=items)
        if rec is not None:
            return rec, None

    if not who:
        return None, needs_empresa_payload("", company_id=company_id)

    matches = matching_planes_for_empresa(who, items)
    if len(matches) == 1:
        return matches[0], None
    if len(matches) > 1:
        return None, needs_plan_payload(
            empresa=who, candidates=matches, company_id=company_id
        )
    return None, needs_empresa_payload(who, company_id=company_id)


def _download_drive_csv(file_id: str) -> bytes:
    from facturia_matching.padron.excel.sheet_client import _drive_download_bytes

    return _drive_download_bytes(file_id)


def _fetch_sheet_rows(
    spreadsheet_id: str,
    *,
    gid: Optional[str] = None,
    sheet_title: Optional[str] = None,
    force: bool = False,
) -> List[Dict[str, str]]:
    """Lee filas de un Google Sheet compartido a la service account."""
    from facturia_matching.padron.excel.google_sheets import (
        list_spreadsheet_sheets,
        service_account_configured,
    )
    from facturia_matching.padron.excel.sheet_loader import fetch_sheet

    sid = (spreadsheet_id or "").strip()
    if not sid:
        return []
    use_gid = (gid or "").strip() or None
    if not use_gid and sheet_title and service_account_configured():
        try:
            meta = list_spreadsheet_sheets(sid)
            match = next(
                (
                    s
                    for s in meta.get("sheets") or []
                    if str(s.get("title") or "").casefold() == sheet_title.strip().casefold()
                ),
                None,
            )
            if match:
                use_gid = str(match.get("gid") or "") or None
        except Exception as exc:
            logger.warning("No se pudo resolver sheet_title=%s en %s: %s", sheet_title, sid, exc)
    return fetch_sheet(spreadsheet_id=sid, gid=use_gid, force=force)


def _write_normalized_plan_csv(slug: str, rows: Sequence[Dict[str, Any]]) -> Optional[Path]:
    normalized = [_row_from_csv(r) for r in rows if isinstance(r, dict)]
    normalized = [r for r in normalized if r.get("codigo")]
    if not normalized:
        return None
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf,
        fieldnames=["codigo", "descripcion", "nivel", "imputable", "alias", "capitulo"],
    )
    writer.writeheader()
    for r in normalized:
        writer.writerow(
            {
                "codigo": r["codigo"],
                "descripcion": r["descripcion"],
                "nivel": r["nivel"],
                "imputable": "1" if r["imputable"] else "0",
                "alias": r["alias"],
                "capitulo": r["capitulo"],
            }
        )
    content = buf.getvalue().encode("utf-8")
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    dest = _CACHE_DIR / f"plan_sheet_{slug}.csv"
    if not dest.is_file() or dest.read_bytes() != content:
        dest.write_bytes(content)
        clear_plan_cache()
    return dest


def materialize_plan(
    empresa: str = "",
    *,
    plan: str = "",
    company_id: Optional[int | str] = None,
    record: Optional[Dict[str, object]] = None,
    force: bool = False,
) -> Optional[Path]:
    """CSV local del plan: cache TTL en memoria → Sheets FacturIA → Drive → CSV local."""
    rec = record
    if rec is None:
        rec, _err = resolve_plan_selection(
            empresa=empresa,
            plan=plan,
            company_id=company_id,
        )
    if not rec:
        return None
    slug = str(rec["slug"])
    skip_remote = _skip_remote_plans()
    sid = str(rec.get("spreadsheet_id") or "").strip()
    gid = str(rec.get("sheet_gid") or "").strip()
    cache_key = f"{slug}:{sid}:{gid}:{_CACHE_DIR}:{1 if skip_remote else 0}"
    ttl = plan_cache_ttl()
    now = time.monotonic()
    cached_entry = _MATERIALIZED_PLAN_CACHE.get(cache_key)
    if (
        not force
        and ttl > 0
        and cached_entry is not None
        and (now - cached_entry[0]) < ttl
        and cached_entry[1].is_file()
    ):
        return cached_entry[1]

    resolved_path: Optional[Path] = None
    if sid and not skip_remote:
        try:
            sheet_rows = _fetch_sheet_rows(
                sid,
                gid=gid or None,
                sheet_title=str(rec.get("sheet_title") or "").strip() or None,
                force=force,
            )
            dest = _write_normalized_plan_csv(slug, sheet_rows)
            if dest is not None:
                resolved_path = dest
        except Exception as exc:
            logger.warning("Sheet plan %s (%s): %s. Uso fallback local.", slug, sid, exc)

    if resolved_path is None:
        fid = str(rec.get("drive_file_id") or "").strip()
        if fid and not skip_remote:
            try:
                raw = _download_drive_csv(fid)
                if raw:
                    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
                    dest = _CACHE_DIR / f"{_PLAN_PREFIX}{slug}.csv"
                    dest.write_bytes(raw)
                    _cached_plan.cache_clear()
                    resolved_path = dest
            except Exception as exc:
                logger.warning("Drive plan %s (%s): %s. Uso el CSV local.", slug, fid, exc)

    if resolved_path is None:
        cached_sheet = _CACHE_DIR / f"plan_sheet_{slug}.csv"
        if cached_sheet.is_file():
            resolved_path = cached_sheet
    if resolved_path is None:
        local = _local_plan_file(slug)
        if local is not None:
            resolved_path = local
    if resolved_path is None:
        cached = _CACHE_DIR / f"{_PLAN_PREFIX}{slug}.csv"
        if cached.is_file():
            resolved_path = cached

    if resolved_path is not None and ttl > 0:
        _MATERIALIZED_PLAN_CACHE[cache_key] = (now, resolved_path)
    return resolved_path


def _system_accounts_detail(path: Path) -> Dict[str, Dict[str, str]]:
    out: Dict[str, Dict[str, str]] = {}
    for role in ("iva", "mercaderia", "proveedores"):
        code = role_code(role, path)
        acc = account_by_code(code, path) if code else None
        out[role] = {
            "codigo": code,
            "descripcion": str((acc or {}).get("descripcion") or ""),
        }
    return out


def _frequent_accounts(imp_rows: Sequence[Dict[str, object]], *, limit: int = 20) -> List[Dict[str, str]]:
    found: List[Dict[str, str]] = []
    seen: set[str] = set()
    for kw in _FREQUENT_ACCOUNT_KEYWORDS:
        for r in imp_rows:
            code = str(r.get("codigo") or "")
            if not code or code in seen:
                continue
            blob = _fold(f"{r.get('descripcion')} {r.get('alias')}")
            if kw in blob:
                seen.add(code)
                found.append(
                    {
                        "codigo": code,
                        "descripcion": str(r.get("descripcion") or ""),
                        "capitulo": str(r.get("capitulo") or ""),
                    }
                )
                break
        if len(found) >= limit:
            break
    return found


def _chapters_summary(imp_rows: Sequence[Dict[str, object]]) -> List[Dict[str, object]]:
    by_cap: Dict[str, List[Dict[str, object]]] = {}
    for r in imp_rows:
        cap = str(r.get("capitulo") or "").strip() or "Sin capítulo"
        by_cap.setdefault(cap, []).append(r)
    out: List[Dict[str, object]] = []
    for cap, rows in by_cap.items():
        out.append(
            {
                "capitulo": cap,
                "imputables": len(rows),
                "ejemplos": [
                    {"codigo": str(x.get("codigo") or ""), "descripcion": str(x.get("descripcion") or "")}
                    for x in rows[:4]
                ],
            }
        )
    return out


def summarize_plan(
    rec: Dict[str, object],
    *,
    company_id: Optional[int | str] = None,
    sample_size: int = 5,
    include_details: bool = False,
) -> Dict[str, object]:
    """Resumen de un plan: cantidad de cuentas, ejemplos y cuentas de sistema."""
    out: Dict[str, object] = {
        "name": str(rec.get("name") or ""),
        "slug": str(rec.get("slug") or ""),
        "empresa": str(rec.get("empresa") or rec.get("slug") or ""),
        "suffix": str(rec.get("suffix") or ""),
        "label": str(rec.get("label") or rec.get("name") or rec.get("slug") or ""),
        "source": str(rec.get("source") or ""),
        "integration_id": rec.get("integration_id"),
        "spreadsheet_id": str(rec.get("spreadsheet_id") or ""),
        "sheet_title": str(rec.get("sheet_title") or ""),
        "sheet_gid": str(rec.get("sheet_gid") or ""),
        "hoja": str(rec.get("hoja") or rec.get("sheet_title") or rec.get("filename") or ""),
    }
    path = materialize_plan(record=rec, company_id=company_id)
    if path is None:
        out.update(
            {
                "cuentas_total": 0,
                "cuentas_imputables": 0,
                "ejemplos": [],
                "cuentas_sistema": {"iva": "", "mercaderia": "", "proveedores": ""},
                "cuentas_sistema_detalle": {
                    "iva": {"codigo": "", "descripcion": ""},
                    "mercaderia": {"codigo": "", "descripcion": ""},
                    "proveedores": {"codigo": "", "descripcion": ""},
                },
                "error": "No se pudo leer la hoja ni un CSV local de respaldo.",
            }
        )
        return out
    all_rows = plan_as_dicts(path)
    imp_rows = imputable_accounts(path)
    sys_detail = _system_accounts_detail(path)
    out.update(
        {
            "cuentas_total": len(all_rows),
            "cuentas_imputables": len(imp_rows),
            "ejemplos": [
                {"codigo": str(r.get("codigo") or ""), "descripcion": str(r.get("descripcion") or "")}
                for r in imp_rows[: max(1, int(sample_size or 5))]
            ],
            "cuentas_sistema": {k: v["codigo"] for k, v in sys_detail.items()},
            "cuentas_sistema_detalle": sys_detail,
        }
    )
    if include_details:
        out["capitulos"] = _chapters_summary(imp_rows)
        out["cuentas_frecuentes"] = _frequent_accounts(imp_rows)
    return out


def save_drive_integration(
    empresa: str,
    drive_file_id: str,
    *,
    label: str = "",
    filename: str = "",
) -> Dict[str, object]:
    """Agrega o pisa un plan en el overlay local (no toca el JSON del paquete)."""
    slug = slugify(empresa)
    if not slug or slug in _HIDDEN_SLUGS or not _SLUG_RE.fullmatch(slug):
        raise ValueError("Empresa inválida. Usá un nombre corto, por ejemplo tambo o gruca.")
    fid = parse_drive_file_id(drive_file_id) or (drive_file_id or "").strip()
    if not fid:
        raise ValueError("El link no es un archivo de Drive.")
    current = _read_integration_file(_OVERLAY_PATH)
    current[slug] = {
        "slug": slug,
        "label": (label or empresa).strip() or slug,
        "aliases": [slug],
        "drive_file_id": fid,
        "filename": filename.strip() or f"{_PLAN_PREFIX}{slug}.csv",
    }
    _OVERLAY_PATH.parent.mkdir(parents=True, exist_ok=True)
    _OVERLAY_PATH.write_text(
        json.dumps(current, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    clear_plan_cache()
    resolved = resolve_integration(slug)
    if not resolved:
        raise ValueError("No se pudo guardar el plan.")
    return resolved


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


def invalidate_plan_cache(slug: Optional[str] = None) -> None:
    """Invalida cache en memoria (de un slug o de todos los planes)."""
    if not slug:
        _INTEGRATIONS_CACHE.clear()
        _MATERIALIZED_PLAN_CACHE.clear()
        _cached_plan.cache_clear()
        return
    prefix = f"{slugify(slug)}:"
    for key in list(_MATERIALIZED_PLAN_CACHE.keys()):
        if key.startswith(prefix):
            _MATERIALIZED_PLAN_CACHE.pop(key, None)
    _cached_plan.cache_clear()


def clear_plan_cache() -> None:
    invalidate_plan_cache(None)


