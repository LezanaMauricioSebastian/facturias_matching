"""Facturia matching MCP: preview → confirm → Odoo / Excel / Holistor.

Run (matching UI must be up, default http://127.0.0.1:8080):

    FACTURIA_MATCHING_URL=http://127.0.0.1:8080 python -m facturia_matching.mcp

Or after ``pip install 'facturia-matching[mcp]'``:

    facturia-mcp
"""

from __future__ import annotations

import base64
import os
import time
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

import requests

from facturia_matching.mcp.api_client import MatchingApiClient, MatchingApiError
from facturia_matching.mcp.confirm import ConfirmStore, ConfirmationError
from facturia_matching.mcp.facturia_client import (
    FacturiaApiClient,
    FacturiaApiError,
    coerce_process_number_meta,
    extract_init_callback,
    extract_process_number,
)
from facturia_matching.mcp.preview import build_label_indexes, build_match_preview

INSTRUCTIONS = """
Sos el asistente de FacturIA Matching para contadores.

Cuando el usuario pide comprobantes de ARCA o un período (sin foto ni PDF):
NO llames prepare_invoice_upload.
Llamá start_arca_process(fecha_desde, fecha_hasta, cuit_delegado si lo tiene)
una sola vez. Si responde reused, ese process_number ya tiene las facturas:
no crees otro. Si ok es false por AFIP, decile al contador que el login de
ARCA no respondió. No digas que el período está vacío, no pidas revisar la
delegación del CUIT y no vuelvas a llamar start_arca_process.
Si un preview trae use_process_number, usá ese número.
Después preguntá qué quiere hacer: borrador en Odoo, CSV, planilla u holistor.
No asumas Holistor ni Odoo. Si ya lo dijo en el pedido, usá ese destination.
No pases empresa ni odoo_profile: salen de la sesión. Si el tool dice que la
empresa no tiene Odoo habilitado, no elijas otro perfil y no menciones
variables de entorno ni archivos. Ofrecé csv, planilla u holistor.

Cuando el destination elegido es holistor: no preguntes cuentas, CUIT ni tipo,
y no ofrezcas "una cuenta por proveedor" o "una cuenta general". Sin padrón
usá Mercaderías. Neto e IVA en 0 con total es factura B, no un problema.
En el mismo turno: confirm_invoice_preview y download_holistor_asientos una
vez por mes (year_month=YYYY-MM). Mostrá lines (Cuenta / Debe / Haber),
totales y download_url. El Importar dentro de Holistor es manual.

Cuando el usuario necesita cargar una factura nueva en foto o PDF (aunque no diga cómo):
en el PRIMER paso llamá SIEMPRE prepare_invoice_upload.
Mostrale solo el upload_url (pantalla FacturIA /client/facturias) con un mensaje
corto: "Abrí este link, subí la factura ahí y pegame el número de proceso".
No uses base64, no inventes links de subida temporales, no ofrezcas hosts públicos.

Destinos: odoo (borrador) | csv | planilla | holistor.
Si el contador no lo dijo, preview_invoice_match sin destination devuelve el
menú. Preguntá y no llames un tool de cierre hasta que elija. No asumas Odoo
ni Holistor.

process_number es el correlativo por empresa, no un id global.
La empresa sale de la sesión (no se la pidas ni la pases). Si un tool dice
que la empresa no tiene Odoo habilitado, no reintentes con otro perfil
y no leas rutas ni variables: ofrecé csv, planilla u holistor.

Listo lo decide FacturIA (GET /api/process), no el matching.
Si facturia_status es success o completed, o ready es true: el proceso está
listo. Preguntá el destino y llamá preview_invoice_match. No vuelvas a llamar
wait_process_ready.
partial, pending o processing con facturas en el listado o en el matching: también está listo.
Esos estados sin facturas en los dos: FacturIA ya respondió. No vuelvas a llamar
wait_process_ready en el mismo turno. Decile al contador que avise más tarde.
Si el error dice que el proceso no está en la empresa, no es el OCR: no reintentes.
No digas que FacturIA no contestó si el error es el matching en 127.0.0.1:8080.
start_arca_process con el número recién creado no significa que ya esté listo.

Con process_number (pegado o ya conocido) y destination ya elegido:
1) Si todavía no está en success y no hay facturas, wait_process_ready.
   Si ya está en success, no lo llames: preview_invoice_match(destination=…)
2) En Odoo, si falta proveedor o diario: search_proveedor / search_diario y
   assign_comprobante_header. No inventes ids. El número de comprobante también
   se edita ahí: assign_comprobante_header(document_number="99999-99999999").
   No digas que no se puede cambiar. Producto y cuenta:
   search_producto / search_cuenta y assign_line_fields o fill_missing_accounts.
   IIBB, percepción e impuesto interno no son cuentas: search_otros_impuestos
   lista el desplegable y el nombre exacto va a assign_line_fields(otros_impuestos=...).
   El preview Odoo usa las filas del matching (las de la pantalla) y la misma
   validación que el import.
   En Holistor no preguntes nada más: el pedido ya es el OK. Confirmá y bajá
   el asiento en el mismo turno. Si import_odoo_draft vuelve ok false, leé el
   error: no se creó el comprobante.
3) confirm_invoice_preview → tool de cierre según lo que eligió:
   - odoo → import_odoo_draft (solo borrador; nunca posted)
   - csv → export_csv
   - planilla → append_gastos_sheet
   - holistor → download_holistor_asientos (XLSX; mostrá download_url; el Importar en Holistor es manual)
Atajo Holistor (mes ya en rows + padrón del estudio):
  export_holistor_asientos(rows=…, padron_rows=…, year_month=YYYY-MM, include_xlsx=true).
  Mostrá lines Cuenta/Debe/Haber, totales y download_url.
  xlsx_base64 queda de respaldo. No armes planillas inventadas ni tablas
  “sin clasificar” como entregable — eso va en unclassified del JSON.
Nunca inventes impuestos ni partner_id. Nunca cierres sin confirmation_token.
upload_invoice_process solo si el usuario te pasa una file_url corta explícita.
""".strip()

