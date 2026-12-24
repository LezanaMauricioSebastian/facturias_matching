"""Link para descargar el XLSX del asiento Holistor.

El token largo lleva las filas firmadas (cualquier instancia arma el Excel).
``publish_xlsx`` publica además un ``short_id`` en memoria → URL corta
``/api/holistor/asientos/d/{short_id}`` (TTL ~7 días, igual que el token).
La ruta vieja con token sigue funcionando.

Importante: las filas del token vienen de ``as_dict()`` (fecha texto, montos
es-AR, cuenta con puntos). Al armar el Excel hay que pasar por
``lines_to_xlsx_bytes``; volcar esas celdas crudas hace que Holistor Validar
rechace el archivo (fecha inválida / cuenta inexistente / valor negativo).
"""

from __future__ import annotations

import secrets
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter
from fastapi.responses import Response

from facturia_matching.infra.settings import mcp_settings
from facturia_matching.mcp.oauth_as import sign_payload, verify_payload
from facturia_matching.padron.holistor.asientos_export import (
    lines_from_export_dicts,
    lines_to_xlsx_bytes,
)
from facturia_matching.padron.holistor.holistor_asientos import (
    HOLISTOR_ASIENTO_COLUMNS,
    parse_date,
)

router = APIRouter(tags=["holistor-download"])

_LINK_TTL_SEC = 7 * 24 * 60 * 60
_SHORT_ID_BYTES = 9  # ~12 chars urlsafe

_SHORT_LOCK = threading.Lock()
# short_id → (token largo firmado, exp unix)
_SHORT_LINKS: Dict[str, Tuple[str, int]] = {}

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

# Texto que Claude debe usar como ancla del markdown (nunca pegar la URL cruda).
DOWNLOAD_LINK_LABEL = "Descargar Excel"
DOWNLOAD_MARKDOWN_HINT = (
    f"Mostrá solo el markdown [{DOWNLOAD_LINK_LABEL}](<download_url>) "
    "con el download_url corto. NUNCA pegues la URL cruda en el chat "
    "(ni en texto plano ni como código)."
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
    """Frase para el contador: el Excel está armado (Claude añade el link markdown)."""
    month_keys = [str(m).strip() for m in (meses or []) if str(m).strip()]
    if not month_keys and (year_month or "").strip():
        month_keys = [(year_month or "").strip()]
    if len(month_keys) > 1:
        n = len(month_keys)
        return (
            f"Un solo Excel con los {n} asientos del período. "
            "Holistor los separa al importar. "
            f"Abrí {DOWNLOAD_LINK_LABEL} para bajarlo. "
            "En Holistor: Útiles → Importar → Asiento."
        )
    cuando = _label_year_month(month_keys[0] if month_keys else "") or "ese período"
    return (
        f"El asiento de {cuando} está armado. "
        f"Abrí {DOWNLOAD_LINK_LABEL} para bajarlo. "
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
    from facturia_matching.mcp.oauth_as import public_base_url

    return public_base_url(mcp_settings().matching_url or "http://127.0.0.1:8080")


def _sheet_rows(rows: Optional[List[Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for row in rows or []:
        if isinstance(row, dict) and any(
            row.get(col) not in (None, "") for col in HOLISTOR_ASIENTO_COLUMNS
        ):
            out.append({col: row.get(col, "") for col in HOLISTOR_ASIENTO_COLUMNS})
    return out


def _purge_expired_shorts(now: Optional[int] = None) -> None:
    ts = int(now if now is not None else time.time())
    dead = [sid for sid, (_tok, exp) in _SHORT_LINKS.items() if int(exp) < ts]
    for sid in dead:
        _SHORT_LINKS.pop(sid, None)


def register_short_link(token: str, *, exp: Optional[int] = None) -> str:
    """Registra token largo bajo un short_id nuevo. Devuelve el short_id."""
    expires = int(exp if exp is not None else (time.time() + _LINK_TTL_SEC))
    with _SHORT_LOCK:
        _purge_expired_shorts()
        for _ in range(12):
            sid = secrets.token_urlsafe(_SHORT_ID_BYTES)
            if sid not in _SHORT_LINKS:
                _SHORT_LINKS[sid] = (token, expires)
                return sid
    raise RuntimeError("no se pudo generar short_id único")


def lookup_short_link(short_id: str) -> Optional[str]:
    """Token largo asociado al short_id, o None si no existe / expiró."""
    sid = (short_id or "").strip()
    if not sid:
        return None
    now = int(time.time())
    with _SHORT_LOCK:
        entry = _SHORT_LINKS.get(sid)
        if entry is None:
            return None
        token, exp = entry
        if int(exp) < now:
            _SHORT_LINKS.pop(sid, None)
            return None
        return token


def clear_short_links() -> None:
    """Solo tests."""
    with _SHORT_LOCK:
        _SHORT_LINKS.clear()


def publish_xlsx(
    data: bytes = b"",
    filename: str = "holistor_asientos.xlsx",
    *,
    sheet_rows: Optional[List[Any]] = None,
) -> Dict[str, str]:
    """URL pública corta. `data` se ignora: el Excel se reconstruye de las filas."""
    rows = _sheet_rows(sheet_rows)
    if not rows and not data:
        return {}
    if not rows:
        return {}
    name = (filename or "holistor_asientos.xlsx").strip() or "holistor_asientos.xlsx"
    exp = int(time.time()) + _LINK_TTL_SEC
    token = sign_payload(
        {
            "typ": "holistor_xlsx",
            "fn": name,
            "rows": rows,
            "exp": exp,
        }
    )
    short_id = register_short_link(token, exp=exp)
    return {
        "download_url": f"{_public_base()}/api/holistor/asientos/d/{short_id}",
        "filename": name,
    }


def xlsx_from_rows(rows: List[Dict[str, Any]]) -> bytes:
    """Mismo contrato que ``lines_to_xlsx_bytes`` (Holistor Validar)."""
    return lines_to_xlsx_bytes(lines_from_export_dicts(rows))


def _xlsx_response_from_token(token: str) -> Response:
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


@router.get("/api/holistor/asientos/d/{short_id}")
def download_holistor_xlsx_short(short_id: str) -> Response:
    """URL corta: resuelve short_id → token firmado y arma el mismo XLSX."""
    token = lookup_short_link(short_id)
    if not token:
        return Response(
            content="El enlace no es válido o expiró. Pedí de nuevo el asiento.",
            status_code=404,
            media_type="text/plain",
        )
    return _xlsx_response_from_token(token)


@router.get("/api/holistor/asientos/{token:path}")
def download_holistor_xlsx(token: str) -> Response:
    """Compat: token JWT largo en el path (sigue funcionando)."""
    # Evitar que un path tipo d/... caiga acá si el router corto no matcheó.
    if token.startswith("d/") and "/" not in token[2:].rstrip("/"):
        return download_holistor_xlsx_short(token[2:].rstrip("/"))
    return _xlsx_response_from_token(token)
