"""One-time browser upload page → FacturIA POST /api/process (no base64 in Claude)."""

from __future__ import annotations

import html
import logging
from typing import Optional

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse

from facturia_matching.mcp import auth_context
from facturia_matching.mcp import oauth_as as oa
from facturia_matching.mcp.facturia_client import (
    FacturiaApiClient,
    FacturiaApiError,
    extract_process_number,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["mcp-upload"])

UPLOAD_TTL_SEC = 20 * 60


def mint_upload_token(*, username: str, session_cookie: str, description: str = "") -> str:
    import secrets
    import time

    now = int(time.time())
    return oa.sign_payload(
        {
            "typ": "mcp_upload",
            "iat": now,
            "exp": now + UPLOAD_TTL_SEC,
            "sub": username or "",
            "sid": (session_cookie or "")[:512],
            "description": (description or "")[:200],
            "jti": secrets.token_hex(8),
        }
    )


def _page(
    *,
    title: str,
    body: str,
    status: int = 200,
) -> HTMLResponse:
    doc = f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>{html.escape(title)}</title>
  <style>
    :root {{ color-scheme: light; --ink:#1a1f2e; --muted:#5c6578; --line:#d8dde8; --bg:#f3f5f9; --card:#fff; --accent:#1f4b99; --ok:#0f6b3c; }}
    body {{ margin:0; min-height:100vh; font-family:"Segoe UI",system-ui,sans-serif; background:
      radial-gradient(1000px 500px at 0% 0%, #d9e6ff, transparent 55%), var(--bg);
      color:var(--ink); display:flex; align-items:center; justify-content:center; padding:24px; }}
    main {{ width:100%; max-width:460px; background:var(--card); border:1px solid var(--line); border-radius:14px; padding:28px 26px; box-shadow:0 12px 40px rgba(26,31,46,.08); }}
    h1 {{ margin:0 0 8px; font-size:1.3rem; }}
    p {{ color:var(--muted); line-height:1.45; }}
    label {{ display:block; font-size:.82rem; font-weight:600; margin:14px 0 6px; }}
    input[type=text], input[type=file] {{ width:100%; }}
    input[type=text] {{ padding:10px 12px; border:1px solid var(--line); border-radius:8px; }}
    button {{ margin-top:16px; width:100%; padding:12px; border:0; border-radius:8px; background:var(--accent); color:#fff; font-weight:600; cursor:pointer; }}
    .ok {{ color:var(--ok); font-size:1.15rem; font-weight:700; }}
    .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size:1.4rem; }}
    .err {{ background:#fde8e8; color:#9b1c1c; border:1px solid #f3c1c1; border-radius:8px; padding:10px 12px; }}
  </style>
</head>
<body><main>{body}</main></body>
</html>"""
    return HTMLResponse(doc, status_code=status)


def _load_token(token: str) -> dict:
    payload = oa.verify_payload(token)
    if payload.get("typ") != "mcp_upload":
        raise ValueError("token de subida inválido")
    if not payload.get("sid"):
        raise ValueError("token sin sesión FacturIA — reconectá el MCP y pedí un link nuevo")
    return payload


@router.get("/mcp-upload/{token}")
async def upload_form(token: str):
    try:
        claims = _load_token(token)
    except Exception as exc:
        return _page(
            title="Link inválido",
            body=f'<h1>Link inválido o vencido</h1><p class="err">{html.escape(str(exc))}</p>'
            "<p>En Claude pedí un link nuevo de subida.</p>",
            status=400,
        )
    user = html.escape(str(claims.get("sub") or ""))
    desc = html.escape(str(claims.get("description") or "Subida MCP"))
    body = f"""
    <h1>Subir factura a FacturIA</h1>
    <p>Sesión: <strong>{user or "FacturIA"}</strong>. El archivo va directo a FacturIA (staging/prod según el entorno); no se publica en internet.</p>
    <form method="post" enctype="multipart/form-data">
      <label for="description">Descripción</label>
      <input id="description" name="description" type="text" value="{desc}" />
      <label for="file">Archivo (jpg, png o pdf ≤ 5 MB)</label>
      <input id="file" name="file" type="file" accept=".jpg,.jpeg,.png,.pdf,image/jpeg,image/png,application/pdf" required />
      <button type="submit">Subir y crear proceso</button>
    </form>
    """
    return _page(title="Subir factura", body=body)


@router.post("/mcp-upload/{token}")
async def upload_submit(
    token: str,
    file: UploadFile = File(...),
    description: Optional[str] = Form(None),
):
    try:
        claims = _load_token(token)
    except Exception as exc:
        return _page(
            title="Link inválido",
            body=f'<h1>Link inválido o vencido</h1><p class="err">{html.escape(str(exc))}</p>',
            status=400,
        )

    raw = await file.read()
    filename = file.filename or "factura.pdf"
    desc = (description or "").strip() or str(claims.get("description") or "Subida MCP")
    ctx = auth_context.set_auth_context(
        username=str(claims.get("sub") or ""),
        session_cookie=str(claims.get("sid") or ""),
    )
    try:
        payload = FacturiaApiClient().create_process(
            description=desc,
            filename=filename,
            content=raw,
            content_type=file.content_type,
        )
        pn = extract_process_number(payload)
    except FacturiaApiError as exc:
        return _page(
            title="Error al subir",
            body=f"<h1>No se pudo crear el proceso</h1><p class=\"err\">{html.escape(str(exc))}</p>"
            "<p>Volvé atrás e intentá de nuevo, o pedí un link nuevo en Claude.</p>",
            status=400,
        )
    except Exception as exc:
        logger.exception("mcp upload failed")
        return _page(
            title="Error",
            body=f'<h1>Error</h1><p class="err">{html.escape(str(exc))}</p>',
            status=500,
        )
    finally:
        auth_context.reset_auth_context(ctx)

    if pn is None:
        return _page(
            title="Sin process_number",
            body="<h1>Subida OK pero sin número</h1>"
            f"<pre>{html.escape(str(payload)[:800])}</pre>",
            status=500,
        )

    body = f"""
    <h1>Listo</h1>
    <p class="ok">Proceso creado en FacturIA</p>
    <p>Número de proceso:</p>
    <p class="mono">{pn}</p>
    <p>Volvé a Claude y pegá: <strong>proceso {pn}</strong> (o pedile que revise el matching de ese número).</p>
    <p style="font-size:.85rem">El OCR puede tardar un minuto; si Claude dice que aún no está listo, pedile wait / preview de nuevo.</p>
    """
    return _page(title=f"Proceso {pn}", body=body)