_store = ConfirmStore()
_client: Optional[MatchingApiClient] = None
_facturia: Optional[FacturiaApiClient] = None


def _api() -> MatchingApiClient:
    global _client
    if _client is None:
        _client = MatchingApiClient()
    return _client


def _facturia_api() -> FacturiaApiClient:
    global _facturia
    if _facturia is None:
        _facturia = FacturiaApiClient()
    return _facturia


def _err(exc: Exception) -> Dict[str, Any]:
    return {"ok": False, "error": str(exc)}


def _resolve_preview_labels(
    rows: list,
    *,
    empresa: Optional[str],
    odoo_profile: str,
) -> Dict[str, Dict[str, str]]:
    """Carga catálogo UI y completa proveedores faltantes vía search (CUIT / id)."""
    # En loopback ese GET entra al mismo worker y puede colgar el preview
    # después de que las filas ya están. Los nombres salen de la fila.
    if _api().is_loopback():
        return {}
    options: Dict[str, Any] = {}
    try:
        options = _api().get_options(empresa=empresa, odoo_profile=odoo_profile)
    except Exception:
        options = {}
    indexes = build_label_indexes(options)
    partners = dict(indexes.get("proveedores") or {})

    needed: Dict[str, str] = {}  # partner_id → query hint (cuit or id)
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        pid = str(row.get("partner_id") or "").strip()
        if not pid or pid in partners:
            continue
        cuit = str(row.get("CUIT") or row.get("cuit") or row.get("vat") or "").strip()
        needed[pid] = cuit or pid

    for pid, hint in needed.items():
        q = (hint or pid).strip()
        if len(q) < 2:
            continue
        try:
            data = _api().search_partners(
                q, limit=20, empresa=empresa, odoo_profile=odoo_profile
            )
        except Exception:
            continue
        for p in (data.get("proveedores") if isinstance(data, dict) else None) or []:
            if not isinstance(p, dict) or p.get("id") is None:
                continue
            found_id = str(p["id"]).strip()
            name = str(p.get("name") or "").strip()
            if found_id and name:
                partners[found_id] = name
        if pid in partners:
            continue
        # Fallback: a veces el hint es el id numérico y la búsqueda por name no pega.
        if hint != pid and len(pid) >= 2:
            try:
                data = _api().search_partners(
                    pid, limit=5, empresa=empresa, odoo_profile=odoo_profile
                )
            except MatchingApiError:
                continue
            for p in (data.get("proveedores") if isinstance(data, dict) else None) or []:
                if isinstance(p, dict) and str(p.get("id")) == pid and p.get("name"):
                    partners[pid] = str(p["name"]).strip()

    indexes["proveedores"] = partners
    return indexes














def _persist_preview_rows(rec) -> Optional[str]:
    """Guarda conversión en matching UI para que el import (u otra instancia) vea los edits."""
    try:
        _api().put_conversion(
            rec.process_number,
            rec.rows,
            empresa=rec.empresa,
            odoo_profile=rec.odoo_profile,
        )
        return None
    except MatchingApiError as exc:
        return str(exc)

























