"""Service account and HTTP for Google Sheets and Drive.

Auth, URL parsing, and the raw API calls. Workbook edits live in
``drive_xlsx``; tab listing and row writes live in ``google_sheets``.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import quote

import urllib.error
import urllib.request

from facturia_matching.infra.cache import registered_cache
from facturia_matching.infra.config import GOOGLE_SERVICE_ACCOUNT_JSON

# Read + write (append to Gastos). Sheet must be shared Editor for writes;
# Viewer is enough for read-only tenants.
# Note: ``spreadsheets`` alone (or + ``drive.readonly``) can still 403 on
# values.append for SAs; a Drive write scope is required in practice.
_SCOPES = (
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
)

_EDIT_ID_RE = re.compile(r"/spreadsheets/d/([a-zA-Z0-9-_]+)")
_GID_RE = re.compile(r"[?&#]gid=(\d+)")


def service_account_configured() -> bool:
    raw = (GOOGLE_SERVICE_ACCOUNT_JSON or "").strip()
    return bool(raw)


def extract_spreadsheet_id(url_or_id: str) -> Optional[str]:
    """Extract spreadsheet id from edit URL or return bare id. Ignores /d/e/ publish ids."""
    s = (url_or_id or "").strip()
    if not s:
        return None
    if s.startswith("http") and "/d/e/" in s:
        return None
    m = _EDIT_ID_RE.search(s)
    if m:
        sid = m.group(1)
        if sid == "e":
            return None
        return sid
    if re.fullmatch(r"[a-zA-Z0-9-_]{20,}", s) and not s.startswith("2PACX"):
        return s
    return None


def extract_gid(url: str) -> Optional[str]:
    m = _GID_RE.search(url or "")
    return m.group(1) if m else None


def friendly_sheet_access_error(
    exc: BaseException,
    spreadsheet_id: str = "",
    *,
    for_write: bool = False,
) -> str:
    """User-facing message when private Sheet fetch/write fails (share / not found / etc.)."""
    msg = str(exc)
    email = service_account_email() or "la service account de FacturIA"
    sid_bit = f" (id={spreadsheet_id})" if spreadsheet_id else ""
    low = msg.lower()
    if "403" in msg or "permission" in low or "forbidden" in low or "access" in low and "denied" in low:
        if for_write:
            return (
                f"El archivo no está compartido como Editor a {email}. "
                f"En Drive → Compartir, agregá ese mail con permiso de Editor "
                f"(hace falta para Enviar al Sheet).{sid_bit}"
            )
        return (
            f"El Sheet existe pero no está compartido como Lector a {email}. "
            f"En Google Sheets → Compartir, agregá ese mail.{sid_bit}"
        )
    if "404" in msg or "not found" in low:
        return f"No se encontró el Sheet{sid_bit}. Revisá el link / spreadsheet id."
    if "401" in msg or "unauthorized" in low:
        return (
            f"La service account no pudo autenticarse. "
            f"Revisá GOOGLE_SERVICE_ACCOUNT_JSON en el server.{sid_bit}"
        )
    if "office file" in low or "must not be an office" in low or "excel en drive" in low:
        if for_write:
            return (
                f"No se pudo escribir en el Excel de Drive{sid_bit}. "
                f"Tiene que estar compartido como Editor a {email}."
            )
        return (
            f"El archivo es un Excel en Drive, no una Hoja de cálculo de Google{sid_bit}. "
            f"Tiene que estar compartido como Lector a {email}; "
            f"la lectura usa la Drive API y toma cada pestaña del .xlsx."
        )
    if "429" in msg or "too many requests" in low or ("rate" in low and "limit" in low):
        action = "escrituras" if for_write else "lecturas"
        return (
            f"Google limitó las {action} del Sheet (HTTP 429). "
            f"Esperá ~1 minuto y reintentá; si hay padrón en caché se reutiliza.{sid_bit}"
        )
    verb = "escribir en" if for_write else "leer"
    return f"No se pudo {verb} el Sheet{sid_bit}: {msg}"


def _load_sa_info() -> Dict[str, Any]:
    raw = (GOOGLE_SERVICE_ACCOUNT_JSON or "").strip()
    if not raw:
        raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON no configurado")
    if raw.startswith("{"):
        return json.loads(raw)
    path = Path(raw).expanduser()
    if not path.is_file():
        raise RuntimeError(f"GOOGLE_SERVICE_ACCOUNT_JSON path no existe: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _credentials():
    from google.oauth2 import service_account
    from google.auth.transport.requests import Request

    info = _load_sa_info()
    creds = service_account.Credentials.from_service_account_info(info, scopes=_SCOPES)
    creds.refresh(Request())
    return creds


registered_cache("excel.google_credentials")(_credentials.cache_clear)


def service_account_email() -> Optional[str]:
    if not service_account_configured():
        return None
    try:
        return str(_load_sa_info().get("client_email") or "") or None
    except Exception:
        return None


def _bearer_token() -> str:
    creds = _credentials()
    if not creds.valid:
        from google.auth.transport.requests import Request

        creds.refresh(Request())
    if not creds.token:
        raise RuntimeError("No se pudo obtener token de service account")
    return str(creds.token)


def _sheets_api_request(
    path: str,
    *,
    method: str = "GET",
    body: Optional[Dict[str, Any]] = None,
    timeout: int = 30,
) -> Dict[str, Any]:
    """Authenticated request against Sheets API v4. ``path`` starts after /v4/."""
    token = _bearer_token()
    url = f"https://sheets.googleapis.com/v4/{path.lstrip('/')}"
    data = None
    headers = {
        "Authorization": f"Bearer {token}",
        "User-Agent": "FacturIA/1.0",
    }
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"Sheets API HTTP {e.code}: {err_body}") from e


def _sheets_api_get(path: str, timeout: int = 30) -> Dict[str, Any]:
    """Authenticated GET against Sheets API v4. ``path`` starts after /v4/."""
    return _sheets_api_request(path, method="GET", timeout=timeout)


def _authorized_get(url: str, timeout: int = 30) -> bytes:
    token = _bearer_token()
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "User-Agent": "FacturIA/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"Drive API HTTP {e.code}: {err_body}") from e


def _drive_file_meta(file_id: str, timeout: int = 30) -> Dict[str, Any]:
    fid = quote((file_id or "").strip(), safe="")
    raw = _authorized_get(
        "https://www.googleapis.com/drive/v3/files/"
        f"{fid}?fields=id,name,mimeType&supportsAllDrives=true",
        timeout=timeout,
    )
    return json.loads(raw.decode("utf-8")) if raw.strip() else {}


def _drive_download_bytes(file_id: str, timeout: int = 30) -> bytes:
    fid = quote((file_id or "").strip(), safe="")
    return _authorized_get(
        "https://www.googleapis.com/drive/v3/files/"
        f"{fid}?alt=media&supportsAllDrives=true",
        timeout=timeout,
    )


def _drive_upload_media(
    file_id: str,
    data: bytes,
    mime: str,
    timeout: int = 60,
) -> Dict[str, Any]:
    """Replace the bytes of a Drive file. Same id, name and sharing."""
    fid = quote((file_id or "").strip(), safe="")
    if not fid:
        raise ValueError("file_id vacío")
    if not data:
        raise ValueError("xlsx vacío")
    url = (
        "https://www.googleapis.com/upload/drive/v3/files/"
        f"{fid}?uploadType=media&supportsAllDrives=true"
    )
    token = _bearer_token()
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": mime
            or "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "User-Agent": "FacturIA/1.0",
        },
        method="PATCH",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return json.loads(raw.decode("utf-8")) if raw.strip() else {}
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"Drive API HTTP {e.code}: {err_body}") from e


def _a1_sheet_range(sheet_title: str, cell_range: str = "1:1") -> str:
    """Build A1 range with quoted sheet title when needed."""
    title = sheet_title or ""
    if re.search(r"[^\w.]", title) or not title:
        safe = title.replace("'", "''")
        return f"'{safe}'!{cell_range}"
    return f"{title}!{cell_range}"


def _col_letter(n: int) -> str:
    """1-based column index → A, B, …, Z, AA, …"""
    if n < 1:
        raise ValueError("column index must be >= 1")
    letters = []
    while n:
        n, rem = divmod(n - 1, 26)
        letters.append(chr(65 + rem))
    return "".join(reversed(letters))
