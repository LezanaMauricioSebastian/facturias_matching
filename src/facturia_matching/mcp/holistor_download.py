"""Link para descargar el XLSX del asiento Holistor.

El token lleva las filas firmadas. Cualquier instancia arma el Excel al
abrirlo, se puede clickear más de una vez y no hay una espera previa.

Importante: las filas del token vienen de ``as_dict()`` (fecha texto, montos
es-AR, cuenta con puntos). Al armar el Excel hay que pasar por
``lines_to_xlsx_bytes``; volcar esas celdas crudas hace que Holistor Validar
rechace el archivo (fecha inválida / cuenta inexistente / valor negativo).
"""

from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter
from fastapi.responses import Response

from facturia_matching.mcp.oauth_as import sign_payload, verify_payload
from facturia_matching.padron.holistor.holistor_asientos import (
    HOLISTOR_ASIENTO_COLUMNS,
    lines_from_export_dicts,
    lines_to_xlsx_bytes,
    parse_date,
)

router = APIRouter(tags=["holistor-download"])

_LINK_TTL_SEC = 7 * 24 * 60 * 60

_MESES = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)


def _label_year_month(raw: str) -> str:
    text = (raw or "").strip()
    if len(text) >= 7 and text[4] == "-":
        try:
            mes = int(text[5:7])
        except ValueError:
            mes = 0
        if 1 <= mes <= 12:
            return f"{_MESES[mes - 1]} {text[:4]}"
    return ""


def decir_asiento_listo(
    year_month: Optional[str] = None,
    *,
    meses: Optional[List[str]] = None,
) -> str:
    """Frase para el contador: el Excel está armado y el link lo descarga."""
    month_keys = [str(m).strip() for m in (meses or []) if str(m).strip()]
    if not month_keys and (year_month or "").strip():
        month_keys = [(year_month or "").strip()]
    if len(month_keys) > 1:
        n = len(month_keys)
        return (
            f"Un solo Excel con los {n} asientos del período. "
            "Holistor los separa al importar. "
            "Abrí el link para descargar el Excel. "
            "En Holistor: Útiles → Importar → Asiento."
        )
    cuando = _label_year_month(month_keys[0] if month_keys else "") or "ese período"
    return (
        f"El asiento de {cuando} está armado. "
        "Abrí el link para descargar el Excel. "
        "En Holistor se importa a mano: Útiles → Importar → Asiento."
    )


def months_from_rows(rows: Optional[List[Any]]) -> List[str]:
    """Meses YYYY-MM presentes en las filas del preview (ordenados)."""
    seen: Dict[str, None] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        d = parse_date(row.get("fecha") or row.get("Fecha") or row.get("invoice_date"))
        if not d:
            continue
        seen[f"{d.year:04d}-{d.month:02d}"] = None
    return sorted(seen.keys())


def aviso_no_loop_por_mes(
    *,
    year_month: Optional[str] = None,
    meses_en_resultado: Optional[List[str]] = None,
    meses_en_preview: Optional[List[str]] = None,
) -> str:
    """Si el modelo filtró un mes de un preview multi-mes, no debe volver a llamar."""
    ym = (year_month or "").strip()
    preview_months = [str(m).strip() for m in (meses_en_preview or []) if str(m).strip()]
    result_months = [str(m).strip() for m in (meses_en_resultado or []) if str(m).strip()]
    if ym and len(preview_months) > 1:
        n = len(preview_months)
        return (
            f"PROHIBIDO: no llames otra vez con otro year_month. "
            f"Este preview tiene {n} meses. "
            "UNA sola llamada armar_asiento_holistor(preview_id=…) sin year_month "
            f"devuelve un solo Excel con los {n} asientos; Holistor los separa al importar. "
            "No armes una tabla con un link Bajar por mes."
        )
    if not ym and len(result_months) > 1:
        n = len(result_months)
        return (
            f"Mostrá un solo download_url (un Excel con los {n} asientos). "
            "No armes una tabla con un link Bajar por mes. "
            "Holistor separa los asientos al importar."
        )
    return ""


def _public_base() -> str:
    explicit = (os.environ.get("FACTURIA_MCP_PUBLIC_URL") or "").strip().rstrip("/")
    if explicit:
        return explicit
    matching = (os.environ.get("FACTURIA_MATCHING_URL") or "").strip().rstrip("/")
    return matching or "http://127.0.0.1:8080"


def _sheet_rows(rows: Optional[List[Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for row in rows or []:
        if isinstance(row, dict) and any(
            row.get(col) not in (None, "") for col in HOLISTOR_ASIENTO_COLUMNS
        ):
            out.append({col: row.get(col, "") for col in HOLISTOR_ASIENTO_COLUMNS})
    return out


def publish_xlsx(
    data: bytes = b"",
    filename: str = "holistor_asientos.xlsx",
    *,
    sheet_rows: Optional[List[Any]] = None,
) -> Dict[str, str]:
    """URL pública. `data` se ignora: el Excel se reconstruye de las filas."""
    rows = _sheet_rows(sheet_rows)
    if not rows and not data:
        return {}
    if not rows:
        return {}
    name = (filename or "holistor_asientos.xlsx").strip() or "holistor_asientos.xlsx"
    token = sign_payload(
        {
            "typ": "holistor_xlsx",
            "fn": name,
            "rows": rows,
            "exp": int(time.time()) + _LINK_TTL_SEC,
        }
    )
    return {
        "download_url": f"{_public_base()}/api/holistor/asientos/{token}",
        "filename": name,
    }


def xlsx_from_rows(rows: List[Dict[str, Any]]) -> bytes:
    """Mismo contrato que ``lines_to_xlsx_bytes`` (Holistor Validar)."""
    return lines_to_xlsx_bytes(lines_from_export_dicts(rows))


@router.get("/api/holistor/asientos/{token:path}")
def download_holistor_xlsx(token: str) -> Response:
    try:
        payload = verify_payload(token)
    except ValueError:
        return Response(
            content="El enlace no es válido. Pedí de nuevo el asiento.",
            status_code=404,
            media_type="text/plain",
        )
    if payload.get("typ") != "holistor_xlsx":
        return Response(content="El enlace no es válido.", status_code=404, media_type="text/plain")
    rows = payload.get("rows")
    if not isinstance(rows, list) or not rows:
        return Response(content="El enlace no tiene filas.", status_code=404, media_type="text/plain")
    name = str(payload.get("fn") or "holistor_asientos.xlsx")
    data = xlsx_from_rows([row for row in rows if isinstance(row, dict)])
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