from facturia_matching.mcp.tools_search import tool_odoo_health, tool_search_proveedor, tool_search_producto, tool_search_cuenta, tool_search_diario, tool_search_otros_impuestos
from facturia_matching.mcp.tools_preview import _rows_for_comprobante, _rebuild_preview_summary, tool_assign_line_fields, tool_assign_comprobante_header, tool_fill_missing_accounts, tool_init_erp_import, tool_preview_invoice_match, tool_confirm_invoice_preview, tool_import_odoo_draft
from facturia_matching.mcp.tools_upload import _decode_file_payload, tool_prepare_invoice_upload, tool_start_arca_process, tool_upload_invoice_process, tool_wait_process_ready
from facturia_matching.mcp.tools_holistor import tool_export_holistor_asientos
from facturia_matching.mcp.tools_export import (
    tool_append_gastos_sheet,
    tool_download_holistor_asientos,
    tool_export_csv,
    tool_search_holistor_cuenta,
)


def _make_mcp_server():
    """MCPServer (mcp 2.x) or FastMCP (mcp 1.x)."""
    try:
        from mcp.server.mcpserver import MCPServer as _Server
    except ImportError:
        try:
            from mcp.server.fastmcp import FastMCP as _Server
        except ImportError as exc:  # pragma: no cover
            raise SystemExit(
                "Falta el paquete MCP. Instalá con: pip install 'mcp>=1.2.0'\n"
                f"Detalle: {exc}"
            ) from exc
    return _Server(
        "facturia-matching",
        instructions=INSTRUCTIONS,
    )


def create_mcp_server():
    """Build MCP app with accountant tools (requires optional dependency ``mcp``)."""
    mcp = _make_mcp_server()
    mcp.tool(description=tool_odoo_health.__doc__)(tool_odoo_health)
    mcp.tool(description=tool_search_proveedor.__doc__)(tool_search_proveedor)
    mcp.tool(description=tool_search_producto.__doc__)(tool_search_producto)
    mcp.tool(description=tool_search_cuenta.__doc__)(tool_search_cuenta)
    mcp.tool(description=tool_search_diario.__doc__)(tool_search_diario)
    # El nombre que ven las instrucciones. Sin esto el tool queda como
    # tool_search_otros_impuestos y el modelo dice que no existe.
    tool_search_otros_impuestos.__name__ = "search_otros_impuestos"
    try:
        _otros_tool = mcp.tool(
            name="search_otros_impuestos",
            description=tool_search_otros_impuestos.__doc__,
        )
    except TypeError:
        _otros_tool = mcp.tool(description=tool_search_otros_impuestos.__doc__)
    _otros_tool(tool_search_otros_impuestos)
    mcp.tool(description=tool_prepare_invoice_upload.__doc__)(tool_prepare_invoice_upload)
    mcp.tool(description=tool_upload_invoice_process.__doc__)(tool_upload_invoice_process)
    mcp.tool(description=tool_start_arca_process.__doc__)(tool_start_arca_process)
    mcp.tool(description=tool_wait_process_ready.__doc__)(tool_wait_process_ready)
    mcp.tool(description=tool_init_erp_import.__doc__)(tool_init_erp_import)
    mcp.tool(description=tool_preview_invoice_match.__doc__)(tool_preview_invoice_match)
    mcp.tool(description=tool_assign_line_fields.__doc__)(tool_assign_line_fields)
    mcp.tool(description=tool_assign_comprobante_header.__doc__)(tool_assign_comprobante_header)
    mcp.tool(description=tool_fill_missing_accounts.__doc__)(tool_fill_missing_accounts)
    mcp.tool(description=tool_confirm_invoice_preview.__doc__)(tool_confirm_invoice_preview)
    mcp.tool(description=tool_import_odoo_draft.__doc__)(tool_import_odoo_draft)
    mcp.tool(description=tool_export_csv.__doc__)(tool_export_csv)
    mcp.tool(description=tool_append_gastos_sheet.__doc__)(tool_append_gastos_sheet)
    mcp.tool(description=tool_download_holistor_asientos.__doc__)(
        tool_download_holistor_asientos
    )
    mcp.tool(description=tool_search_holistor_cuenta.__doc__)(tool_search_holistor_cuenta)
    mcp.tool(description=tool_export_holistor_asientos.__doc__)(
        tool_export_holistor_asientos
    )
    return mcp


