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


def decir_asiento_listo(year_month: Optional[str] = None) -> str:
    """Frase para el contador: el Excel está armado y el link lo descarga."""
    raw = (year_month or "").strip()
    cuando = "ese período"
    if len(raw) >= 7 and raw[4] == "-":
        try:
            mes = int(raw[5:7])
        except ValueError:
            mes = 0
        if 1 <= mes <= 12:
            cuando = f"{_MESES[mes - 1]} {raw[:4]}"
    return (
        f"El asiento de {cuando} está armado. "
        "Abrí el link para descargar el Excel. "
        "En Holistor se importa a mano: Útiles → Importar → Asiento."
    )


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
