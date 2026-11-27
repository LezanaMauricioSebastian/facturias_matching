"""FastAPI routes: OAuth discovery helpers live in main; authorize/token/register here."""

from __future__ import annotations

import base64
import html
import json
import logging
from typing import Any, Dict
from urllib.parse import urlparse

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from facturia_matching.mcp import oauth_as as oa

logger = logging.getLogger(__name__)

router = APIRouter(tags=["mcp-oauth"])

_OAUTH_PARAM_KEYS = (
    "response_type",
    "client_id",
    "redirect_uri",
    "scope",
    "state",
    "code_challenge",
    "code_challenge_method",
    "resource",
)


def _issuer(request: Request) -> str:
    return oa.public_base_url(str(request.base_url))


def _google_login_bits(firebase: Dict[str, str]) -> tuple:
    if not firebase:
        return "", ""
    cfg_json = json.dumps(firebase, ensure_ascii=True).replace("<", "\\u003c")
    block = """
    <button type="button" class="google" id="google-btn">
      <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
        <path fill="#4285F4" d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z"/>
        <path fill="#34A853" d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z"/>
        <path fill="#FBBC05" d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z"/>
        <path fill="#EA4335" d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z"/>
      </svg>
      Ingresar con Google
    </button>
    <p class="err" id="google-client-err" hidden></p>
    <div class="or">o</div>
"""
    script = """
  <script type="module">
    import { initializeApp } from "https://www.gstatic.com/firebasejs/11.6.0/firebase-app.js";
    import { getAuth, GoogleAuthProvider, signInWithPopup } from "https://www.gstatic.com/firebasejs/11.6.0/firebase-auth.js";
    var cfg = __FIREBASE_CONFIG__;
    var auth = getAuth(initializeApp(cfg));
    var btn = document.getElementById("google-btn");
    var box = document.getElementById("google-client-err");
    btn.addEventListener("click", async function () {
      btn.disabled = true;
      box.hidden = true;
      try {
        var result = await signInWithPopup(auth, new GoogleAuthProvider());
        var idToken = await result.user.getIdToken();
        document.getElementById("id-token").value = idToken;
        document.getElementById("username").required = false;
        document.getElementById("password").required = false;
        document.getElementById("login-form").submit();
      } catch (err) {
        btn.disabled = false;
        var code = (err && err.code) || "";
        if (code === "auth/popup-closed-by-user" || code === "auth/cancelled-popup-request") return;
        var msg = "No se pudo iniciar sesión con Google.";
        if (code === "auth/unauthorized-domain") {
          msg = "Este sitio no está autorizado en Firebase. Hay que agregar el dominio del conector.";
        } else if (code === "auth/popup-blocked") {
          msg = "El navegador bloqueó la ventana de Google. Permití popups e intentá de nuevo.";
        }
        box.hidden = false;
        box.textContent = msg;
      }
    });
  </script>
""".replace("__FIREBASE_CONFIG__", cfg_json)
    return block, script


