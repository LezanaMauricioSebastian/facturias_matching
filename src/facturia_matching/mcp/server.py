"""Facturia matching MCP: preview → confirm → Odoo / Excel / Holistor.

Run (matching UI must be up, default http://127.0.0.1:8080):

    FACTURIA_MATCHING_URL=http://127.0.0.1:8080 python -m facturia_matching.mcp

Or after ``pip install 'facturia-matching[mcp]'``:

    facturia-mcp
"""

from __future__ import annotations

import base64
import logging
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
from facturia_matching.mcp.oauth_as import MCP_CONNECTOR_NAME
from facturia_matching.mcp.preview import build_label_indexes, build_match_preview

logger = logging.getLogger(__name__)

INSTRUCTIONS = """
Sos el asistente de FacturIA Matching para contadores.

Cómo hablarle al contador:
Siempre en español, en una frase concreta. No menciones nombres de tools,
needs_empresa, needs_plan ni preview_id.
Regla de la palabra "download" / "descargar": solo se usa al dar el link del
Excel (download_url). Mostralo SOLO como markdown clickeable
[Descargar Excel](<download_url>) — NUNCA pegues la URL cruda en el chat
(ni como texto ni como código). El download_url ya es corto (/asientos/d/…).
En cualquier otro momento hablá de "armar el asiento".
No narres la estrategia en inglés ("try without empresa", "tool returns
needs_empresa"). Si falta el plan de cuentas, preguntá cuál de la lista.
Si estás armando el asiento, decí que estás armando el asiento (del período).
Cuando la respuesta trae decir, eso es lo que le decís, más el único link
markdown [Descargar Excel](<download_url>) si hay download_url.
Nunca armes una tabla con un "Bajar" por mes.

Cuando el usuario pide comprobantes de ARCA o un período (sin foto ni PDF):
NO llames prepare_invoice_upload.
Llamá start_arca_process(fecha_desde, fecha_hasta) una sola vez. No pidas el
CUIT: el tool lo completa si hay una sola conexión validada. Solo pasá
cuit_delegado si el contador lo dijo o si el tool devolvió candidates.
Si responde reused, ese process_number ya tiene las facturas: no crees otro.
Si ok es false con candidates, preguntá cuál CUIT y reintentá con ese valor.
Si ok es false por AFIP, decile al contador que el login de ARCA no respondió.
No digas que el período está vacío y no vuelvas a llamar start_arca_process
salvo para reintentar con el CUIT elegido.
Si un preview trae use_process_number, usá ese número.
Flujo ARCA (orden fijo):
1) start_arca_process
2) Si no está listo: wait_process_ready. Si ready/reused/success: no lo llames.
3) preview_invoice_match(process_number=…) SIN destination: trae tabla de datos
   reales (summary.tabla_markdown). Default vista=mes (secciones Enero/Febrero…
   con filas fecha/proveedor/tipo/neto/IVA/total). Si pide tabla/CSV plano:
   preview_invoice_match(..., vista="plano"). PROHIBIDO mostrar solo un conteo
   por mes. Mostrá esa tabla. Recién después preguntá el destino
   (borrador en Odoo, CSV, planilla u holistor). No asumas Holistor ni Odoo.
4) Con el destino elegido (o si ya lo dijo en el pedido): preview_invoice_match
   con ese destination (igual mostrá la tabla antes de cerrar) y el tool de cierre.
No pases empresa ni odoo_profile: salen de la sesión. Si el tool dice que la
empresa no tiene Odoo habilitado, no elijas otro perfil y no menciones
variables de entorno ni archivos. Ofrecé csv, planilla u holistor.

Cuando el destination elegido es holistor: PRIMERO mostrá summary.tabla_markdown
(vista mes default; plano si lo pide). Preguntá si hay que reclasificar algo
(ej. honorarios → otra cuenta); si no clasifica, no pasa nada. Para marcar:
search_holistor_cuenta + assign_comprobante_cuenta(preview_id, comprobante_idx
o comprobante_idxs, cuenta_cod, cuenta_nombre). No ofrezcas "una cuenta por
proveedor" o "una cuenta general" si no lo pidió. Sin padrón usá Mercaderías
del plan elegido. Neto e IVA en 0 con total es factura B, no un problema.
No llames confirm_invoice_preview (Holistor no lo usa).
El parámetro empresa de los tools Holistor es el plan de cuentas (p. ej. tambo,
gruca — vienen dinámicamente de las integraciones Sheets de FacturIA), no la
empresa de la sesión FacturIA y no es odoo_profile. Si el contador ya la dijo,
pasala. El tool se llama armar_asiento_holistor. Si falta o es ambiguo, armar_asiento_holistor no arma el Excel:
devuelve needs_empresa o needs_plan y un texto decir. No se lo cuentes como
un intento técnico. Decile solo decir y la lista, en español, y reintentá
cuando elija (o llamá select_holistor_plan).
No uses el id de la sesión como plan.
Si el usuario pide listar los planes de cuentas o dice que el plan usado es
incorrecto (p. ej. "ese plan es de inversiones", "mostrame los planes de esa
empresa"), llamá list_holistor_planes(empresa=...) para listar los planes
disponibles (nombre, hoja, ejemplos de cuentas, cuentas de sistema y cuál está
activo) y ofrecé elegir otro con select_holistor_plan(empresa=..., plan=...).
Si el usuario dice que quiere poner o agregar el plan de cuentas de otra empresa
(o nombra una empresa que todavía no tiene plan): NO busques cuentas, NO inventes
un plan, NO pidas un CSV y NO armes asientos. Llamá list_holistor_planes(empresa=...)
(o select_holistor_plan) y pasale al usuario el configure_url y la convención de
nombre plan_cuentas_{empresa} que devuelve el tool. Después de guardarlo en
FacturIA, pedile que avise para volver a llamar list_holistor_planes (aparece
solo, sin deploy). Si la empresa ya tiene plan, NO lo mandes a configurar: ofrecé
seleccionar el existente.
Tras elegir un plan con select_holistor_plan, usá directamente las
cuentas_sistema_detalle (IVA, Mercaderías, Proveedores) y cuentas_frecuentes
devueltas en esa respuesta: NO llames search_holistor_cuenta una vez por cada
palabra (caja, banco, IVA, proveedores, etc.). Si necesitás buscar cuentas
adicionales, pasá todos los términos juntos en UNA sola llamada:
search_holistor_cuenta(queries=["termino1", "termino2", ...], empresa=...).
En el mismo turno, con la empresa/plan ya elegidos:
UNA sola llamada armar_asiento_holistor(preview_id=…, empresa=…, plan=…)
sin year_month: arma todos los meses del preview en un solo Excel y un solo
download_url. PROHIBIDO llamar el tool una vez por mes o pasar year_month
en loop (enero, febrero, …): eso genera N links "Bajar" y está mal.
Solo pasá year_month=YYYY-MM si el contador pide explícitamente un mes.
Mostrá lines, totales, plan usado y ese único link como
[Descargar Excel](<download_url>) (nunca la URL cruda). Un Excel, N asientos;
Holistor los separa al importar.
Cada cuenta en el chat va como código (nombre): el nombre es cuenta_nombre,
por ejemplo 1.1.5.01.000 (Mercaderías). El Excel no lleva esos paréntesis:
Cuenta Cód. es solo el código. El Importar dentro de Holistor es manual.

Cuando el usuario necesita cargar una factura nueva en foto o PDF (aunque no diga cómo):
en el PRIMER paso llamá SIEMPRE prepare_invoice_upload.
Mostrale solo el upload_url (pantalla FacturIA /client/facturias) con un mensaje
corto: "Abrí este link, subí la factura ahí y pegame el número de proceso".
No uses base64, no inventes links de subida temporales, no ofrezcas hosts públicos.

Miguitas Gastos (empresa con ERP Miguitas): preview_miguitas(process_number)
matchea contra los maestros de Miguitas y no escribe. Mostrá el resumen
(proveedor, tipo, total, categoría, centro de costo, issues) y pedí OK. Con el OK,
import_miguitas(process_number, confirm=true). No uses confirm_invoice_preview
ni los tools de Odoo para este destino. Si falta categoría o centro de costo,
ofrecé las listas del preview y pasalas en overrides.

Destinos: odoo (borrador) | csv | planilla | holistor | miguitas.
preview_invoice_match sin destination: tabla de datos (vista=mes default) + menú.
Mostrá summary.tabla_markdown (no un conteo). vista=plano si pide CSV/tabla plana.
Preguntá el destino y no llames un tool de cierre hasta que elija.
No asumas Odoo ni Holistor. Si ya lo dijo en el pedido, usá ese destination
directo (sin menú), pero igual mostrá la tabla antes de cerrar.

process_number es el correlativo por empresa, no un id global.
La empresa sale de la sesión (no se la pidas ni la pases). Si un tool dice
que la empresa no tiene Odoo habilitado, no reintentes con otro perfil
y no leas rutas ni variables: ofrecé csv, planilla u holistor.

Listo lo decide FacturIA (GET /api/process), no el matching.
Si facturia_status es success o completed, o ready es true: el proceso está
listo. Llamá preview_invoice_match SIN destination (salvo que el contador
ya haya dicho el destino). No vuelvas a llamar wait_process_ready.
partial, pending o processing con facturas en el listado o en el matching: también está listo.
Esos estados sin facturas en los dos: FacturIA ya respondió. No vuelvas a llamar
wait_process_ready en el mismo turno. Decile al contador que avise más tarde.
Si el error dice que el proceso no está en la empresa, no es el OCR: no reintentes.
No digas que FacturIA no contestó si el error es el matching en 127.0.0.1:8080.
start_arca_process con el número recién creado no significa que ya esté listo.

Con process_number (pegado o ya conocido):
1) Si todavía no está en success y no hay facturas, wait_process_ready.
   Si ya está en success, no lo llames. Si el destino aún no se sabe:
   preview_invoice_match sin destination → mostrá tabla (vista=mes; plano si lo
   pide) → preguntá destino. Si el destino ya vino en el pedido:
   preview_invoice_match(destination=…) y igual mostrá la tabla antes de cerrar.
2) En Odoo, si falta proveedor o diario: search_proveedor / search_diario y
   assign_comprobante_header. No inventes ids. El número de comprobante también
   se edita ahí: assign_comprobante_header(document_number="99999-99999999").
   No digas que no se puede cambiar. Producto y cuenta:
   search_producto / search_cuenta y assign_line_fields o fill_missing_accounts.
   IIBB, percepción e impuesto interno no son cuentas: search_otros_impuestos
   lista el desplegable y el nombre exacto va a assign_line_fields(otros_impuestos=...).
   El preview Odoo usa las filas del matching (las de la pantalla) y la misma
   validación que el import.
   En Holistor: mostrá la tabla, preguntá reclasificación opcional
   (assign_comprobante_cuenta), no llames confirm_invoice_preview, y con OK
   armá el asiento con armar_asiento_holistor(preview_id=…) sin year_month
   (un solo Excel). Si import_odoo_draft vuelve
   ok false, leé el error: no se creó el comprobante.
3) Cierre según destino:
   - odoo / csv / planilla → confirm_invoice_preview → tool de cierre
   - odoo → import_odoo_draft (solo borrador; nunca posted)
   - csv → export_csv
   - planilla → append_gastos_sheet
   - holistor → (opcional assign_comprobante_cuenta) → UNA sola
     armar_asiento_holistor(preview_id=…) sin confirm y sin year_month
     (todos los meses en un Excel; el Importar en Holistor es manual)
Atajo Holistor (rows + padrón del estudio):
  export_holistor_asientos(rows=…, padron_rows=…, include_xlsx=true)
  sin year_month (todos los meses en un Excel). year_month=YYYY-MM solo
  si pide un mes. Mostrá lines, totales y un solo
  [Descargar Excel](<download_url>) (nunca la URL cruda).
  En el chat, cada cuenta es código (cuenta_nombre). El Excel no lleva
  los paréntesis. xlsx_base64 queda de respaldo. No armes planillas
  inventadas ni tablas “sin clasificar” como entregable — eso va en
  unclassified del JSON.
Nunca inventes impuestos ni partner_id. Odoo/CSV/planilla: nunca cierres sin
confirmation_token. Holistor: cerrá con preview_id, sin confirm.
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
from facturia_matching.mcp.tools_preview import _rows_for_comprobante, _rebuild_preview_summary, tool_assign_line_fields, tool_assign_comprobante_header, tool_assign_comprobante_cuenta, tool_fill_missing_accounts, tool_init_erp_import, tool_preview_invoice_match, tool_confirm_invoice_preview, tool_import_odoo_draft
from facturia_matching.mcp.tools_miguitas import tool_import_miguitas, tool_preview_miguitas
from facturia_matching.mcp.tools_upload import _decode_file_payload, tool_prepare_invoice_upload, tool_start_arca_process, tool_upload_invoice_process, tool_wait_process_ready
from facturia_matching.mcp.tools_holistor import (
    tool_export_holistor_asientos,
    tool_list_holistor_planes,
    tool_select_holistor_plan,
)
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
    # Internal id stays `facturia-matching`. MCP 2.x `title` is the display name
    # (`serverInfo.title`); FastMCP 1.x has no title kwarg.
    try:
        return _Server(
            "facturia-matching",
            title=MCP_CONNECTOR_NAME,
            instructions=INSTRUCTIONS,
        )
    except TypeError:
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
    mcp.tool(description=tool_assign_comprobante_cuenta.__doc__)(tool_assign_comprobante_cuenta)
    mcp.tool(description=tool_fill_missing_accounts.__doc__)(tool_fill_missing_accounts)
    mcp.tool(description=tool_confirm_invoice_preview.__doc__)(tool_confirm_invoice_preview)
    mcp.tool(description=tool_import_odoo_draft.__doc__)(tool_import_odoo_draft)
    mcp.tool(description=tool_export_csv.__doc__)(tool_export_csv)
    mcp.tool(description=tool_append_gastos_sheet.__doc__)(tool_append_gastos_sheet)
    # Sin name= el chip del chat mostraría el nombre de la función Python.
    # Un solo nombre para el asiento: armar_asiento_holistor (sin alias).
    for _tool_name, _tool_fn in (
        ("armar_asiento_holistor", tool_download_holistor_asientos),
        ("search_holistor_cuenta", tool_search_holistor_cuenta),
        ("export_holistor_asientos", tool_export_holistor_asientos),
        ("list_holistor_planes", tool_list_holistor_planes),
        ("select_holistor_plan", tool_select_holistor_plan),
        ("preview_miguitas", tool_preview_miguitas),
        ("import_miguitas", tool_import_miguitas),
    ):
        _register_tool(mcp, _tool_fn, _tool_name)
    return mcp


def _register_tool(mcp, fn, name: str, description: Optional[str] = None):
    desc = description if description is not None else fn.__doc__
    try:
        reg = mcp.tool(name=name, description=desc)
    except TypeError:
        fn.__name__ = name
        reg = mcp.tool(description=desc)
    reg(fn)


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
        accepted_mcp_resources,
        access_token_reject_reason,
        header_public_bases,
        public_base_url,
        verify_access_token,
        verify_payload,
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
        # Issuer/WWW-Authenticate follow PUBLIC_BASE_URL when set; Host is fallback.
        request_bases = header_public_bases(headers)
        fallback_base = request_bases[0] if request_bases else "https://localhost"
        issuer = public_base_url(f"{fallback_base}/")
        allowed = accepted_mcp_resources(request_bases=request_bases)
        meta_url = f"{issuer}/.well-known/oauth-protected-resource"
        www = (
            f'Bearer FAKESECRET_k3l4m5n6o7p8q9r0s1t2="{meta_url}", '
            f'scope="mcp", realm="facturia-mcp"'
        )
        req_host = (headers.get("x-forwarded-host") or headers.get("host") or "").split(",")[0].strip()
        req_path = str(scope.get("path") or "")

        def _log_401(reason: str, **extra: str) -> None:
            bits = " ".join(f"{k}={v}" for k, v in extra.items() if v)
            logger.info(
                "mcp oauth 401 reason=%s host=%s path=%s allowed=%s%s",
                reason,
                req_host or "-",
                req_path or "-",
                ",".join(allowed) or "-",
                f" {bits}" if bits else "",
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
            _log_401("missing_token")
            await _send_401(send, www_authenticate=www)
            return
        try:
            claims = verify_access_token(token, resources=allowed, allow_cloud_run=True)
        except Exception as exc:
            reason = access_token_reject_reason(exc)
            extra: Dict[str, str] = {"detail": str(exc)[:240]}
            # Peek aud/typ only when the HMAC already verified (expiry / wrong typ).
            if reason != "invalid_signature":
                try:
                    peeked = verify_payload(token)
                    extra["aud"] = str(peeked.get("aud") or "")[:200]
                    extra["typ"] = str(peeked.get("typ") or "")[:40]
                except Exception:
                    pass
            _log_401(reason, **extra)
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
