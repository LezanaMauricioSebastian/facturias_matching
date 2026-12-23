"""OAuth 2.1 Authorization Server for remote MCP (Claude / ChatGPT).

FacturIA no expone OAuth/OIDC; este AS vive en matching-ui. La sesión sigue
siendo la cookie ``ci_session`` de CodeIgniter: usuario/contraseña contra
``POST /login``, o el ``idToken`` de Firebase contra
``POST /api/auth/googlePostLogin`` (el mismo botón del login de FacturIA).

Tokens y auth codes son firmados (HMAC) para sobrevivir instancias Cloud Run
sin store compartido. DCR client_id también va firmado.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import requests

from facturia_matching.facturia.erp_import_webhook import resolve_facturia_base_url

logger = logging.getLogger(__name__)

SCOPE_MCP = "mcp"
SCOPE_OFFLINE = "offline_access"
# RFC 9728 `resource_name` / MCP `serverInfo.title`. Claude may still autofill
# the connector from the host (facturia.sudata.co → "Sudata MCP").
MCP_CONNECTOR_NAME = "FacturIA MCP"
# 12 h. ChatGPT y Claude a veces no usan el refresh y vuelven a pedir login
# cuando vence el access. El refresh sigue en 30 días para los que sí lo usan.
DEFAULT_ACCESS_TTL = 12 * 3600
DEFAULT_REFRESH_TTL = 30 * 24 * 3600
DEFAULT_CODE_TTL = 300
DEFAULT_CLIENT_TTL = 365 * 24 * 3600

_CLAUDE_WEB_REDIRECT = "https://claude.ai/api/mcp/auth_callback"

# Cliente web público del login de FacturIA (resources/firebase/config.js).
# No es un secreto: Firebase lo restringe por dominio autorizado.
_FIREBASE_DEFAULTS = {
    "apiKey": "AIzaSyA3YbYoee61wyZH2pIGx4WYxZyMwkk5fdQ",
    "authDomain": "facturias.firebaseapp.com",
    "projectId": "facturias",
    "appId": "1:32014849281:web:7f4928c23da0d72c427700",
}
_FIREBASE_OFF = {"off", "0", "false", "none", "no"}


def oauth_enabled() -> bool:
    return (os.environ.get("FACTURIA_MCP_OAUTH") or "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def oauth_secret() -> str:
    secret = (
        (os.environ.get("FACTURIA_MCP_OAUTH_SECRET") or "").strip()
        or (os.environ.get("FACTURIA_MCP_SECRET") or "").strip()
    )
    if not secret:
        # Dev fallback; production deploy always sets FACTURIA_MCP_SECRET.
        secret = "dev-insecure-mcp-oauth-secret"
        logger.warning("FACTURIA_MCP_OAUTH_SECRET/FACTURIA_MCP_SECRET unset; using insecure default")
    return secret


def _normalize_base(url: str) -> str:
    return str(url or "").strip().rstrip("/")


def configured_public_bases() -> List[str]:
    """Explicit public bases. ``PUBLIC_BASE_URL`` wins over the legacy alias."""
    out: List[str] = []
    for name in ("PUBLIC_BASE_URL", "FACTURIA_MCP_PUBLIC_URL"):
        val = _normalize_base(os.environ.get(name) or "")
        if val and val not in out:
            out.append(val)
    return out


def public_base_url(request_base: str) -> str:
    """Prefer explicit public URL (proxy / Cloud Run); else request base_url."""
    configured = configured_public_bases()
    if configured:
        return configured[0]
    return _normalize_base(request_base)


def canonical_mcp_resource(base: str) -> str:
    """RFC 8707-ish canonical MCP URL (no trailing slash) — Claude's preferred form."""
    return f"{_normalize_base(base)}/mcp"


def header_public_bases(headers: Dict[str, str]) -> List[str]:
    """Bases derived from the incoming request (Cloud Run Host and proxy headers)."""
    proto = (headers.get("x-forwarded-proto") or "https").split(",")[0].strip() or "https"
    out: List[str] = []
    for raw in (headers.get("x-forwarded-host"), headers.get("host")):
        host = (raw or "").split(",")[0].strip()
        if not host:
            continue
        base = _normalize_base(f"{proto}://{host}")
        if base not in out:
            out.append(base)
    return out


def accepted_mcp_resources(*, request_bases: Optional[List[str]] = None) -> List[str]:
    """Audiences accepted on POST /mcp: public URL(s) plus the request host(s)."""
    bases: List[str] = []
    for base in configured_public_bases() + list(request_bases or []):
        norm = _normalize_base(base)
        if norm and norm not in bases:
            bases.append(norm)
    return [canonical_mcp_resource(base) for base in bases]


