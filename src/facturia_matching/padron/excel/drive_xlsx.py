"""Read and write a .xlsx that sits on Drive (not a native Google Sheet).

Sheets API answers 400 on an Office file. This module downloads the book,
reads or edits one tab, and on write uploads the same file back.
"""

from __future__ import annotations

import csv
import io
import time
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

from facturia_matching.infra.cache import registered_cache
from facturia_matching.padron.excel import sheet_client
from facturia_matching.padron.excel.header_row import headers_from_rows

# .xlsx / .xlsm uploaded to Drive (not converted to a native Google Sheet).
_OFFICE_MIMES = frozenset(
    {
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.ms-excel.sheet.macroenabled.12",
    }
)
_OFFICE_BYTES_TTL_SEC = 120.0
# sid → "google" | "xlsx"
_spreadsheet_kind: Dict[str, str] = {}
# sid → (ts, drive file name, xlsx bytes)
_office_bytes_cache: Dict[str, Tuple[float, str, bytes]] = {}


@registered_cache("excel.drive_xlsx")
def clear_spreadsheet_kind_cache() -> None:
    """Drop Drive-vs-Sheets detection and the downloaded workbook cache."""
    _spreadsheet_kind.clear()
    _office_bytes_cache.clear()


def _is_office_spreadsheet_error(exc: BaseException) -> bool:
    """True when Sheets/export refused an Office file (xlsx sitting in Drive)."""
    low = str(exc).lower()
    return "office file" in low or "must not be an office" in low


def _is_office_mime(mime: str) -> bool:
    m = (mime or "").strip().lower()
    return m in _OFFICE_MIMES or "spreadsheetml.sheet" in m or "sheet.macroenabled" in m


def _should_read_as_office(exc: BaseException, file_id: str, timeout: int = 30) -> bool:
    """Sheets/export 400 on an uploaded workbook → read it via Drive."""
    if _spreadsheet_kind.get(file_id) == "xlsx":
        return True
    if _is_office_spreadsheet_error(exc):
        _spreadsheet_kind[file_id] = "xlsx"
        return True
    if "HTTP 400" not in str(exc):
        return False
    try:
        meta = sheet_client._drive_file_meta(file_id, timeout=timeout)
    except Exception:
        return False
    mime = str(meta.get("mimeType") or "")
    if mime == "application/vnd.google-apps.spreadsheet":
        return False
    if _is_office_mime(mime):
        _spreadsheet_kind[file_id] = "xlsx"
        return True
    return False


def _office_bytes(file_id: str, timeout: int = 30) -> Tuple[str, bytes]:
    """Download the xlsx bytes (short cache). Returns ``(drive file name, bytes)``."""
    sid = (file_id or "").strip()
    now = time.time()
    cached = _office_bytes_cache.get(sid)
    if cached and (now - cached[0]) < _OFFICE_BYTES_TTL_SEC:
        return cached[1], cached[2]
    meta = sheet_client._drive_file_meta(sid, timeout=timeout)
    mime = str(meta.get("mimeType") or "")
    name = str(meta.get("name") or sid)
    low_name = name.lower()
    if mime == "application/vnd.ms-excel" or low_name.endswith(".xls"):
        raise RuntimeError(
            "El archivo en Drive es un Excel .xls. Guardalo como .xlsx "
            "o convertilo a Hoja de cálculo de Google."
        )
    if "opendocument.spreadsheet" in mime or low_name.endswith(".ods"):
        raise RuntimeError(
            "El archivo en Drive es ODS. Guardalo como .xlsx "
            "o convertilo a Hoja de cálculo de Google."
        )
    if mime and mime != "application/octet-stream" and not _is_office_mime(mime):
        raise RuntimeError(f"El archivo de Drive no es un Excel (.xlsx): {mime}")
    data = sheet_client._drive_download_bytes(sid, timeout=timeout)
    if not data.startswith(b"PK"):
        raise RuntimeError(
            "No se pudo leer el Excel de Drive (el archivo no es .xlsx). "
            "Guardalo como .xlsx o convertilo a Hoja de cálculo de Google."
        )
    _office_bytes_cache[sid] = (now, name, data)
    _spreadsheet_kind[sid] = "xlsx"
    return name, data


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime):
        return value.strftime("%d/%m/%Y")
    if isinstance(value, date):
        return value.strftime("%d/%m/%Y")
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, int):
        return str(value)
    return str(value).strip()


