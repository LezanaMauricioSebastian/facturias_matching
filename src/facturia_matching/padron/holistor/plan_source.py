"""Contenido de un plan Holistor: descarga (Sheets / Drive), CSV local y su cache."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from facturia_matching.infra.cache import registered_cache, TtlCache
from facturia_matching.padron.holistor.plan_integrations import (
    _CACHE_DIR,
    _HIDDEN_SLUGS,
    _integrations_cache,
    _local_plan_file,
    _OVERLAY_PATH,
    _PLAN_PREFIX,
    _read_integration_file,
    _skip_remote_plans,
    _SLUG_RE,
    logger,
    parse_drive_file_id,
    plan_cache_ttl,
    resolve_integration,
    slugify,
)
from facturia_matching.padron.holistor.plan_rows import _cached_plan, _row_from_csv
from facturia_matching.padron.holistor.plan_selection import resolve_plan_selection

_materialized_plan_cache: TtlCache[Path] = TtlCache("holistor.materialized_plan")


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
    cached_path = None if force else _materialized_plan_cache.get(cache_key, ttl=ttl)
    if cached_path is not None and cached_path.is_file():
        return cached_path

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
        _materialized_plan_cache.set(cache_key, resolved_path)
    return resolved_path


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


def invalidate_plan_cache(slug: Optional[str] = None) -> None:
    """Invalida cache en memoria (de un slug o de todos los planes)."""
    if not slug:
        _integrations_cache.clear()
        _materialized_plan_cache.clear()
        _cached_plan.cache_clear()
        return
    prefix = f"{slugify(slug)}:"
    _materialized_plan_cache.discard(lambda key: key.startswith(prefix))
    _cached_plan.cache_clear()


@registered_cache("holistor.plan")
def clear_plan_cache() -> None:
    invalidate_plan_cache(None)