def _login_page(
    *,
    error: str = "",
    client_label: str = "Claude",
    username: str = "",
    hidden: Dict[str, str],
) -> HTMLResponse:
    del client_label
    err_html = f'<p class="err">{html.escape(error)}</p>' if error else ""
    fields = "\n".join(
        f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(v)}" />'
        for k, v in hidden.items()
        if v and k not in ("username", "password", "remember", "id_token")
    )
    google_block, google_script = _google_login_bits(oa.firebase_web_config())
    body = f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>Iniciar sesión — FacturIA</title>
  <style>
    :root {{ color-scheme: light; --ink:#243044; --muted:#6b7280; --line:#e5e7eb; --bg:#f4f5f7; --card:#fff; --accent:#0d6efd; --err:#9b1c1c; }}
    * {{ box-sizing: border-box; }}
    body {{ margin:0; min-height:100vh; font-family: system-ui, "Segoe UI", sans-serif; background:var(--bg); color:var(--ink); display:flex; align-items:center; justify-content:center; padding:24px; }}
    main {{ width:100%; max-width:400px; background:var(--card); border:1px solid var(--line); border-radius:8px; padding:28px 28px 24px; box-shadow:0 1px 2px rgba(16,24,40,.04); }}
    h1 {{ margin:0 0 18px; font-size:1.05rem; font-weight:600; }}
    .err {{ background:#fde8e8; color:var(--err); border:1px solid #f3c1c1; border-radius:6px; padding:10px 12px; margin:0 0 14px; font-size:.9rem; }}
    .google {{ width:100%; display:flex; align-items:center; justify-content:center; gap:10px; padding:11px 14px; border:1px solid #d0d5dd; border-radius:6px; background:#fff; color:var(--ink); font-weight:600; font-size:1rem; cursor:pointer; }}
    .google:disabled {{ opacity:.6; cursor:wait; }}
    .or {{ display:flex; align-items:center; gap:10px; margin:14px 0; color:var(--muted); font-size:.9rem; }}
    .or::before, .or::after {{ content:""; flex:1; height:1px; background:var(--line); }}
    .field {{ margin:0 0 12px; }}
    input[type=text], input[type=password] {{ width:100%; padding:11px 12px; border:1px solid #d0d5dd; border-radius:6px; font-size:1rem; }}
    .pw {{ display:flex; }}
    .pw input {{ border-radius:6px 0 0 6px; }}
    .pw button {{ border:1px solid #d0d5dd; border-left:0; border-radius:0 6px 6px 0; background:#6c757d; color:#fff; padding:0 14px; font-size:.9rem; cursor:pointer; }}
    .remember {{ display:flex; align-items:center; gap:8px; margin:4px 0 16px; font-size:.95rem; color:var(--ink); }}
    .remember input {{ width:16px; height:16px; }}
    button[type=submit] {{ width:100%; padding:11px 14px; border:0; border-radius:6px; background:var(--accent); color:#fff; font-weight:600; font-size:1rem; cursor:pointer; }}
    button[type=submit]:hover {{ filter:brightness(1.05); }}
  </style>
</head>
<body>
  <main>
    <h1>Iniciar sesión</h1>
    {err_html}
    <form id="login-form" method="post" action="/oauth/authorize" autocomplete="username">
      {fields}
      <input type="hidden" id="id-token" name="id_token" value="" />
      {google_block}
      <div class="field">
        <input id="username" name="username" type="text" required autocomplete="username" placeholder="Nombre de usuario" value="{html.escape(username)}" autofocus />
      </div>
      <div class="field pw">
        <input id="password" name="password" type="password" required autocomplete="current-password" placeholder="Contraseña" />
        <button type="button" id="toggle-pw">Mostrar</button>
      </div>
      <label class="remember"><input type="checkbox" name="remember" value="1" /> Recordarme</label>
      <button type="submit">Iniciar sesión</button>
    </form>
  </main>
  <script>
    document.getElementById("toggle-pw").addEventListener("click", function () {{
      var input = document.getElementById("password");
      var show = input.type === "password";
      input.type = show ? "text" : "password";
      this.textContent = show ? "Ocultar" : "Mostrar";
    }});
  </script>
  {google_script}
</body>
</html>"""
    return HTMLResponse(body)


def _json_oauth_error(error: str, description: str, status: int = 400) -> JSONResponse:
    return JSONResponse(
        {"error": error, "error_description": description},
        status_code=status,
        headers={"Cache-Control": "no-store"},
    )


async def _collect_params(request: Request) -> Dict[str, str]:
    out: Dict[str, str] = {k: str(v) for k, v in request.query_params.items()}
    if request.method == "POST":
        try:
            form = await request.form()
            for k, v in form.items():
                out[str(k)] = "" if v is None else str(v)
        except Exception:
            pass
    return out


@router.post("/oauth/register")
async def oauth_register(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    redirect_uris = body.get("redirect_uris") or []
    if not isinstance(redirect_uris, list) or not redirect_uris:
        return _json_oauth_error("invalid_client_metadata", "redirect_uris requerido")
    uris = [str(u).strip() for u in redirect_uris if str(u).strip()]
    if not uris:
        return _json_oauth_error("invalid_client_metadata", "redirect_uris vacío")
    auth_method = str(body.get("token_endpoint_auth_method") or "none")
    client = oa.mint_dcr_client(
        redirect_uris=uris,
        client_name=str(body.get("client_name") or ""),
        token_endpoint_auth_method=auth_method,
    )
    return JSONResponse(client, status_code=201, headers={"Cache-Control": "no-store"})


@router.api_route("/oauth/authorize", methods=["GET", "POST"])
async def oauth_authorize(request: Request):
    params = await _collect_params(request)
    response_type_v = (params.get("response_type") or "code").strip()
    client_id_v = (params.get("client_id") or "").strip()
    redirect_uri_v = (params.get("redirect_uri") or "").strip()
    scope_v = (params.get("scope") or oa.SCOPE_MCP).strip()
    state_v = (params.get("state") or "").strip()
    challenge_v = (params.get("code_challenge") or "").strip()
    method_v = (params.get("code_challenge_method") or "S256").strip().upper()
    resource_v = (params.get("resource") or "").strip() or oa.canonical_mcp_resource(_issuer(request))
    user_v = (params.get("username") or "").strip()
    pass_v = params.get("password") or ""
    id_token_v = (params.get("id_token") or "").strip()

    hidden = {k: (params.get(k) or "") for k in _OAUTH_PARAM_KEYS}
    hidden["response_type"] = response_type_v
    hidden["scope"] = scope_v
    hidden["code_challenge_method"] = method_v
    hidden["resource"] = resource_v

    if response_type_v != "code":
        return HTMLResponse("response_type debe ser code", status_code=400)
    if not client_id_v or not redirect_uri_v or not challenge_v:
        return HTMLResponse("Faltan client_id, redirect_uri o code_challenge", status_code=400)
    if method_v != "S256":
        return HTMLResponse("Solo PKCE S256", status_code=400)

    try:
        client = oa.resolve_oauth_client(client_id_v)
    except Exception as exc:
        logger.info("oauth authorize client resolve failed: %s", exc)
        return HTMLResponse(f"client_id inválido: {html.escape(str(exc))}", status_code=400)

    if not oa.redirect_uri_allowed(redirect_uri_v, list(client.get("redirect_uris") or [])):
        return HTMLResponse("redirect_uri no registrado para este cliente", status_code=400)

    client_label = str(client.get("client_name") or "")
    if client_id_v.startswith("https://"):
        client_label = client_label or (urlparse(client_id_v).hostname or "cliente")
    else:
        client_label = client_label or "Claude"

    if request.method == "GET" or (not user_v and not id_token_v):
        return _login_page(client_label=client_label, hidden=hidden)

    if id_token_v:
        login = oa.verify_facturia_google(id_token_v)
    else:
        remember = str(params.get("remember") or "").strip().lower() in ("1", "on", "true")
        login = oa.verify_facturia_credentials(user_v, pass_v, remember=remember)
    if not login.ok:
        return _login_page(
            error=login.error or "Login fallido",
            client_label=client_label,
            username=user_v,
            hidden=hidden,
        )

    code = oa.mint_auth_code(
        client_id=client_id_v,
        redirect_uri=redirect_uri_v,
        code_challenge=challenge_v,
        code_challenge_method=method_v,
        resource=resource_v,
        username=login.username,
        scope=scope_v,
        session_cookie=login.session_cookie,
    )
    redir_params = {"code": code}
    if state_v:
        redir_params["state"] = state_v
    return RedirectResponse(oa.append_query(redirect_uri_v, redir_params), status_code=302)


@router.post("/oauth/token")
async def oauth_token(request: Request):
    content_type = (request.headers.get("content-type") or "").lower()
    form: Dict[str, str] = {}
    if "application/json" in content_type:
        try:
            raw = await request.json()
            if isinstance(raw, dict):
                form = {str(k): "" if v is None else str(v) for k, v in raw.items()}
        except Exception:
            form = {}
    else:
        try:
            raw_form = await request.form()
            form = {str(k): "" if v is None else str(v) for k, v in raw_form.items()}
        except Exception:
            form = {}

    # Optional HTTP Basic client auth
    client_id = form.get("client_id") or ""
    client_secret = form.get("client_secret") or ""
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("basic "):
        try:
            decoded = base64.b64decode(auth.split(" ", 1)[1]).decode("utf-8")
            basic_id, _, basic_secret = decoded.partition(":")
            client_id = client_id or basic_id
            client_secret = client_secret or basic_secret
        except Exception:
            pass

    grant = (form.get("grant_type") or "").strip()
    if grant == "authorization_code":
        code = form.get("code") or ""
        redirect_uri = form.get("redirect_uri") or ""
        verifier = form.get("code_verifier") or ""
        if not client_id or not code or not redirect_uri or not verifier:
            return _json_oauth_error("invalid_request", "code, client_id, redirect_uri y code_verifier requeridos")
        try:
            oa.resolve_oauth_client(client_id)
            claims = oa.consume_auth_code(
                code, client_id=client_id, redirect_uri=redirect_uri, code_verifier=verifier
            )
        except Exception as exc:
            logger.info("token exchange failed: %s", exc)
            return _json_oauth_error("invalid_grant", str(exc))

        resource = str(claims.get("resource") or oa.canonical_mcp_resource(_issuer(request)))
        scope = str(claims.get("scope") or oa.SCOPE_MCP)
        username = str(claims.get("username") or "")
        sid = str(claims.get("sid") or "")
        access, expires = oa.mint_access_token(
            username=username, resource=resource, scope=scope, client_id=client_id, session_cookie=sid
        )
        body: Dict[str, Any] = {
            "access_token": access,
            "token_type": "Bearer",
            "expires_in": expires,
            "scope": scope,
        }
        if oa.SCOPE_OFFLINE in scope.split():
            body["refresh_token"] = oa.mint_refresh_token(
                username=username, resource=resource, scope=scope, client_id=client_id, session_cookie=sid
            )
        else:
            # Always issue refresh for Claude reconnects (harmless if unused).
            body["refresh_token"] = oa.mint_refresh_token(
                username=username, resource=resource, scope=scope, client_id=client_id, session_cookie=sid
            )
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    if grant == "refresh_token":
        refresh = form.get("refresh_token") or ""
        if not client_id or not refresh:
            return _json_oauth_error("invalid_request", "refresh_token y client_id requeridos")
        try:
            oa.resolve_oauth_client(client_id)
            claims = oa.verify_refresh_token(refresh, client_id=client_id)
        except Exception as exc:
            return _json_oauth_error("invalid_grant", str(exc))
        resource = str(claims.get("aud") or oa.canonical_mcp_resource(_issuer(request)))
        scope = str(claims.get("scope") or oa.SCOPE_MCP)
        username = str(claims.get("sub") or "")
        sid = str(claims.get("sid") or "")
        access, expires = oa.mint_access_token(
            username=username, resource=resource, scope=scope, client_id=client_id, session_cookie=sid
        )
        new_refresh = oa.mint_refresh_token(
            username=username, resource=resource, scope=scope, client_id=client_id, session_cookie=sid
        )
        return JSONResponse(
            {
                "access_token": access,
                "token_type": "Bearer",
                "expires_in": expires,
                "scope": scope,
                "refresh_token": new_refresh,
            },
            headers={"Cache-Control": "no-store"},
        )

    return _json_oauth_error("unsupported_grant_type", f"grant_type no soportado: {grant}")
