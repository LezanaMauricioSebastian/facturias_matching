"""FastAPI application entrypoint."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from facturia_matching.api.routes import router
from facturia_matching.api.staging_redirect import staging_redirect
from facturia_matching.infra.paths import CSS_DIR, HTML_DIR, JS_DIR
from facturia_matching.infra.settings import check_settings, mcp_settings
from facturia_matching.mcp.holistor_download import router as holistor_download_router

logger = logging.getLogger(__name__)

for _issue in check_settings():
    logger.warning("config: %s", _issue)

_mcp_http = mcp_settings().http
_mcp_asgi: Any = None
_mcp_session_manager: Any = None

try:
    from facturia_matching.mcp.oauth_as import oauth_enabled as _oauth_enabled_fn
except Exception:  # pragma: no cover

    def _oauth_enabled_fn() -> bool:
        return False


_mcp_oauth = _mcp_http and _oauth_enabled_fn()

if _mcp_http:
    try:
        from facturia_matching.mcp.server import prepare_remote_mcp

        # Sub-app at path "/" → public URL https://host/mcp/ (and /mcp via rewrite)
        _mcp_asgi, _mcp_session_manager = prepare_remote_mcp(path="/")
        logger.info("MCP Streamable HTTP prepared for mount at /mcp (oauth=%s)", _mcp_oauth)
    except SystemExit as exc:
        logger.warning("FACTURIA_MCP_HTTP=1 but MCP unavailable: %s", exc)
    except Exception as exc:  # pragma: no cover
        logger.warning("FACTURIA_MCP_HTTP=1 but MCP failed to prepare: %s", exc)


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # MCP SDK requires session_manager.run() for the Streamable HTTP task group.
    if _mcp_session_manager is not None:
        async with _mcp_session_manager.run():
            yield
    else:
        yield


class RevalidatedStaticFiles(StaticFiles):
    """El navegador guarda la copia pero la revalida siempre (ETag → 304).

    Tras un deploy no quedan módulos ES viejos, y sin cambios no se vuelven a bajar.
    """

    async def get_response(self, path: str, scope: Any) -> Any:
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


app = FastAPI(title="FacturIA matching UI", lifespan=_lifespan, redirect_slashes=False)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

if HTML_DIR.is_dir():
    app.mount("/static", RevalidatedStaticFiles(directory=str(HTML_DIR)), name="static")

if CSS_DIR.is_dir():
    app.mount("/css", RevalidatedStaticFiles(directory=str(CSS_DIR)), name="css")

if JS_DIR.is_dir():
    app.mount("/js", RevalidatedStaticFiles(directory=str(JS_DIR)), name="js")

app.include_router(router)
app.include_router(holistor_download_router)

_FACTURIA_MARK = HTML_DIR / "facturia-mark.png"


@app.get("/favicon.ico", include_in_schema=False)
@app.get("/favicon.png", include_in_schema=False)
def facturia_mark():
    """Ícono del login de FacturIA. Claude lo usa como logo del conector."""
    return FileResponse(_FACTURIA_MARK, media_type="image/png")

if _mcp_oauth:
    from facturia_matching.mcp.oauth_routes import router as oauth_router

    app.include_router(oauth_router)

if _mcp_http:
    # Browser one-shot upload (signed link from prepare_invoice_upload tool)
    try:
        from facturia_matching.mcp.upload_routes import router as upload_router

        app.include_router(upload_router)
    except Exception as exc:  # pragma: no cover
        logger.warning("MCP upload routes unavailable: %s", exc)

if _mcp_asgi is not None:
    app.mount("/mcp", _mcp_asgi, name="facturia_mcp")


@app.middleware("http")
async def redirect_staging_embed(request: Request, call_next):
    """FacturIA staging abre este servicio (prod): se manda a odoo-dev."""
    return staging_redirect(request) or await call_next(request)


@app.middleware("http")
async def rewrite_mcp_path(request: Request, call_next):
    """Claude hits /mcp (no slash); Starlette mount only serves /mcp/ → rewrite."""
    if request.scope.get("path") == "/mcp":
        request.scope["path"] = "/mcp/"
    return await call_next(request)


def _request_issuer(request: Request) -> str:
    from facturia_matching.mcp.oauth_as import public_base_url

    return public_base_url(str(request.base_url))


@app.get("/.well-known/oauth-protected-resource")
@app.get("/.well-known/oauth-protected-resource/mcp")
@app.get("/.well-known/oauth-protected-resource/mcp/")
async def oauth_protected_resource_metadata(request: Request):
    if _mcp_oauth:
        from facturia_matching.mcp.oauth_as import protected_resource_metadata

        return JSONResponse(protected_resource_metadata(_request_issuer(request)))
    # Authless MCP: tell Claude there is no authorization server (no login).
    from facturia_matching.mcp.oauth_as import authless_protected_resource_metadata

    return JSONResponse(authless_protected_resource_metadata(str(request.base_url)))


@app.get("/.well-known/oauth-authorization-server")
@app.get("/.well-known/oauth-authorization-server/")
async def oauth_authorization_server_metadata(request: Request):
    if _mcp_oauth:
        from facturia_matching.mcp.oauth_as import authorization_server_metadata

        return JSONResponse(authorization_server_metadata(_request_issuer(request)))
    return JSONResponse(
        {"error": "not_supported", "message": "No OAuth on this MCP (authless)"},
        status_code=404,
    )