async def _send_401(send, *, www_authenticate: str):
    body = b'{"error":"unauthorized"}'
    await send(
        {
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", b"application/json"),
                (b"www-authenticate", www_authenticate.encode("latin1")),
                (b"content-length", str(len(body)).encode("ascii")),
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def _bearer_auth_asgi(app, expected: str):
    """Minimal Bearer gate for remote MCP (Claude static header / ChatGPT)."""

    async def middleware(scope, receive, send):
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        headers = {
            k.decode("latin1").lower(): v.decode("latin1")
            for k, v in scope.get("headers") or []
        }
        auth = headers.get("authorization") or ""
        ok = auth == f"Bearer {expected}" or headers.get("x-facturia-mcp-token") == expected
        if not ok:
            await _send_401(send, www_authenticate='Bearer realm="facturia-mcp"')
            return
        await app(scope, receive, send)

    return middleware


def _oauth_resource_asgi(app):
    """Require OAuth access token issued by our AS (FacturIA login bridge)."""
    from facturia_matching.mcp.oauth_as import (
        canonical_mcp_resource,
        public_base_url,
        verify_access_token,
    )

    static_bearer = (os.environ.get("FACTURIA_MCP_BEARER") or "").strip()
    if static_bearer.lower() in ("off", "none", "0", "false"):
        static_bearer = ""

    async def middleware(scope, receive, send):
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        headers = {
            k.decode("latin1").lower(): v.decode("latin1")
            for k, v in scope.get("headers") or []
        }
        # Build issuer/resource from Host / X-Forwarded-* when possible.
        host = headers.get("x-forwarded-host") or headers.get("host") or "localhost"
        proto = (headers.get("x-forwarded-proto") or "https").split(",")[0].strip()
        issuer = public_base_url(f"{proto}://{host}/")
        resource = canonical_mcp_resource(issuer)
        meta_url = f"{issuer}/.well-known/oauth-protected-resource"
        www = (
            f'Bearer FAKESECRET_k3l4m5n6o7p8q9r0s1t2="{meta_url}", '
            f'scope="mcp", realm="facturia-mcp"'
        )

        auth = headers.get("authorization") or ""
        token = ""
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
        if static_bearer and (
            token == static_bearer or headers.get("x-facturia-mcp-token") == static_bearer
        ):
            await app(scope, receive, send)
            return
        if not token:
            await _send_401(send, www_authenticate=www)
            return
        try:
            claims = verify_access_token(token, resource=resource)
        except Exception:
            await _send_401(send, www_authenticate=www)
            return
        from facturia_matching.mcp.auth_context import reset_auth_context, set_auth_context

        ctx_token = set_auth_context(
            username=str(claims.get("sub") or ""),
            session_cookie=str(claims.get("sid") or ""),
        )
        try:
            await app(scope, receive, send)
        finally:
            reset_auth_context(ctx_token)

    return middleware


def prepare_remote_mcp(*, path: str = "/"):
    """
    Build Streamable HTTP ASGI + session_manager for mounting on FastAPI.

    Caller must run ``async with session_manager.run():`` in the FastAPI lifespan
    (required by the MCP SDK task group).

    Returns ``(asgi_app, session_manager)``.
    """
    if os.environ.get("FACTURIA_MATCHING_URL"):
        global _client
        _client = MatchingApiClient(os.environ["FACTURIA_MATCHING_URL"])

    mcp = create_mcp_server()
    kwargs = {
        "streamable_http_path": path if path.startswith("/") else f"/{path}",
        "stateless_http": True,
        "host": os.environ.get("FACTURIA_MCP_HOST", "0.0.0.0"),
    }
    if not hasattr(mcp, "streamable_http_app"):
        raise SystemExit(
            "Tu paquete mcp no expone streamable_http_app. Actualizá: pip install 'mcp>=1.2'"
        )
    asgi = mcp.streamable_http_app(**kwargs)
    session_manager = mcp.session_manager

    from facturia_matching.mcp.oauth_as import oauth_enabled

    if oauth_enabled():
        asgi = _oauth_resource_asgi(asgi)
    else:
        bearer = (os.environ.get("FACTURIA_MCP_BEARER") or "").strip()
        if bearer and bearer.lower() not in ("off", "none", "0", "false"):
            asgi = _bearer_auth_asgi(asgi, bearer)
    return asgi, session_manager


def build_streamable_http_app(*, path: str = "/mcp"):
    """ASGI only (standalone). Prefer ``prepare_remote_mcp`` when mounting on FastAPI."""
    asgi, _manager = prepare_remote_mcp(path=path)
    return asgi


def main() -> None:
    # Allow override before first request
    if os.environ.get("FACTURIA_MATCHING_URL"):
        global _client
        _client = MatchingApiClient(os.environ["FACTURIA_MATCHING_URL"])
    mcp = create_mcp_server()
    transport = (os.environ.get("FACTURIA_MCP_TRANSPORT") or "stdio").strip().lower()
    if transport in ("streamable-http", "http", "sse"):
        host = os.environ.get("FACTURIA_MCP_HOST", "0.0.0.0")
        port = int(os.environ.get("FACTURIA_MCP_PORT") or os.environ.get("PORT") or "8081")
        path = os.environ.get("FACTURIA_MCP_PATH", "/mcp")
        if transport == "http":
            transport = "streamable-http"
        run_kwargs: Dict[str, Any] = {"transport": transport, "host": host, "port": port}
        if transport == "streamable-http":
            run_kwargs["stateless_http"] = True
            run_kwargs["streamable_http_path"] = path
        mcp.run(**run_kwargs)
        return
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