def _resource_key(url: str) -> str:
    return _normalize_base(url)


def is_cloud_run_mcp_resource(url: str) -> bool:
    """True for this service's direct Cloud Run MCP URLs (both hostname formats)."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").rstrip("/") or "/"
    return parsed.scheme == "https" and host.endswith(".run.app") and path == "/mcp"


def audience_allowed(aud: str, allowed: List[str], *, allow_cloud_run: bool = False) -> bool:
    got = _resource_key(aud)
    if not got:
        return False
    for want in allowed:
        if got == _resource_key(want):
            return True
    return bool(allow_cloud_run and is_cloud_run_mcp_resource(got))


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def sign_payload(payload: Dict[str, Any], *, secret: Optional[str] = None) -> str:
    body = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    dig = hmac.new((secret or oauth_secret()).encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64url_encode(dig)}"


def verify_payload(token: str, *, secret: Optional[str] = None, max_age: Optional[int] = None) -> Dict[str, Any]:
    if not token or "." not in token:
        raise ValueError("token inválido")
    body, sig = token.rsplit(".", 1)
    expected = hmac.new(
        (secret or oauth_secret()).encode("utf-8"), body.encode("ascii"), hashlib.sha256
    ).digest()
    if not hmac.compare_digest(_b64url_encode(expected), sig):
        raise ValueError("firma inválida")
    try:
        payload = json.loads(_b64url_decode(body).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("payload inválido") from exc
    if not isinstance(payload, dict):
        raise ValueError("payload inválido")
    exp = payload.get("exp")
    if exp is not None and int(exp) < int(time.time()):
        raise ValueError("token expirado")
    iat = payload.get("iat")
    if max_age is not None and iat is not None and int(time.time()) - int(iat) > max_age:
        raise ValueError("token demasiado viejo")
    return payload


def pkce_challenge_s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return _b64url_encode(digest)


def verify_pkce(verifier: str, challenge: str, method: str = "S256") -> bool:
    if (method or "S256").upper() != "S256":
        return False
    if not verifier or not challenge:
        return False
    if len(verifier) < 43 or len(verifier) > 128:
        return False
    return hmac.compare_digest(pkce_challenge_s256(verifier), challenge)


def _is_loopback_redirect(uri: str) -> bool:
    try:
        parsed = urlparse(uri)
    except ValueError:
        return False
    if parsed.scheme != "http":
        return False
    host = (parsed.hostname or "").lower()
    if host not in ("localhost", "127.0.0.1", "::1"):
        return False
    path = parsed.path or ""
    return path == "/callback" or path.endswith("/callback")


def redirect_uri_allowed(uri: str, allowed: List[str]) -> bool:
    if not uri:
        return False
    if uri in allowed:
        return True
    if _is_loopback_redirect(uri):
        for candidate in allowed:
            if _is_loopback_redirect(candidate):
                # Port-agnostic match (Claude Code).
                a, b = urlparse(uri), urlparse(candidate)
                if (a.hostname or "").lower() == (b.hostname or "").lower() and (a.path or "") == (b.path or ""):
                    return True
                # Also allow any loopback /callback if client registered any loopback.
                return True
    return False


@dataclass
class FacturiaLoginResult:
    ok: bool
    username: str = ""
    session_cookie: str = ""
    error: str = ""


_CSRF_RE = re.compile(r'name=["\']csrf_test_name["\']\s+value=["\']([^"\']+)["\']', re.I)


def _path_is_login(url: str) -> bool:
    try:
        path = (urlparse(url).path or "").rstrip("/")
    except ValueError:
        return True
    return path.endswith("/login") or path == "login"


def verify_facturia_credentials(
    username: str,
    password: str,
    *,
    remember: bool = False,
    base_url: Optional[str] = None,
    timeout: float = 20.0,
) -> FacturiaLoginResult:
    """POST al login de sesión FacturIA; éxito = redirect fuera de /login."""
    user = (username or "").strip()
    if not user or not password:
        return FacturiaLoginResult(ok=False, error="Usuario y contraseña requeridos")
    base = (base_url or resolve_facturia_base_url()).rstrip("/")
    session = requests.Session()
    try:
        get_resp = session.get(f"{base}/login", timeout=timeout)
        get_resp.raise_for_status()
        csrf_match = _CSRF_RE.search(get_resp.text or "")
        if not csrf_match:
            return FacturiaLoginResult(ok=False, error="No se pudo obtener CSRF de FacturIA")
        csrf = csrf_match.group(1)
        post_resp = session.post(
            f"{base}/login",
            data={
                "csrf_test_name": csrf,
                "username": user,
                "password": password,
                "remember": "1" if remember else "0",
            },
            timeout=timeout,
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        logger.warning("FacturIA login request failed: %s", exc)
        return FacturiaLoginResult(ok=False, error=f"Error contactando FacturIA: {exc}")

    loc = post_resp.headers.get("Location") or ""
    if post_resp.status_code in (301, 302, 303, 307, 308):
        if _path_is_login(loc if "://" in loc else f"{base}{loc}"):
            return FacturiaLoginResult(ok=False, error="Usuario o contraseña incorrectos")
        cookie = session.cookies.get("ci_session") or ""
        return FacturiaLoginResult(ok=True, username=user, session_cookie=cookie)

    # Algunos deploys pueden devolver 200 con form de error.
    body = (post_resp.text or "").lower()
    if "login" in (urlparse(str(post_resp.url)).path or "").lower() or "password" in body:
        return FacturiaLoginResult(ok=False, error="Usuario o contraseña incorrectos")
    cookie = session.cookies.get("ci_session") or ""
    return FacturiaLoginResult(ok=True, username=user, session_cookie=cookie)


def firebase_web_config() -> Dict[str, str]:
    """Config del botón Google. Vacío si está apagado (``FACTURIA_FIREBASE_API_KEY=off``)."""
    spec = (
        ("apiKey", "FACTURIA_FIREBASE_API_KEY"),
        ("authDomain", "FACTURIA_FIREBASE_AUTH_DOMAIN"),
        ("projectId", "FACTURIA_FIREBASE_PROJECT_ID"),
        ("appId", "FACTURIA_FIREBASE_APP_ID"),
    )
    out: Dict[str, str] = {}
    for key, env_name in spec:
        raw = os.environ.get(env_name)
        if raw is None or not str(raw).strip():
            val = _FIREBASE_DEFAULTS[key]
        else:
            val = str(raw).strip()
        if val.lower() in _FIREBASE_OFF:
            return {}
        out[key] = val
    if not (out.get("apiKey") and out.get("authDomain") and out.get("projectId")):
        return {}
    return out


def _firebase_email(id_token: str) -> str:
    """Email del idToken. FacturIA ya verificó la firma; acá solo rotulamos la sesión."""
    parts = (id_token or "").split(".")
    if len(parts) < 2:
        return ""
    seg = parts[1]
    pad = "=" * (-len(seg) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(seg + pad))
    except (ValueError, json.JSONDecodeError):
        return ""
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("email") or "").strip()


def verify_facturia_google(
    id_token: str,
    *,
    base_url: Optional[str] = None,
    timeout: float = 20.0,
) -> FacturiaLoginResult:
    """POST del idToken de Firebase a FacturIA. Éxito = LOGIN_SUCCESS + ci_session."""
    token = (id_token or "").strip()
    if not token or token.count(".") != 2 or len(token) > 8192:
        return FacturiaLoginResult(ok=False, error="Token de Google inválido")
    base = (base_url or resolve_facturia_base_url()).rstrip("/")
    session = requests.Session()
    try:
        post_resp = session.post(
            f"{base}/api/auth/googlePostLogin",
            json={"idToken": token},
            timeout=timeout,
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        logger.warning("FacturIA google login request failed: %s", exc)
        return FacturiaLoginResult(ok=False, error=f"Error contactando FacturIA: {exc}")

    try:
        payload = post_resp.json()
    except ValueError:
        return FacturiaLoginResult(ok=False, error="Respuesta inválida de FacturIA")
    if not isinstance(payload, dict):
        return FacturiaLoginResult(ok=False, error="Respuesta inválida de FacturIA")

    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    action = str(data.get("action") or "")
    if post_resp.status_code != 200 or not payload.get("status"):
        message = str(payload.get("message") or "").strip()
        return FacturiaLoginResult(
            ok=False, error=message or "No se pudo iniciar sesión con Google"
        )
    if action == "REGISTER_REQUIRED":
        return FacturiaLoginResult(
            ok=False,
            error="No hay una cuenta de FacturIA con ese Google. Registrate en FacturIA e intentá de nuevo.",
        )
    if action == "ACTIVATION_REQUIRED":
        return FacturiaLoginResult(
            ok=False,
            error="Falta validar el correo en FacturIA antes de conectar.",
        )
    if action != "LOGIN_SUCCESS":
        return FacturiaLoginResult(ok=False, error="No se pudo iniciar sesión con Google")
    cookie = session.cookies.get("ci_session") or ""
    if not cookie:
        return FacturiaLoginResult(ok=False, error="FacturIA no abrió la sesión")
    email = str(data.get("email") or "").strip() or _firebase_email(token)
    return FacturiaLoginResult(ok=True, username=email or "google", session_cookie=cookie)


def mint_dcr_client(
    *,
    redirect_uris: List[str],
    client_name: str = "",
    token_endpoint_auth_method: str = "none",
) -> Dict[str, Any]:
    now = int(time.time())
    client_id = sign_payload(
        {
            "typ": "dcr_client",
            "iat": now,
            "exp": now + DEFAULT_CLIENT_TTL,
            "redirect_uris": list(redirect_uris),
            "client_name": client_name or "",
            "token_endpoint_auth_method": token_endpoint_auth_method or "none",
            "nonce": secrets.token_hex(8),
        }
    )
    # Public clients (Claude) use auth method "none"; still return a secret for confidential.
    client_secret = secrets.token_urlsafe(32)
    return {
        "client_id": client_id,
        "client_secret": client_secret,
        "client_id_issued_at": now,
        "client_secret_expires_at": 0,
        "redirect_uris": list(redirect_uris),
        "token_endpoint_auth_method": token_endpoint_auth_method or "none",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "client_name": client_name or "mcp-client",
    }


def load_dcr_client(client_id: str) -> Dict[str, Any]:
    payload = verify_payload(client_id)
    if payload.get("typ") != "dcr_client":
        raise ValueError("client_id no es DCR")
    uris = payload.get("redirect_uris") or []
    if not isinstance(uris, list) or not uris:
        raise ValueError("client sin redirect_uris")
    return {
        "client_id": client_id,
        "redirect_uris": [str(u) for u in uris],
        "client_name": str(payload.get("client_name") or ""),
        "token_endpoint_auth_method": str(payload.get("token_endpoint_auth_method") or "none"),
    }


def fetch_cimd_client(client_id_url: str, *, timeout: float = 8.0) -> Dict[str, Any]:
    if not client_id_url.startswith("https://"):
        raise ValueError("CIMD client_id debe ser https URL")
    resp = requests.get(client_id_url, timeout=timeout, headers={"Accept": "application/json"})
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict):
        raise ValueError("CIMD inválido")
    doc_id = str(data.get("client_id") or "")
    if doc_id != client_id_url:
        raise ValueError("CIMD client_id no coincide con la URL")
    uris = data.get("redirect_uris") or []
    if not isinstance(uris, list) or not uris:
        raise ValueError("CIMD sin redirect_uris")
    return {
        "client_id": client_id_url,
        "redirect_uris": [str(u) for u in uris],
        "client_name": str(data.get("client_name") or urlparse(client_id_url).hostname or "client"),
        "token_endpoint_auth_method": str(data.get("token_endpoint_auth_method") or "none"),
    }


def resolve_oauth_client(client_id: str) -> Dict[str, Any]:
    cid = (client_id or "").strip()
    if not cid:
        raise ValueError("client_id requerido")
    if cid.startswith("https://"):
        return fetch_cimd_client(cid)
    return load_dcr_client(cid)


def mint_auth_code(
    *,
    client_id: str,
    redirect_uri: str,
    code_challenge: str,
    code_challenge_method: str,
    resource: str,
    username: str,
    scope: str,
    session_cookie: str = "",
) -> str:
    now = int(time.time())
    return sign_payload(
        {
            "typ": "auth_code",
            "iat": now,
            "exp": now + DEFAULT_CODE_TTL,
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": code_challenge,
            "code_challenge_method": (code_challenge_method or "S256").upper(),
            "resource": resource,
            "username": username,
            "scope": scope or SCOPE_MCP,
            "sid": (session_cookie or "")[:512],
            "jti": secrets.token_hex(12),
        }
    )


def consume_auth_code(
    code: str,
    *,
    client_id: str,
    redirect_uri: str,
    code_verifier: str,
) -> Dict[str, Any]:
    payload = verify_payload(code)
    if payload.get("typ") != "auth_code":
        raise ValueError("código inválido")
    if payload.get("client_id") != client_id:
        raise ValueError("client_id no coincide")
    if payload.get("redirect_uri") != redirect_uri:
        raise ValueError("redirect_uri no coincide")
    if not verify_pkce(
        code_verifier,
        str(payload.get("code_challenge") or ""),
        str(payload.get("code_challenge_method") or "S256"),
    ):
        raise ValueError("PKCE inválido")
    return payload


def mint_access_token(
    *,
    username: str,
    resource: str,
    scope: str,
    client_id: str,
    session_cookie: str = "",
    ttl: int = DEFAULT_ACCESS_TTL,
) -> Tuple[str, int]:
    now = int(time.time())
    token = sign_payload(
        {
            "typ": "access",
            "iat": now,
            "exp": now + int(ttl),
            "sub": username,
            "aud": resource,
            "scope": scope or SCOPE_MCP,
            "client_id": client_id,
            "sid": (session_cookie or "")[:512],
            "jti": secrets.token_hex(12),
        }
    )
    return token, int(ttl)


def mint_refresh_token(
    *,
    username: str,
    resource: str,
    scope: str,
    client_id: str,
    session_cookie: str = "",
    ttl: int = DEFAULT_REFRESH_TTL,
) -> str:
    now = int(time.time())
    return sign_payload(
        {
            "typ": "refresh",
            "iat": now,
            "exp": now + int(ttl),
            "sub": username,
            "aud": resource,
            "scope": scope or SCOPE_MCP,
            "client_id": client_id,
            "sid": (session_cookie or "")[:512],
            "jti": secrets.token_hex(12),
        }
    )


def verify_access_token(
    token: str,
    *,
    resource: str = "",
    resources: Optional[List[str]] = None,
    allow_cloud_run: bool = False,
) -> Dict[str, Any]:
    payload = verify_payload(token)
    if payload.get("typ") != "access":
        raise ValueError("no es access token")
    aud = str(payload.get("aud") or "")
    allowed: List[str] = []
    for item in list(resources or []) + ([resource] if resource else []):
        key = _resource_key(item)
        if key and key not in allowed:
            allowed.append(key)
    if not audience_allowed(aud, allowed, allow_cloud_run=allow_cloud_run):
        expected = ",".join(allowed) if allowed else "(none)"
        raise ValueError(f"audience inválida aud={_resource_key(aud) or '(empty)'} expected={expected}")
    return payload


def access_token_reject_reason(exc: BaseException) -> str:
    """Stable 401 reason for logs. Never includes the token itself."""
    msg = str(exc or "").strip().lower()
    if "expirado" in msg or "demasiado viejo" in msg:
        return "expired"
    if "firma" in msg:
        return "invalid_signature"
    if "audience" in msg or "aud=" in msg:
        return "audience_mismatch"
    if "no es access token" in msg:
        return "not_access_token"
    if "payload" in msg or "inválido" in msg or "invalido" in msg:
        return "invalid_token"
    return "invalid_token"


def verify_refresh_token(token: str, *, client_id: str) -> Dict[str, Any]:
    payload = verify_payload(token)
    if payload.get("typ") != "refresh":
        raise ValueError("no es refresh token")
    if payload.get("client_id") != client_id:
        raise ValueError("client_id no coincide")
    return payload


def append_query(uri: str, params: Dict[str, str]) -> str:
    parsed = urlparse(uri)
    q = parse_qs(parsed.query, keep_blank_values=True)
    flat = {k: (v[-1] if isinstance(v, list) and v else "") for k, v in q.items()}
    flat.update({k: v for k, v in params.items() if v is not None})
    return urlunparse(parsed._replace(query=urlencode(flat)))


def authorization_server_metadata(issuer: str) -> Dict[str, Any]:
    base = issuer.rstrip("/")
    return {
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/oauth/token",
        "registration_endpoint": f"{base}/oauth/register",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none", "client_secret_post", "client_secret_basic"],
        "client_id_metadata_document_supported": True,
        "scopes_supported": [SCOPE_MCP, SCOPE_OFFLINE],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "logo_uri": f"{base}/favicon.png",
    }


def protected_resource_metadata(base: str) -> Dict[str, Any]:
    issuer = base.rstrip("/")
    resource = canonical_mcp_resource(issuer)
    return {
        "resource": resource,
        "authorization_servers": [issuer],
        "bearer_methods_supported": ["header"],
        "scopes_supported": [SCOPE_MCP],
        "resource_name": MCP_CONNECTOR_NAME,
        "resource_documentation": f"{issuer}/docs/mcp.md",
        "logo_uri": f"{issuer}/favicon.png",
    }


def authless_protected_resource_metadata(base: str) -> Dict[str, Any]:
    """RFC 9728 metadata when MCP has no OAuth (labs). Same display name as OAuth."""
    issuer = base.rstrip("/")
    return {
        "resource": f"{issuer}/mcp/",
        "authorization_servers": [],
        "bearer_methods_supported": [],
        "resource_name": MCP_CONNECTOR_NAME,
        "resource_documentation": f"{issuer}/docs/mcp.md",
    }


# Claude web callback is always accepted for registered clients that list it;
# helper for login UI copy.
CLAUDE_WEB_REDIRECT = _CLAUDE_WEB_REDIRECT