def _open_office_workbook(file_id: str, timeout: int = 30):
    """Return ``(drive name, workbook)``. Caller must ``close()`` the workbook."""
    from openpyxl import load_workbook

    name, data = _office_bytes(file_id, timeout=timeout)
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:
        raise RuntimeError(
            "No se pudo abrir el Excel de Drive. Guardalo como .xlsx "
            "o convertilo a Hoja de cálculo de Google."
        ) from e
    return name, wb


def _pick_office_sheet(wb: Any, *, title: str = "", gid: Optional[str] = None):
    """Return ``(worksheet, title, gid)``. ``gid`` for an xlsx is the 0-based tab index."""
    names = list(wb.sheetnames)
    if not names:
        raise ValueError("El Excel no tiene hojas")
    gid_s = (gid or "").strip()
    title_s = (title or "").strip()
    if gid_s.isdigit():
        idx = int(gid_s)
        if idx < 0 or idx >= len(names):
            raise ValueError(f"No hay hoja con gid={gid_s} en el Excel")
        chosen = names[idx]
        return wb[chosen], chosen, str(idx)
    if title_s:
        for i, name in enumerate(names):
            if name.casefold() == title_s.casefold():
                return wb[name], name, str(i)
        raise ValueError(f"No hay hoja {title_s!r} en el Excel")
    return wb[names[0]], names[0], "0"


def _worksheet_rows(ws: Any) -> List[List[str]]:
    rows: List[List[str]] = []
    for raw in ws.iter_rows(values_only=True):
        rows.append([_cell_text(v) for v in raw])
    return rows


