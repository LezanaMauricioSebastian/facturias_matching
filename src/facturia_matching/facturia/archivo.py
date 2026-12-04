"""Resolver rutas y archivos originales de FacturIA (foto/PDF del proceso).

Los bytes viven en GCS ``gs://facturias-sudata`` (o HTTP vía template opcional).
En MySQL solo hay paths en json_data (``archivo_original`` / ``factura.file_name``).

Estructura del bucket:
- prod:    ``conversion/{company_id}/{process_number}/{file}``
- staging: ``conversion-staging/{company_id}/{process_number}/{file}``

Los paths en json_data suelen usar el prefijo lógico ``conversion/…``; en staging
se reescriben a ``conversion-staging/…``. Si el basename no matchea, también se
prueba espacio ↔ ``_`` (incluido conservar ``_`` entre dígitos, p.ej. fechas
``7_10``), listar la carpeta del proceso y, como **última regla específica**,
colapsar segmentos de más bajo ``conversion/{cid}/{pn}/`` a un basename con
espacios (``Bai/10_10.pdf`` → ``Bai 10_10.pdf``). Recién después, cualquier
PDF/foto de la carpeta.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from facturia_matching.facturia.erp_import_webhook import resolve_facturia_base_url
from facturia_matching.infra.config import PROCESS_SCHEMA, resolve_process_schema
from facturia_matching.infra.env import env_strip

logger = logging.getLogger(__name__)

# Env: plantilla HTTP opcional (fallback). Placeholders: {base}, {path}, {path_encoded}, …
_FILE_URL_TEMPLATE_ENV = "FACTURIA_FILE_URL_TEMPLATE"
_GCS_BUCKET_ENV = "FACTURIA_GCS_BUCKET"
_DEFAULT_GCS_BUCKET = "facturias-sudata"

# Extensiones que el panel "Ver factura" puede mostrar.
_VIEWABLE_EXTS = {".pdf", ".jpg", ".jpeg", ".jfif", ".png", ".webp", ".gif", ".bmp"}
_IMAGE_EXTS = {".jpg", ".jpeg", ".jfif", ".png", ".webp", ".gif", ".bmp"}
# Sufijo típico de copia (Chrome/Windows): ``foo (1).pdf`` ↔ ``foo.pdf``.
_COPY_SUFFIX_RE = re.compile(r"\s*\(\d+\)$")
# conversion/{company}/{process}/{file} (también conversion-staging).
_CONVERSION_PATH_RE = re.compile(
    r"^(conversion(?:-staging)?)/([^/]+)/([^/]+)/(.+)$", re.IGNORECASE
)
_MISSING_ARCHIVO_MSG = (
    "No hay PDF ni foto para este comprobante en GCS "
    "(proceso sin imagen subida, o el nombre en FacturIA no matchea el archivo)."
)


def pick_archivo_raw(fac_wrap_json: Dict[str, Any]) -> str:
    """Extrae la ruta cruda desde el wrap ``facturas[i].json``."""
    if not isinstance(fac_wrap_json, dict):
        return ""
    raw = fac_wrap_json.get("archivo_original")
    if raw is not None and str(raw).strip():
        return str(raw).strip()
    fac = fac_wrap_json.get("factura")
    if isinstance(fac, dict):
        fn = fac.get("file_name")
        if fn is not None and str(fn).strip():
            return str(fn).strip()
    return ""


def normalize_archivo_path(
    raw: str,
    *,
    company_id: Optional[Any] = None,
    process_number: Optional[Any] = None,
) -> str:
    """Normaliza path relativo; si es solo basename, antepone conversion/{cid}/{pn}/.

    Si el path ya trae ``conversion/{otra_empresa}/{otro_pn}/…`` y se conoce el
    ``company_id`` / ``process_number`` del proceso cargado, reescribe esos
    segmentos (caso user1 + mismo nro en otra empresa con path cruzado).
    """
    path = str(raw or "").strip().lstrip("/")
    if not path:
        return ""
    # Evitar path traversal
    if ".." in path.split("/"):
        return ""
    cid = ""
    if company_id is not None and str(company_id).strip() != "":
        cid = str(company_id).strip()
    pn = ""
    if process_number is not None and str(process_number).strip() != "":
        pn = str(process_number).strip()
    if "/" in path:
        m = _CONVERSION_PATH_RE.match(path)
        if m and cid and pn:
            root, path_cid, path_pn, rest = m.groups()
            if path_cid != cid or path_pn != pn:
                return f"{root}/{cid}/{pn}/{rest}"
        return path
    if cid and pn:
        return f"conversion/{cid}/{pn}/{path}"
    return path


def archivo_paths_by_comprobante(
    json_data: Any,
    *,
    company_id: Optional[Any] = None,
    process_number: Optional[Any] = None,
) -> Dict[int, str]:
    """Mapa comprobante_idx (0-based) → path normalizado."""
    obj = json_data
    if isinstance(obj, str):
        try:
            obj = json.loads(obj)
        except Exception:
            return {}
    if not isinstance(obj, dict):
        return {}

    out: Dict[int, str] = {}
    idx = -1
    for fac_wrap in obj.get("facturas") or []:
        j = fac_wrap.get("json") if isinstance(fac_wrap, dict) else None
        if not isinstance(j, dict):
            continue
        idx += 1
        raw = pick_archivo_raw(j)
        path = normalize_archivo_path(
            raw, company_id=company_id, process_number=process_number
        )
        if path:
            out[idx] = path
    return out


def resolve_file_url_template() -> str:
    return env_strip(_FILE_URL_TEMPLATE_ENV)


def resolve_gcs_bucket() -> str:
    return env_strip(_GCS_BUCKET_ENV) or _DEFAULT_GCS_BUCKET


def is_staging_process_schema(process_schema: Optional[str] = None) -> bool:
    schema = resolve_process_schema(process_schema or PROCESS_SCHEMA)
    return "staging" in (schema or "").lower()


def _soft_underscore_to_space(name: str) -> str:
    """``_`` → espacio salvo entre dígitos (fechas ``7_10`` / ``13_10``).

    FacturIA suele guardar ``la_alemana_7_10.pdf`` en json y el blob real como
    ``la alemana 7_10.pdf`` (espacios en el nombre, guion bajo en la fecha).
    """
    chars: List[str] = []
    for i, ch in enumerate(name):
        if ch != "_":
            chars.append(ch)
            continue
        prev = name[i - 1] if i > 0 else ""
        nxt = name[i + 1] if i + 1 < len(name) else ""
        if prev.isdigit() and nxt.isdigit():
            chars.append("_")
        else:
            chars.append(" ")
    return "".join(chars)


def _basename_space_underscore_variants(basename: str) -> List[str]:
    """Variantes de basename por espacio ↔ ``_`` (FacturIA a veces usa uno u otro).

    Ej.: ``PATRICIO_ALEANDRI.pdf`` ↔ ``PATRICIO ALEANDRI.pdf``.
    También ``la_alemana_7_10.pdf`` ↔ ``la alemana 7_10.pdf`` (fecha con ``_``).
    """
    name = str(basename or "")
    if not name:
        return []
    out: List[str] = [name]
    soft = _soft_underscore_to_space(name)
    if soft != name:
        out.append(soft)
    if "_" in name:
        out.append(name.replace("_", " "))
    if " " in name:
        out.append(name.replace(" ", "_"))
    # Desde forma mixta (espacios + fecha ``_``) también la versión todo-``_``.
    if soft != name and " " in soft:
        out.append(soft.replace(" ", "_"))
    seen: set = set()
    deduped: List[str] = []
    for n in out:
        if n and n not in seen:
            seen.add(n)
            deduped.append(n)
    return deduped


def _strip_copy_suffix(stem: str) -> str:
    """``e4fceab4… (1)`` → ``e4fceab4…`` (copias al subir/descargar)."""
    return _COPY_SUFFIX_RE.sub("", str(stem or "")).strip()


def is_viewable_archivo_basename(basename: str) -> bool:
    ext = os.path.splitext(str(basename or ""))[1].lower()
    return ext in _VIEWABLE_EXTS


def _basename_match_key(basename: str) -> str:
    """Clave para igualar basenames ignorando espacios/``_``, `` (N)`` y mayúsculas."""
    name = str(basename or "")
    if not name:
        return ""
    if "." in name:
        stem, ext = name.rsplit(".", 1)
        stem = _strip_copy_suffix(stem)
        return f"{_collapse_space_underscore(stem).casefold()}.{ext.casefold()}"
    return _collapse_space_underscore(_strip_copy_suffix(name)).casefold()


def _collapse_space_underscore(text: str) -> str:
    return "".join(ch for ch in text if ch not in (" ", "_"))


def _collapse_nested_slashes_to_spaced_file(logical_path: str) -> Optional[str]:
    """Última regla específica: ``…/{pn}/Bai/10_10.pdf`` → ``…/{pn}/Bai 10_10.pdf``.

    FacturIA a veces guarda un espacio del nombre como ``/`` (parece subcarpeta).
    Solo aplica si hay **más** de un segmento bajo ``conversion/{cid}/{pn}/``.
    """
    path = str(logical_path or "").strip().lstrip("/")
    if not path or ".." in path.split("/"):
        return None
    parts = path.split("/")
    if len(parts) <= 4:
        return None
    root = parts[0]
    if root not in ("conversion", "conversion-staging"):
        return None
    cid, pn = parts[1], parts[2]
    rest = parts[3:]
    if not cid or not pn or len(rest) < 2:
        return None
    collapsed = " ".join(rest)
    if not collapsed.strip():
        return None
    return f"{root}/{cid}/{pn}/{collapsed}"


def _gcs_dir_prefixes(logical_path: str, *, process_schema: Optional[str] = None) -> List[str]:
    """Prefijos de carpeta (prod/staging) donde listar si el basename exacto falla."""
    path = str(logical_path or "").strip().lstrip("/")
    if not path or ".." in path.split("/") or "/" not in path:
        return []
    dirname = path.rsplit("/", 1)[0]
    staging = is_staging_process_schema(process_schema)
    rest = dirname
    for root in ("conversion-staging/", "conversion/"):
        if rest.startswith(root):
            rest = rest[len(root) :]
            break
    primary_root = "conversion-staging" if staging else "conversion"
    secondary_root = "conversion" if staging else "conversion-staging"
    out: List[str] = []
    for root in (primary_root, secondary_root):
        prefix = f"{root}/{rest}/" if rest else f"{root}/"
        if prefix not in out:
            out.append(prefix)
    return out


def to_gcs_blob_candidates(
    logical_path: str,
    *,
    process_schema: Optional[str] = None,
) -> List[str]:
    """Candidatos de object name en el bucket (staging primero si aplica).

    Además del path exacto, prueba basename con espacio↔underscore (mismatches
    frecuentes entre ``json_data`` y el objeto real en GCS), incluyendo la forma
    mixta que conserva ``_`` entre dígitos (``la alemana 7_10.pdf``).
    """
    path = str(logical_path or "").strip().lstrip("/")
    if not path or ".." in path.split("/"):
        return []

    staging = is_staging_process_schema(process_schema)
    rest = path
    for root in ("conversion-staging/", "conversion/"):
        if rest.startswith(root):
            rest = rest[len(root) :]
            break

    primary_root = "conversion-staging" if staging else "conversion"
    secondary_root = "conversion" if staging else "conversion-staging"

    # Prefijos a probar (prod/staging) + path crudo si aporta algo distinto.
    prefix_bases = [f"{primary_root}/{rest}", f"{secondary_root}/{rest}"]
    if path not in prefix_bases:
        prefix_bases.append(path)

    # Expandir cada base con variantes del basename (espacio ↔ _).
    candidates: List[str] = []
    for base in prefix_bases:
        if "/" in base:
            dirname, basename = base.rsplit("/", 1)
            for bn in _basename_space_underscore_variants(basename):
                candidates.append(f"{dirname}/{bn}")
        else:
            candidates.extend(_basename_space_underscore_variants(base))

    seen: set = set()
    out: List[str] = []
    for c in candidates:
        if c and c not in seen:
            seen.add(c)
            out.append(c)
    return out


def build_facturia_file_url(
    *,
    path: str,
    process_id: Optional[Any] = None,
    process_number: Optional[Any] = None,
    company_id: Optional[Any] = None,
    comprobante_idx: int = 0,
    process_schema: Optional[str] = None,
) -> Optional[str]:
    """Arma la URL HTTP de FacturIA desde FACTURIA_FILE_URL_TEMPLATE. None si no hay template."""
    template = resolve_file_url_template()
    if not template:
        return None
    base = resolve_facturia_base_url(process_schema)
    path_clean = str(path or "").lstrip("/")
    path_encoded = quote(path_clean, safe="/")
    return template.format(
        base=base.rstrip("/"),
        path=path_clean,
        path_encoded=path_encoded,
        process_id="" if process_id is None else str(process_id),
        process_number="" if process_number is None else str(process_number),
        company_id="" if company_id is None else str(company_id),
        comprobante_idx=str(int(comprobante_idx)),
    )


def guess_content_type(path: str) -> str:
    ctype, _ = mimetypes.guess_type(path)
    if ctype:
        return ctype
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return "application/pdf"
    if ext in (".jpg", ".jpeg", ".jfif"):
        return "image/jpeg"
    if ext == ".png":
        return "image/png"
    if ext == ".webp":
        return "image/webp"
    if ext == ".gif":
        return "image/gif"
    if ext == ".bmp":
        return "image/bmp"
    return "application/octet-stream"


def sniff_content_type(data: bytes) -> Optional[str]:
    """Detecta PDF/imagen por magic bytes (GCS a veces manda octet-stream)."""
    if not data:
        return None
    head = data[:16]
    if head.startswith(b"%PDF"):
        return "application/pdf"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"GIF87a") or head.startswith(b"GIF89a"):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if head.startswith(b"BM"):
        return "image/bmp"
    return None


def resolve_media_content_type(data: bytes, path_or_name: str, blob_ctype: Optional[str] = None) -> str:
    """Prioriza magic bytes, luego Content-Type del blob, luego extensión."""
    sniffed = sniff_content_type(data)
    if sniffed:
        return sniffed
    raw = str(blob_ctype or "").split(";")[0].strip().lower()
    if raw and raw not in ("application/octet-stream", "binary/octet-stream"):
        return raw
    return guess_content_type(path_or_name)


def _gcs_client():
    """Cliente GCS vía ADC (Cloud Run compute SA / gcloud auth).

    No usa ``GOOGLE_SERVICE_ACCOUNT_JSON`` (esa SA es del padrón Sheets y suele
    no tener acceso al bucket ``facturias-sudata``).
    """
    from google.cloud import storage

    return storage.Client()


def _iter_prefix_basenames(
    client: Any,
    bucket_name: str,
    logical_path: str,
    *,
    process_schema: Optional[str] = None,
    tried: Optional[set] = None,
) -> List[Tuple[str, str]]:
    """Lista ``(blob_name, basename)`` directos en las carpetas prod/staging del proceso."""
    path = str(logical_path or "").strip().lstrip("/")
    if not path or "/" not in path:
        return []
    tried = tried or set()
    out: List[Tuple[str, str]] = []
    seen: set = set()
    for prefix in _gcs_dir_prefixes(path, process_schema=process_schema):
        try:
            for blob in client.list_blobs(bucket_name, prefix=prefix, delimiter="/"):
                name = getattr(blob, "name", "") or ""
                if not name or name in tried or name.endswith("/") or name in seen:
                    continue
                rest = name[len(prefix) :] if name.startswith(prefix) else ""
                if not rest or "/" in rest:
                    continue
                seen.add(name)
                out.append((name, rest))
        except Exception as e:
            logger.warning(
                "GCS list failed gs://%s/%s: %s", bucket_name, prefix, e
            )
            continue
    return out


def _find_blob_by_prefix_listing(
    client: Any,
    bucket_name: str,
    logical_path: str,
    *,
    process_schema: Optional[str] = None,
    tried: Optional[set] = None,
) -> Optional[str]:
    """Si el basename exacto falla, lista la carpeta y matchea ignorando espacio/``_``/`` (N)``/case."""
    path = str(logical_path or "").strip().lstrip("/")
    if not path or "/" not in path:
        return None
    target_key = _basename_match_key(path.rsplit("/", 1)[-1])
    if not target_key:
        return None
    for name, rest in _iter_prefix_basenames(
        client,
        bucket_name,
        logical_path,
        process_schema=process_schema,
        tried=tried,
    ):
        if _basename_match_key(rest) == target_key:
            return name
    return None


def _find_viewable_blob_by_prefix_listing(
    client: Any,
    bucket_name: str,
    logical_path: str,
    *,
    process_schema: Optional[str] = None,
    tried: Optional[set] = None,
) -> Optional[str]:
    """Fallback UI: PDF/foto en la carpeta del proceso (ARCA csv o UUID sin `` (1)``)."""
    path = str(logical_path or "").strip().lstrip("/")
    if not path or "/" not in path:
        return None
    target_base = path.rsplit("/", 1)[-1]
    target_key = _basename_match_key(target_base)
    target_stem_key = target_key.rsplit(".", 1)[0] if target_key else ""
    media: List[Tuple[str, str]] = []
    for name, rest in _iter_prefix_basenames(
        client,
        bucket_name,
        logical_path,
        process_schema=process_schema,
        tried=tried,
    ):
        if is_viewable_archivo_basename(rest):
            media.append((name, rest))
    if not media:
        return None
    # 1) Misma clave (uuid.pdf ↔ uuid (1).pdf) — regresión user1 269.
    for name, rest in media:
        if target_key and _basename_match_key(rest) == target_key:
            return name
    # 2) Mismo stem ignorando extensión (csv ARCA ↔ pdf) — regresión user1 262.
    if target_stem_key:
        for name, rest in media:
            if _basename_match_key(rest).rsplit(".", 1)[0] == target_stem_key:
                return name
    # 3) Un solo media en la carpeta → ese.
    if len(media) == 1:
        return media[0][0]
    # 4) Si el path lógico era imagen, preferir imagen; si no, PDF.
    target_ext = os.path.splitext(target_base)[1].lower()
    if target_ext in _IMAGE_EXTS:
        imgs = [
            m
            for m in media
            if os.path.splitext(m[1])[1].lower() in _IMAGE_EXTS
        ]
        pool = imgs or media
    else:
        pdfs = [m for m in media if m[1].lower().endswith(".pdf")]
        pool = pdfs or media
    pool.sort(key=lambda m: m[1].casefold())
    return pool[0][0]


def fetch_archivo_bytes_from_gcs(
    logical_path: str,
    *,
    process_schema: Optional[str] = None,
    bucket_name: Optional[str] = None,
) -> Tuple[bytes, str, str]:
    """
    Descarga el archivo desde GCS.

    Returns (content_bytes, content_type, blob_name).
    Raises FileNotFoundError si no existe; RuntimeError en otros fallos.

    Flujo estable: exists+download por candidato → listado carpeta (basename /
    `` (N)``) → colapso slash→espacio bajo el proceso (``Bai/10_10`` →
    ``Bai 10_10``) → cualquier PDF/foto. Sin kwargs raros de timeout en el
    cliente GCS (colgaban Cloud Run).
    """
    bucket_name = (bucket_name or resolve_gcs_bucket()).strip()
    candidates = to_gcs_blob_candidates(logical_path, process_schema=process_schema)
    if not candidates:
        raise FileNotFoundError("Ruta de archivo inválida.")

    try:
        client = _gcs_client()
        bucket = client.bucket(bucket_name)
    except Exception as e:
        raise RuntimeError(f"No se pudo conectar a GCS ({bucket_name}): {e}") from e

    last_err: Optional[BaseException] = None
    tried: set = set()
    logical_base = str(logical_path or "").rsplit("/", 1)[-1]
    want_viewable = is_viewable_archivo_basename(logical_base)

    def _try_download(blob_name: str) -> Optional[Tuple[bytes, str, str]]:
        nonlocal last_err
        tried.add(blob_name)
        if not is_viewable_archivo_basename(blob_name):
            return None
        try:
            blob = bucket.blob(blob_name)
            if not blob.exists():
                return None
            data = blob.download_as_bytes()
            ctype = resolve_media_content_type(data, blob_name, blob.content_type)
            return data, ctype, blob_name
        except FileNotFoundError:
            return None
        except Exception as e:
            last_err = e
            logger.warning("GCS read failed gs://%s/%s: %s", bucket_name, blob_name, e)
            return None

    for blob_name in candidates:
        hit = _try_download(blob_name)
        if hit is not None:
            return hit

    # Fallback: listar la carpeta del proceso y matchear basename normalizado
    # (CT 121: ``la_alemana_7_10.pdf`` ↔ ``la alemana 7_10.pdf``;
    #  user1 269: ``uuid.pdf`` ↔ ``uuid (1).pdf``).
    listed = _find_blob_by_prefix_listing(
        client,
        bucket_name,
        logical_path,
        process_schema=process_schema,
        tried=tried,
    )
    if listed:
        hit = _try_download(listed)
        if hit is not None:
            return hit

    # Última regla específica: slash→espacio bajo conversion/{cid}/{pn}/
    # (user1 262: ``Bai/10_10.pdf`` en json → ``Bai 10_10.pdf`` en GCS).
    collapsed = _collapse_nested_slashes_to_spaced_file(logical_path)
    if collapsed:
        for blob_name in to_gcs_blob_candidates(
            collapsed, process_schema=process_schema
        ):
            if blob_name in tried:
                continue
            hit = _try_download(blob_name)
            if hit is not None:
                logger.info(
                    "archivo GCS slash→espacio logical=%s blob=%s",
                    logical_path,
                    blob_name,
                )
                return hit

    # Último recurso: cualquier PDF/foto en la carpeta (ARCA csv sin imagen
    # dedicada, o carpeta con un solo escaneo).
    viewable = _find_viewable_blob_by_prefix_listing(
        client,
        bucket_name,
        logical_path,
        process_schema=process_schema,
        tried=tried,
    )
    if viewable:
        hit = _try_download(viewable)
        if hit is not None:
            logger.info(
                "archivo GCS viewable-fallback logical=%s blob=%s",
                logical_path,
                viewable,
            )
            return hit

    if last_err is not None:
        raise RuntimeError(f"Error leyendo archivo en almacenamiento: {last_err}") from last_err
    hint = "" if want_viewable else " (FacturIA apuntó a un CSV/dato, no a PDF/foto)"
    raise FileNotFoundError(f"{_MISSING_ARCHIVO_MSG}{hint}")



def attach_facturia_archivo(
    rows: List[Dict[str, Any]],
    process_number: str,
    empresa: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Inyecta ``__fac_archivo`` en la 1ª fila de cada comprobante desde json_data."""
    if not rows:
        return rows

    from facturia_matching.persistence.back_check import get_process

    process_row = get_process(process_number, empresa=empresa)
    if not process_row or not process_row.get("json_data"):
        return rows

    paths = archivo_paths_by_comprobante(
        process_row["json_data"],
        company_id=process_row.get("company_id"),
        process_number=process_row.get("process_number") or process_number,
    )
    if not paths:
        return rows

    seen: set = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        idx = row.get("__comprobante_idx", 0)
        try:
            idx_i = int(idx)
        except (TypeError, ValueError):
            idx_i = 0
        if idx_i in seen:
            continue
        seen.add(idx_i)
        if str(row.get("__fac_archivo") or "").strip():
            continue
        path = paths.get(idx_i)
        if path:
            row["__fac_archivo"] = path
    return rows
