"""Google Sheet tabs: list, read, and append rows.

Auth and HTTP live in ``sheet_client``. A ``.xlsx`` on Drive (same id, no
conversion) is read and written by ``drive_xlsx``.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import urllib.error
import urllib.request

from facturia_matching.padron.excel.drive_xlsx import (
    _list_office_sheets,
    _office_bytes_cache,  # noqa: F401 (re-export)
    _office_first_row,
    _office_sheet_csv,
    _office_write_rows,
    _should_read_as_office,
    _spreadsheet_kind,
    clear_spreadsheet_kind_cache,  # noqa: F401 (re-export)
)
from facturia_matching.padron.excel.header_row import SCAN_ROWS, headers_from_rows
from facturia_matching.padron.excel.sheet_client import (
    _a1_sheet_range,
    _bearer_token,
    _col_letter,
    _sheets_api_get,
    _sheets_api_request,
    extract_gid,
    extract_spreadsheet_id,
    friendly_sheet_access_error,  # noqa: F401 (re-export)
    service_account_configured,
    service_account_email,  # noqa: F401 (re-export)
)

logger = logging.getLogger(__name__)

# Backoff on export 429 (docs.google.com rate limit is aggressive).
_EXPORT_RETRY_DELAYS_SEC = (0.8, 2.0, 4.0)


def fetch_spreadsheet_csv_text(
    spreadsheet_id: str,
    gid: Optional[str] = None,
    timeout: int = 30,
) -> str:
    """Export spreadsheet (or tab) as CSV using service-account Bearer token.

    Retries on HTTP 429 with short backoff (export endpoint is rate-limited).
    """
    sid = (spreadsheet_id or "").strip()
    if not sid:
        raise ValueError("spreadsheet_id vacío")
    if _spreadsheet_kind.get(sid) == "xlsx":
        return _office_sheet_csv(sid, gid, timeout=timeout)
    url = f"https://docs.google.com/spreadsheets/d/{sid}/export?format=csv"
    if gid:
        url += f"&gid={gid}"

    attempts = (0.0,) + _EXPORT_RETRY_DELAYS_SEC
    last_err: Optional[BaseException] = None
    for attempt, delay in enumerate(attempts):
        if delay:
            time.sleep(delay)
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
                return resp.read().decode("utf-8-sig")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")[:300]
            last_err = RuntimeError(
                f"Google Sheets export HTTP {e.code} para {sid}: {body}"
            )
            if e.code == 429 and attempt < len(attempts) - 1:
                logger.warning(
                    "Sheets export 429 sid=%s gid=%s attempt=%s; retry in %.1fs",
                    sid,
                    gid or "",
                    attempt + 1,
                    attempts[attempt + 1],
                )
                continue
            if _should_read_as_office(last_err, sid, timeout=timeout):
                logger.info("Sheets export rechazó Office file sid=%s; leyendo xlsx vía Drive", sid)
                return _office_sheet_csv(sid, gid, timeout=timeout)
            raise last_err from e
    assert last_err is not None
    raise last_err


def list_spreadsheet_sheets(
    spreadsheet_id: str,
    timeout: int = 30,
) -> Dict[str, Any]:
    """List tabs of a spreadsheet shared with the service account.

    Returns ``{spreadsheet_id, title, sheets: [{title, sheet_id, gid, index}]}``.
    ``sheet_id`` / ``gid`` are the same Google tab id (string gid for URLs).
    """
    sid = (spreadsheet_id or "").strip()
    if not sid:
        raise ValueError("spreadsheet_id vacío")
    if not service_account_configured():
        raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON no configurado")
    if _spreadsheet_kind.get(sid) == "xlsx":
        return _list_office_sheets(sid, timeout=timeout)

    try:
        data = _sheets_api_get(
            f"spreadsheets/{sid}?fields=properties.title,sheets.properties(sheetId,title,index)",
            timeout=timeout,
        )
    except RuntimeError as e:
        if _should_read_as_office(e, sid, timeout=timeout):
            logger.info("Sheets API rechazó Office file sid=%s; listando pestañas del xlsx", sid)
            return _list_office_sheets(sid, timeout=timeout)
        raise
    _spreadsheet_kind[sid] = "google"
    sheets_out: List[Dict[str, Any]] = []
    for sh in data.get("sheets") or []:
        props = sh.get("properties") or {}
        sheet_id = props.get("sheetId")
        if sheet_id is None:
            continue
        sheets_out.append(
            {
                "title": str(props.get("title") or ""),
                "sheet_id": int(sheet_id),
                "gid": str(sheet_id),
                "index": int(props.get("index") or 0),
            }
        )
    sheets_out.sort(key=lambda s: s["index"])
    return {
        "spreadsheet_id": sid,
        "title": str((data.get("properties") or {}).get("title") or ""),
        "source": "google",
        "sheets": sheets_out,
    }


def _resolve_sheet_tab(
    spreadsheet_id: str,
    *,
    sheet_title: Optional[str] = None,
    sheet_gid: Optional[str] = None,
    timeout: int = 30,
) -> Tuple[str, str]:
    """Return ``(title, gid)`` for a tab; defaults to first sheet."""
    sid = (spreadsheet_id or "").strip()
    title = (sheet_title or "").strip()
    gid = (sheet_gid or "").strip() or None

    if not title:
        meta = list_spreadsheet_sheets(sid, timeout=timeout)
        sheets = meta["sheets"]
        if not sheets:
            raise ValueError("El spreadsheet no tiene hojas")
        if gid:
            match = next((s for s in sheets if s["gid"] == gid), None)
            if not match:
                raise ValueError(f"No hay hoja con gid={gid}")
            return match["title"], match["gid"]
        first = sheets[0]
        return first["title"], first["gid"]

    if gid:
        return title, gid

    try:
        meta = list_spreadsheet_sheets(sid, timeout=timeout)
        match = next((s for s in meta["sheets"] if s["title"] == title), None)
        if match:
            return title, match["gid"]
    except Exception:
        pass
    return title, ""


def fetch_first_row(
    spreadsheet_id: str,
    *,
    sheet_title: Optional[str] = None,
    sheet_gid: Optional[str] = None,
    skip_empty: bool = True,
    timeout: int = 30,
) -> Dict[str, Any]:
    """Return header labels for a tab (by title or gid).

    Reads the first ``SCAN_ROWS`` rows and picks the header row. Row 1 wins
    when it already looks like headers. ``header_row`` is 1-based.
    Resolves ``sheet_gid`` → title via ``list_spreadsheet_sheets`` when needed.
    """
    sid = (spreadsheet_id or "").strip()
    if not sid:
        raise ValueError("spreadsheet_id vacío")
    if not service_account_configured():
        raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON no configurado")

    title, resolved_gid = _resolve_sheet_tab(
        sid, sheet_title=sheet_title, sheet_gid=sheet_gid, timeout=timeout
    )
    if _spreadsheet_kind.get(sid) == "xlsx":
        return _office_first_row(
            sid,
            sheet_title=title,
            sheet_gid=resolved_gid,
            skip_empty=skip_empty,
            timeout=timeout,
        )

    a1 = _a1_sheet_range(title, f"1:{SCAN_ROWS}")
    path = f"spreadsheets/{sid}/values/{quote(a1, safe='')}?majorDimension=ROWS"
    try:
        data = _sheets_api_get(path, timeout=timeout)
    except RuntimeError as e:
        if _should_read_as_office(e, sid, timeout=timeout):
            return _office_first_row(
                sid,
                sheet_title=title,
                sheet_gid=resolved_gid,
                skip_empty=skip_empty,
                timeout=timeout,
            )
        raise
    rows = data.get("values") or []
    picked = headers_from_rows(rows, skip_empty=skip_empty, scan=SCAN_ROWS)

    return {
        "spreadsheet_id": sid,
        "sheet_title": title,
        "sheet_gid": resolved_gid or "",
        "values": picked["values"],
        "count": picked["count"],
        "header_row": picked["header_row"],
        "source": "google",
    }


# Back-compat alias (endpoint used to return column A; now first row).
fetch_first_column = fetch_first_row


def normalize_gastos_rows(
    rows: List[Any],
    *,
    n_cols: int = 12,
) -> List[List[str]]:
    """Pad/trim each row to ``n_cols`` string cells; drop fully empty rows."""
    out: List[List[str]] = []
    for raw in rows or []:
        if not isinstance(raw, (list, tuple)):
            continue
        cells = [str(c if c is not None else "").strip() for c in raw]
        if len(cells) < n_cols:
            cells.extend([""] * (n_cols - len(cells)))
        else:
            cells = cells[:n_cols]
        if not any(cells):
            continue
        out.append(cells)
    return out


def _gastos_next_row_info(
    raw_rows: List[List[str]],
    *,
    n_cols: int = 12,
    max_empty_streak: int = 25,
) -> Dict[str, Any]:
    """Core of the next-row logic (single source of truth for append and next-row).

    Returns ``header_row`` (1-based or None), ``reference_cols`` (name →
    0-based index for Proveedor/Concepto; empty when the header is not detected),
    ``last_data_row`` (1-based; equals the header row, or 1, when there is no
    data) and ``next_row`` (1-based).

    When the header is detected, a row counts as data only if its Proveedor or
    Concepto cell is non-empty (columns found by ``detect_gastos_header``, which
    may sit beyond ``n_cols``). This ignores prefilled/default columns such as
    «Estado de Deuda» = «Debe» filled down far below the real data. If the
    header is not detected, falls back to «any cell in the first ``n_cols``».
    """
    from facturia_matching.padron.excel.gastos_history import detect_gastos_header

    rows = raw_rows or []
    detected = detect_gastos_header(rows)
    start = 0
    ref_cols: List[int] = []
    cols_map: Dict[str, int] = {}
    if detected:
        start = int(detected[0])
        cols_map = detected[1] or {}
        ref_cols = [
            int(cols_map[k]) for k in ("proveedor", "concepto") if k in cols_map
        ]
    last = start
    empty = 0
    for i in range(start + 1, len(rows)):
        row = rows[i] or []
        if ref_cols:
            is_data = any(
                j < len(row) and str(row[j] or "").strip() for j in ref_cols
            )
        else:
            is_data = any(str(c or "").strip() for c in row[:n_cols])
        if is_data:
            last = i
            empty = 0
        else:
            empty += 1
            if empty >= max_empty_streak:
                break
    # 0-based ``last`` → 1-based
    return {
        "header_row": (start + 1) if detected else None,
        "reference_cols": {
            k: int(cols_map[k]) for k in ("proveedor", "concepto") if k in cols_map
        }
        if detected
        else {},
        "last_data_row": last + 1,
        "next_row": last + 2,
    }


def find_next_gastos_row_1based(
    raw_rows: List[List[str]],
    *,
    n_cols: int = 12,
    max_empty_streak: int = 25,
) -> int:
    """1-based sheet row for the next write, right under the contiguous Gastos block.

    Finds the Gastos header, walks down until a long empty streak (stray cells
    far below the table are ignored), and returns ``last_data + 1``.
    See ``_gastos_next_row_info`` for how a row counts as data.
    """
    return int(
        _gastos_next_row_info(
            raw_rows, n_cols=n_cols, max_empty_streak=max_empty_streak
        )["next_row"]
    )


def compute_gastos_next_row(
    spreadsheet_id: str,
    *,
    sheet_gid: Optional[str] = None,
    sheet_title: Optional[str] = None,
    n_cols: int = 12,
    timeout: int = 30,
) -> Dict[str, Any]:
    """READ-ONLY: resolve the tab, fetch fresh rows and compute the next row.

    Shared by ``append_gastos_rows`` (which then writes at ``next_row``) and the
    ``/sheets/next-row`` endpoint, so both always agree. Never writes.
    """
    title, gid = _resolve_sheet_tab(
        spreadsheet_id,
        sheet_title=sheet_title,
        sheet_gid=sheet_gid,
        timeout=timeout,
    )
    from facturia_matching.padron.excel.sheet_loader import fetch_sheet_raw_rows

    raw = fetch_sheet_raw_rows(
        spreadsheet_id=spreadsheet_id,
        gid=gid or None,
        force=True,
        timeout=timeout,
    )
    info = _gastos_next_row_info(raw, n_cols=n_cols)
    return {
        "sheet_title": title,
        "sheet_gid": gid,
        "n_cols": n_cols,
        "source": "xlsx" if _spreadsheet_kind.get(spreadsheet_id) == "xlsx" else "google",
        **info,
    }


def update_rows(
    spreadsheet_id: str,
    sheet_title: str,
    start_row_1based: int,
    rows: List[List[str]],
    *,
    timeout: int = 30,
) -> Dict[str, Any]:
    """Write rows starting at ``start_row_1based``.

    A native Google Sheet uses ``values.update``. A Drive ``.xlsx`` is edited
    on that tab and uploaded back to the same file.
    """
    sid = (spreadsheet_id or "").strip()
    title = (sheet_title or "").strip()
    if not sid:
        raise ValueError("spreadsheet_id vacío")
    if not title:
        raise ValueError("sheet_title vacío")
    if start_row_1based < 1:
        raise ValueError("start_row_1based inválido")
    if not service_account_configured():
        raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON no configurado")
    if not rows:
        raise ValueError("rows vacío")
    if _spreadsheet_kind.get(sid) == "xlsx":
        return _office_write_rows(
            sid,
            title,
            rows,
            start_row_1based=start_row_1based,
            timeout=timeout,
        )

    n_cols = max(len(r) for r in rows)
    end_col = _col_letter(n_cols)
    end_row = start_row_1based + len(rows) - 1
    a1 = _a1_sheet_range(title, f"A{start_row_1based}:{end_col}{end_row}")
    path = (
        f"spreadsheets/{sid}/values/{quote(a1, safe='')}"
        f"?valueInputOption=USER_ENTERED"
    )
    try:
        data = _sheets_api_request(
            path,
            method="PUT",
            body={"values": rows, "majorDimension": "ROWS", "range": a1},
            timeout=timeout,
        )
    except RuntimeError as e:
        if _should_read_as_office(e, sid, timeout=timeout):
            return _office_write_rows(
                sid,
                title,
                rows,
                start_row_1based=start_row_1based,
                timeout=timeout,
            )
        raise
    updated_range = str(data.get("updatedRange") or a1)
    updated_rows = data.get("updatedRows")
    appended = int(updated_rows) if updated_rows is not None else len(rows)
    return {
        "spreadsheet_id": sid,
        "sheet_title": title,
        "appended": appended,
        "updated_range": updated_range,
        "start_row": start_row_1based,
        "raw": data,
    }


def append_rows(
    spreadsheet_id: str,
    sheet_title: str,
    rows: List[List[str]],
    *,
    timeout: int = 30,
) -> Dict[str, Any]:
    """Append value rows to a tab via Sheets ``values.append`` (USER_ENTERED).

    Prefer ``append_gastos_rows`` for Gastos (writes under the real table).
    A Drive ``.xlsx`` is updated in place (same file id) under the last used row.
    Requires the file shared as **Editor** to the service account.
    """
    sid = (spreadsheet_id or "").strip()
    title = (sheet_title or "").strip()
    if not sid:
        raise ValueError("spreadsheet_id vacío")
    if not title:
        raise ValueError("sheet_title vacío")
    if not service_account_configured():
        raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON no configurado")
    if not rows:
        raise ValueError("rows vacío")
    if _spreadsheet_kind.get(sid) == "xlsx":
        return _office_write_rows(sid, title, rows, timeout=timeout)

    n_cols = max(len(r) for r in rows)
    end_col = _col_letter(n_cols)
    a1 = _a1_sheet_range(title, f"A:{end_col}")
    path = (
        f"spreadsheets/{sid}/values/{quote(a1, safe='')}:append"
        f"?valueInputOption=USER_ENTERED&insertDataOption=INSERT_ROWS"
    )
    try:
        data = _sheets_api_request(
            path,
            method="POST",
            body={"values": rows, "majorDimension": "ROWS"},
            timeout=timeout,
        )
    except RuntimeError as e:
        if _should_read_as_office(e, sid, timeout=timeout):
            return _office_write_rows(sid, title, rows, timeout=timeout)
        raise
    updates = data.get("updates") or {}
    updated_range = str(updates.get("updatedRange") or data.get("tableRange") or "")
    updated_rows = updates.get("updatedRows")
    appended = int(updated_rows) if updated_rows is not None else len(rows)
    return {
        "spreadsheet_id": sid,
        "sheet_title": title,
        "appended": appended,
        "updated_range": updated_range,
        "raw": data,
    }


def append_gastos_rows(
    spreadsheet_id: str,
    rows: List[List[str]],
    *,
    sheet_gid: Optional[str] = None,
    sheet_title: Optional[str] = None,
    n_cols: int = 12,
    timeout: int = 30,
) -> Dict[str, Any]:
    """Normalize Pepe Gastos rows and write them right under the last data row.

    Locates the contiguous table after the Gastos header (ignores stray cells
    far below) and writes starting at the next empty line. A Drive ``.xlsx``
    is updated in that same file.
    """
    normalized = normalize_gastos_rows(rows, n_cols=n_cols)
    if not normalized:
        raise ValueError("No hay filas con datos para enviar")
    nxt = compute_gastos_next_row(
        spreadsheet_id,
        sheet_gid=sheet_gid,
        sheet_title=sheet_title,
        n_cols=n_cols,
        timeout=timeout,
    )
    return update_rows(
        spreadsheet_id,
        nxt["sheet_title"],
        int(nxt["next_row"]),
        normalized,
        timeout=timeout,
    )


def resolve_sheet_source(cfg: Dict[str, Any]) -> Tuple[str, Optional[str], Optional[str]]:
    """Return (mode, spreadsheet_id|url, gid).

    mode: 'private' | 'public' | ''
    """
    sid = (cfg.get("spreadsheet_id") or "").strip()
    gid = (cfg.get("sheet_gid") or "").strip() or None
    url = (cfg.get("sheet_url") or "").strip()
    if not sid and url:
        sid = extract_spreadsheet_id(url) or ""
        if not gid:
            gid = extract_gid(url)
    if sid and service_account_configured():
        return "private", sid, gid
    if url:
        return "public", url, gid
    if sid:
        return "private_unconfigured", sid, gid
    return "", None, None