def _rows_as_csv(rows: List[List[str]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerows(rows)
    return buf.getvalue()


def _list_office_sheets(spreadsheet_id: str, timeout: int = 30) -> Dict[str, Any]:
    sid = (spreadsheet_id or "").strip()
    name, wb = _open_office_workbook(sid, timeout=timeout)
    try:
        sheets_out: List[Dict[str, Any]] = []
        for index, title in enumerate(wb.sheetnames):
            sheets_out.append(
                {
                    "title": str(title),
                    "sheet_id": index,
                    "gid": str(index),
                    "index": index,
                }
            )
    finally:
        wb.close()
    return {
        "spreadsheet_id": sid,
        "title": name,
        "source": "xlsx",
        "sheets": sheets_out,
    }


def _office_sheet_csv(
    spreadsheet_id: str,
    gid: Optional[str] = None,
    timeout: int = 30,
) -> str:
    _name, wb = _open_office_workbook(spreadsheet_id, timeout=timeout)
    try:
        ws, _title, _gid = _pick_office_sheet(wb, gid=gid)
        return _rows_as_csv(_worksheet_rows(ws))
    finally:
        wb.close()


def _office_first_row(
    spreadsheet_id: str,
    *,
    sheet_title: str = "",
    sheet_gid: str = "",
    skip_empty: bool = True,
    timeout: int = 30,
) -> Dict[str, Any]:
    sid = (spreadsheet_id or "").strip()
    _name, wb = _open_office_workbook(sid, timeout=timeout)
    try:
        _ws, title, gid = _pick_office_sheet(wb, title=sheet_title, gid=sheet_gid)
        raw_rows = _worksheet_rows(_ws)
    finally:
        wb.close()
    picked = headers_from_rows(raw_rows, skip_empty=skip_empty)
    return {
        "spreadsheet_id": sid,
        "sheet_title": title,
        "sheet_gid": gid,
        "values": picked["values"],
        "count": picked["count"],
        "header_row": picked["header_row"],
        "source": "xlsx",
    }


def _load_office_workbook_writable(file_id: str, timeout: int = 30):
    """Return ``(drive name, mime, workbook)`` opened for edit. Caller closes it."""
    from openpyxl import load_workbook

    name, data = _office_bytes(file_id, timeout=timeout)
    try:
        meta = sheet_client._drive_file_meta(file_id, timeout=timeout)
    except Exception:
        meta = {}
    mime = str(meta.get("mimeType") or "")
    keep_vba = "macroenabled" in mime.lower() or name.lower().endswith(".xlsm")
    try:
        wb = load_workbook(io.BytesIO(data), keep_vba=keep_vba)
    except Exception as e:
        raise RuntimeError(
            "No se pudo abrir el Excel de Drive para escribir. "
            "Guardalo como .xlsx."
        ) from e
    return name, mime, wb


def _workbook_bytes(wb: Any) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    data = buf.getvalue()
    if not data.startswith(b"PK"):
        raise RuntimeError("No se pudo rearmar el Excel para subirlo a Drive.")
    return data


def _last_used_row(ws: Any, n_cols: int) -> int:
    """1-based last row with a value in the first ``n_cols`` columns. 0 if empty."""
    last = 0
    width = max(int(n_cols or 1), 1)
    for i, raw in enumerate(
        ws.iter_rows(min_row=1, max_col=width, values_only=True),
        start=1,
    ):
        if any(v is not None and str(v).strip() != "" for v in raw):
            last = i
    return last


def _apply_rows_to_worksheet(ws: Any, start_row: int, rows: List[List[str]]) -> str:
    """Write ``rows`` at ``start_row``. Empty cells stay blank. Returns the A1 span."""
    n_cols = max(len(r) for r in rows)
    for r_off, row in enumerate(rows):
        for c_off in range(n_cols):
            raw = row[c_off] if c_off < len(row) else ""
            text = "" if raw is None else str(raw)
            ws.cell(row=start_row + r_off, column=1 + c_off).value = text or None
    end_row = start_row + len(rows) - 1
    return f"A{start_row}:{sheet_client._col_letter(n_cols)}{end_row}"


def _content_type_for_office(name: str, mime: str) -> str:
    if _is_office_mime(mime):
        return mime
    if (name or "").lower().endswith(".xlsm"):
        return "application/vnd.ms-excel.sheet.macroenabled.12"
    return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _office_write_rows(
    spreadsheet_id: str,
    sheet_title: str,
    rows: List[List[str]],
    *,
    start_row_1based: Optional[int] = None,
    timeout: int = 30,
) -> Dict[str, Any]:
    """Append or place rows inside a Drive ``.xlsx`` and upload the same file."""
    sid = (spreadsheet_id or "").strip()
    title = (sheet_title or "").strip()
    name, mime, wb = _load_office_workbook_writable(sid, timeout=timeout)
    try:
        ws, chosen, gid = _pick_office_sheet(wb, title=title)
        if start_row_1based is None:
            n_cols = max(len(r) for r in rows)
            start_row = _last_used_row(ws, n_cols) + 1
        else:
            start_row = int(start_row_1based)
        local = _apply_rows_to_worksheet(ws, start_row, rows)
        payload = _workbook_bytes(wb)
    finally:
        wb.close()
    content_type = _content_type_for_office(name, mime)
    sheet_client._drive_upload_media(sid, payload, content_type, timeout=max(timeout, 60))
    _office_bytes_cache[sid] = (time.time(), name, payload)
    _spreadsheet_kind[sid] = "xlsx"
    return {
        "spreadsheet_id": sid,
        "sheet_title": chosen,
        "sheet_gid": gid,
        "appended": len(rows),
        "updated_range": sheet_client._a1_sheet_range(chosen, local),
        "start_row": start_row,
        "source": "xlsx",
        "raw": {"source": "xlsx"},
    }
