"""OAuth AS + FacturIA login bridge for remote MCP (no live FacturIA in unit tests)."""

from __future__ import annotations

import base64
import json
import os
import unittest
from unittest import mock

# Stable secret before importing AS helpers that may read env.
os.environ["FACTURIA_MCP_SECRET"] = "unit-test-mcp-oauth-secret"
os.environ["FACTURIA_MCP_OAUTH"] = "1"

from facturia_matching.mcp import oauth_as as oa


class TestPkceAndTokens(unittest.TestCase):
    def test_pkce_roundtrip(self):
        verifier = "a" * 64
        challenge = oa.pkce_challenge_s256(verifier)
        self.assertTrue(oa.verify_pkce(verifier, challenge, "S256"))
        self.assertFalse(oa.verify_pkce(verifier + "x", challenge, "S256"))

    def test_dcr_client_signed(self):
        client = oa.mint_dcr_client(
            redirect_uris=["https://claude.ai/api/mcp/auth_callback", "http://localhost:0/callback"],
            client_name="test",
        )
        loaded = oa.load_dcr_client(client["client_id"])
        self.assertIn("https://claude.ai/api/mcp/auth_callback", loaded["redirect_uris"])
        self.assertTrue(
            oa.redirect_uri_allowed(
                "http://127.0.0.1:9999/callback", loaded["redirect_uris"]
            )
        )

    def test_auth_code_and_access_token(self):
        client = oa.mint_dcr_client(redirect_uris=["https://claude.ai/api/mcp/auth_callback"])
        verifier = "b" * 64
        challenge = oa.pkce_challenge_s256(verifier)
        resource = "https://example.run.app/mcp"
        code = oa.mint_auth_code(
            client_id=client["client_id"],
            redirect_uri="https://claude.ai/api/mcp/auth_callback",
            code_challenge=challenge,
            code_challenge_method="S256",
            resource=resource,
            username="contador",
            scope="mcp",
            session_cookie="sess123",
        )
        claims = oa.consume_auth_code(
            code,
            client_id=client["client_id"],
            redirect_uri="https://claude.ai/api/mcp/auth_callback",
            code_verifier=verifier,
        )
        self.assertEqual(claims["username"], "contador")
        access, ttl = oa.mint_access_token(
            username="contador",
            resource=resource,
            scope="mcp",
            client_id=client["client_id"],
            session_cookie="sess123",
        )
        self.assertGreaterEqual(ttl, 12 * 3600)
        verified = oa.verify_access_token(access, resource=resource)
        self.assertEqual(verified["sub"], "contador")
        with self.assertRaises(ValueError):
            oa.verify_access_token(access, resource="https://other/mcp")
        slash = oa.verify_access_token(access, resource="https://example.run.app/mcp/")
        self.assertEqual(slash["aud"], resource)

    def test_refresh_keeps_facturia_session(self):
        resource = "https://example.run.app/mcp"
        refresh = oa.mint_refresh_token(
            username="contador",
            resource=resource,
            scope="mcp",
            client_id="client-1",
            session_cookie="ci-session-abc",
        )
        claims = oa.verify_refresh_token(refresh, client_id="client-1")
        access, ttl = oa.mint_access_token(
            username=str(claims["sub"]),
            resource=resource,
            scope=str(claims["scope"]),
            client_id="client-1",
            session_cookie=str(claims["sid"]),
        )
        verified = oa.verify_access_token(access, resource=resource)
        self.assertEqual(verified["sid"], "ci-session-abc")
        self.assertEqual(verified["sub"], "contador")
        self.assertGreaterEqual(ttl, 12 * 3600)
        self.assertGreaterEqual(oa.DEFAULT_REFRESH_TTL, 30 * 24 * 3600)

    def test_new_secret_invalidates_login(self):
        resource = "https://example.run.app/mcp"
        access, _ttl = oa.mint_access_token(
            username="contador",
            resource=resource,
            scope="mcp",
            client_id="client-1",
            session_cookie="ci-session-abc",
        )
        oa.verify_access_token(access, resource=resource)
        with mock.patch.dict(os.environ, {"FACTURIA_MCP_SECRET": "otro-secreto-de-deploy"}):
            with self.assertRaises(ValueError):
                oa.verify_access_token(access, resource=resource)


class TestFacturiaLoginDetection(unittest.TestCase):
    def test_bad_credentials_redirect_to_login(self):
        class _Resp:
            def __init__(self, status, text="", headers=None, url=""):
                self.status_code = status
                self.text = text
                self.headers = headers or {}
                self.url = url

            def raise_for_status(self):
                if self.status_code >= 400:
                    raise RuntimeError("http error")

        session = mock.MagicMock()
        session.get.return_value = _Resp(
            200, text='<input name="csrf_test_name" value="abc123">'
        )
        session.post.return_value = _Resp(
            302, headers={"Location": "https://facturia-staging.sudata.co/login"}
        )
        session.cookies.get.return_value = "ci"

        with mock.patch("facturia_matching.mcp.oauth_as.requests.Session", return_value=session):
            result = oa.verify_facturia_credentials("u", "bad", base_url="https://facturia-staging.sudata.co")
        self.assertFalse(result.ok)

    def test_good_credentials_redirect_home(self):
        class _Resp:
            def __init__(self, status, text="", headers=None, url=""):
                self.status_code = status
                self.text = text
                self.headers = headers or {}
                self.url = url

            def raise_for_status(self):
                return None

        session = mock.MagicMock()
        session.get.return_value = _Resp(
            200, text='<input name="csrf_test_name" value="abc123">'
        )
        session.post.return_value = _Resp(
            302, headers={"Location": "https://facturia-staging.sudata.co/"}
        )
        session.cookies.get.return_value = "ci_session_value"

        with mock.patch("facturia_matching.mcp.oauth_as.requests.Session", return_value=session):
            result = oa.verify_facturia_credentials("u", "ok", base_url="https://facturia-staging.sudata.co")
        self.assertTrue(result.ok)
        self.assertEqual(result.username, "u")
        self.assertEqual(result.session_cookie, "ci_session_value")
        posted = session.post.call_args.kwargs["data"]
        self.assertEqual(posted["remember"], "0")

    def test_remember_me_posts_one(self):
        class _Resp:
            def __init__(self, status, text="", headers=None, url=""):
                self.status_code = status
                self.text = text
                self.headers = headers or {}
                self.url = url

            def raise_for_status(self):
                return None

        session = mock.MagicMock()
        session.get.return_value = _Resp(
            200, text='<input name="csrf_test_name" value="abc123">'
        )
        session.post.return_value = _Resp(
            302, headers={"Location": "https://facturia-staging.sudata.co/"}
        )
        session.cookies.get.return_value = "ci_session_value"

        with mock.patch("facturia_matching.mcp.oauth_as.requests.Session", return_value=session):
            result = oa.verify_facturia_credentials(
                "u", "ok", remember=True, base_url="https://facturia-staging.sudata.co"
            )
        self.assertTrue(result.ok)
        self.assertEqual(session.post.call_args.kwargs["data"]["remember"], "1")


def _firebase_id_token(email: str) -> str:
    def seg(obj):
        raw = json.dumps(obj).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    return seg({"alg": "none"}) + "." + seg({"email": email}) + ".sig"


class TestFacturiaGoogleLogin(unittest.TestCase):
    def _session(self, payload, status=200, cookie="ci_session_value"):
        class _Resp:
            def __init__(self):
                self.status_code = status

            def json(self):
                return payload

        session = mock.MagicMock()
        session.post.return_value = _Resp()
        session.cookies.get.return_value = cookie
        return session

    def test_login_success_keeps_session_cookie(self):
        token = _firebase_id_token("ana@example.com")
        session = self._session({"status": True, "data": {"action": "LOGIN_SUCCESS", "redirect": "/"}})
        with mock.patch("facturia_matching.mcp.oauth_as.requests.Session", return_value=session):
            result = oa.verify_facturia_google(token, base_url="https://facturia.sudata.co")
        self.assertTrue(result.ok)
        self.assertEqual(result.username, "ana@example.com")
        self.assertEqual(result.session_cookie, "ci_session_value")
        self.assertEqual(
            session.post.call_args.args[0],
            "https://facturia.sudata.co/api/auth/googlePostLogin",
        )
        self.assertEqual(session.post.call_args.kwargs["json"], {"idToken": token})

    def test_register_required_is_not_a_session(self):
        session = self._session(
            {"status": True, "data": {"action": "REGISTER_REQUIRED", "email": "nueva@example.com"}}
        )
        with mock.patch("facturia_matching.mcp.oauth_as.requests.Session", return_value=session):
            result = oa.verify_facturia_google(_firebase_id_token("nueva@example.com"))
        self.assertFalse(result.ok)
        self.assertIn("No hay una cuenta", result.error)

    def test_activation_required_is_not_a_session(self):
        session = self._session({"status": True, "data": {"action": "ACTIVATION_REQUIRED"}})
        with mock.patch("facturia_matching.mcp.oauth_as.requests.Session", return_value=session):
            result = oa.verify_facturia_google(_firebase_id_token("ana@example.com"))
        self.assertFalse(result.ok)
        self.assertIn("validar el correo", result.error)

    def test_rejected_token(self):
        session = self._session(
            {"status": False, "message": "Error de autenticación con Google."},
            status=401,
        )
        with mock.patch("facturia_matching.mcp.oauth_as.requests.Session", return_value=session):
            result = oa.verify_facturia_google(_firebase_id_token("ana@example.com"))
        self.assertFalse(result.ok)
        self.assertIn("autenticación", result.error)

    def test_success_without_cookie_fails(self):
        session = self._session({"status": True, "data": {"action": "LOGIN_SUCCESS"}}, cookie="")
        with mock.patch("facturia_matching.mcp.oauth_as.requests.Session", return_value=session):
            result = oa.verify_facturia_google(_firebase_id_token("ana@example.com"))
        self.assertFalse(result.ok)
        self.assertIn("no abrió la sesión", result.error)

    def test_malformed_token_does_not_call_facturia(self):
        with mock.patch("facturia_matching.mcp.oauth_as.requests.Session") as session_cls:
            result = oa.verify_facturia_google("no-es-un-jwt")
        self.assertFalse(result.ok)
        session_cls.assert_not_called()

    def test_firebase_off_hides_config(self):
        with mock.patch.dict(os.environ, {"FACTURIA_FIREBASE_API_KEY": "off"}):
            self.assertEqual(oa.firebase_web_config(), {})


class TestOAuthHttpFlow(unittest.TestCase):
    def setUp(self):
        os.environ["FACTURIA_MCP_HTTP"] = "1"
        os.environ["FACTURIA_MCP_OAUTH"] = "1"
        os.environ["FACTURIA_MCP_SECRET"] = "unit-test-mcp-oauth-secret"
        os.environ["FACTURIA_MCP_PUBLIC_URL"] = "https://odoo-dev.example"

    def test_metadata_and_token_exchange(self):
        # Import app fresh-ish: main already may be cached; hit router via TestClient on oauth routes.
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from facturia_matching.mcp.oauth_routes import router

        app = FastAPI()
        app.include_router(router)

        @app.get("/.well-known/oauth-authorization-server")
        def _as_meta():
            return oa.authorization_server_metadata("https://odoo-dev.example")

        @app.get("/.well-known/oauth-protected-resource")
        def _pr_meta():
            return oa.protected_resource_metadata("https://odoo-dev.example")

        client = TestClient(app)
        as_meta = client.get("/.well-known/oauth-authorization-server").json()
        self.assertEqual(as_meta["issuer"], "https://odoo-dev.example")
        self.assertEqual(as_meta["logo_uri"], "https://odoo-dev.example/favicon.png")
        self.assertIn("S256", as_meta["code_challenge_methods_supported"])
        self.assertTrue(as_meta["client_id_metadata_document_supported"])

        pr = client.get("/.well-known/oauth-protected-resource").json()
        self.assertEqual(pr["resource"], "https://odoo-dev.example/mcp")
        self.assertEqual(pr["authorization_servers"], ["https://odoo-dev.example"])
        self.assertEqual(pr["resource_name"], "FacturIA MCP")

        reg = client.post(
            "/oauth/register",
            json={
                "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],
                "token_endpoint_auth_method": "none",
                "client_name": "Claude",
            },
        )
        self.assertEqual(reg.status_code, 201)
        client_id = reg.json()["client_id"]

        verifier = "c" * 64
        challenge = oa.pkce_challenge_s256(verifier)
        with mock.patch(
            "facturia_matching.mcp.oauth_routes.oa.verify_facturia_credentials",
            return_value=oa.FacturiaLoginResult(ok=True, username="alice", session_cookie="s1"),
        ):
            auth = client.post(
                "/oauth/authorize",
                data={
                    "response_type": "code",
                    "client_id": client_id,
                    "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
                    "scope": "mcp",
                    "state": "xyz",
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "resource": "https://odoo-dev.example/mcp",
                    "username": "alice",
                    "password": "secret",
                },
                follow_redirects=False,
            )
        self.assertEqual(auth.status_code, 302)
        loc = auth.headers["location"]
        self.assertIn("code=", loc)
        self.assertIn("state=xyz", loc)
        from urllib.parse import parse_qs, urlparse

        code = parse_qs(urlparse(loc).query)["code"][0]

        tok = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
                "client_id": client_id,
                "code_verifier": verifier,
            },
        )
        self.assertEqual(tok.status_code, 200, tok.text)
        body = tok.json()
        self.assertIn("access_token", body)
        self.assertEqual(body["token_type"], "Bearer")
        claims = oa.verify_access_token(body["access_token"], resource="https://odoo-dev.example/mcp")
        self.assertEqual(claims["sub"], "alice")

    def test_google_authorize_mints_code(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from facturia_matching.mcp.oauth_routes import router

        app = FastAPI()
        app.include_router(router)
        client = TestClient(app)
        reg = client.post(
            "/oauth/register",
            json={
                "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],
                "token_endpoint_auth_method": "none",
            },
        )
        client_id = reg.json()["client_id"]
        verifier = "g" * 64
        challenge = oa.pkce_challenge_s256(verifier)
        with mock.patch(
            "facturia_matching.mcp.oauth_routes.oa.verify_facturia_google",
            return_value=oa.FacturiaLoginResult(
                ok=True, username="ana@example.com", session_cookie="s-google"
            ),
        ) as verify:
            auth = client.post(
                "/oauth/authorize",
                data={
                    "response_type": "code",
                    "client_id": client_id,
                    "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "resource": "https://odoo-dev.example/mcp",
                    "id_token": "header.payload.sig",
                },
                follow_redirects=False,
            )
        self.assertEqual(auth.status_code, 302)
        verify.assert_called_once_with("header.payload.sig")
        from urllib.parse import parse_qs, urlparse

        code = parse_qs(urlparse(auth.headers["location"]).query)["code"][0]
        tok = client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
                "client_id": client_id,
                "code_verifier": verifier,
            },
        )
        self.assertEqual(tok.status_code, 200, tok.text)
        claims = oa.verify_access_token(
            tok.json()["access_token"], resource="https://odoo-dev.example/mcp"
        )
        self.assertEqual(claims["sub"], "ana@example.com")
        self.assertEqual(claims["sid"], "s-google")

    def test_authorize_page_is_password_form(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from facturia_matching.mcp.oauth_routes import router

        app = FastAPI()
        app.include_router(router)
        client = TestClient(app)
        reg = client.post(
            "/oauth/register",
            json={
                "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],
                "token_endpoint_auth_method": "none",
            },
        )
        client_id = reg.json()["client_id"]
        challenge = oa.pkce_challenge_s256("e" * 64)
        params = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": "https://odoo-dev.example/mcp",
        }
        with mock.patch(
            "facturia_matching.mcp.oauth_routes.oa.firebase_web_config",
            return_value={
                "apiKey": "k",
                "authDomain": "facturias.firebaseapp.com",
                "projectId": "facturias",
                "appId": "app",
            },
        ):
            page = client.get("/oauth/authorize", params=params)
        self.assertEqual(page.status_code, 200)
        self.assertIn('name="username"', page.text)
        self.assertIn('name="password"', page.text)
        self.assertIn("Iniciar sesión", page.text)
        self.assertIn("Recordarme", page.text)
        self.assertIn("Mostrar", page.text)
        self.assertIn("Ingresar con Google", page.text)
        self.assertIn("facturias.firebaseapp.com", page.text)
        self.assertNotIn("Recuperar contraseña", page.text)
        self.assertNotIn("Continuar en FacturIA", page.text)
        self.assertNotIn("mcp_bridge", page.text)

        with mock.patch(
            "facturia_matching.mcp.oauth_routes.oa.firebase_web_config",
            return_value={},
        ):
            hidden = client.get("/oauth/authorize", params=params)
        self.assertNotIn("Ingresar con Google", hidden.text)


class TestPublicBaseUrlAndAudience(unittest.TestCase):
    def test_public_base_url_prefers_public_base_url(self):
        with mock.patch.dict(
            os.environ,
            {
                "PUBLIC_BASE_URL": "https://facturia.sudata.co/",
                "FACTURIA_MCP_PUBLIC_URL": "https://matching-ui-odoo-5weh2lz2hq-rj.a.run.app",
            },
        ):
            self.assertEqual(
                oa.public_base_url("https://fallback.example/"),
                "https://facturia.sudata.co",
            )
            meta = oa.protected_resource_metadata(oa.public_base_url("https://fallback.example/"))
            self.assertEqual(meta["resource"], "https://facturia.sudata.co/mcp")
            self.assertEqual(meta["authorization_servers"], ["https://facturia.sudata.co"])
            self.assertEqual(meta["resource_name"], "FacturIA MCP")
            as_meta = oa.authorization_server_metadata("https://facturia.sudata.co")
            self.assertEqual(as_meta["issuer"], "https://facturia.sudata.co")
            self.assertEqual(as_meta["token_endpoint"], "https://facturia.sudata.co/oauth/token")
            self.assertNotIn("resource_name", as_meta)
            self.assertNotIn("service_name", as_meta)

    def test_public_base_url_falls_back_to_legacy_then_request(self):
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("PUBLIC_BASE_URL", "FACTURIA_MCP_PUBLIC_URL")
        }
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(
                oa.public_base_url("https://matching.example/"),
                "https://matching.example",
            )
        with mock.patch.dict(
            os.environ,
            {"FACTURIA_MCP_PUBLIC_URL": "https://legacy.example"},
        ):
            os.environ.pop("PUBLIC_BASE_URL", None)
            self.assertEqual(oa.public_base_url("https://fallback.example/"), "https://legacy.example")

    def test_accepts_public_and_cloud_run_audiences(self):
        public = "https://facturia.sudata.co/mcp"
        run_app = "https://matching-ui-odoo-1082816529926.southamerica-east1.run.app/mcp"
        public_tok, _ = oa.mint_access_token(
            username="contador",
            resource=public,
            scope="mcp",
            client_id="client-1",
        )
        run_tok, _ = oa.mint_access_token(
            username="contador",
            resource=run_app,
            scope="mcp",
            client_id="client-1",
        )
        allowed = [public]
        self.assertEqual(
            oa.verify_access_token(public_tok, resources=allowed, allow_cloud_run=True)["aud"],
            public,
        )
        self.assertEqual(
            oa.verify_access_token(run_tok, resources=allowed, allow_cloud_run=True)["aud"],
            run_app,
        )
        with self.assertRaises(ValueError) as ctx:
            oa.verify_access_token(run_tok, resources=allowed, allow_cloud_run=False)
        self.assertIn("audience inválida", str(ctx.exception))
        with self.assertRaises(ValueError):
            oa.verify_access_token(
                public_tok, resources=["https://other.example/mcp"], allow_cloud_run=True
            )

    def test_reject_reason_codes(self):
        self.assertEqual(oa.access_token_reject_reason(ValueError("token expirado")), "expired")
        self.assertEqual(oa.access_token_reject_reason(ValueError("firma inválida")), "invalid_signature")
        self.assertEqual(
            oa.access_token_reject_reason(ValueError("audience inválida aud=a expected=b")),
            "audience_mismatch",
        )


class TestMcpOauth401Logs(unittest.IsolatedAsyncioTestCase):
    async def _call(self, headers):
        from facturia_matching.mcp.server import _oauth_resource_asgi

        captured = {"status": None, "headers": []}

        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 204, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        async def send(message):
            if message["type"] == "http.response.start":
                captured["status"] = message["status"]
                captured["headers"] = message.get("headers") or []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        mw = _oauth_resource_asgi(app)
        scope = {
            "type": "http",
            "path": "/mcp/",
            "headers": [(k.encode("latin1"), v.encode("latin1")) for k, v in headers],
        }
        with self.assertLogs("facturia_matching.mcp.server", level="INFO") as cm:
            await mw(scope, receive, send)
        captured["logs"] = cm.output
        return captured

    async def test_missing_token_logs_reason_and_public_www_authenticate(self):
        with mock.patch.dict(
            os.environ,
            {
                "PUBLIC_BASE_URL": "https://facturia.sudata.co",
                "FACTURIA_MCP_OAUTH": "1",
                "FACTURIA_MCP_BEARER": "off",
            },
        ):
            result = await self._call(
                [
                    ("host", "matching-ui-odoo-1082816529926.southamerica-east1.run.app"),
                    ("x-forwarded-proto", "https"),
                ]
            )
        self.assertEqual(result["status"], 401)
        www = dict(result["headers"]).get(b"www-authenticate", b"").decode("latin1")
        self.assertIn(
            "https://facturia.sudata.co/.well-known/oauth-protected-resource",
            www,
        )
        joined = "\n".join(result["logs"])
        self.assertIn("reason=missing_token", joined)
        self.assertNotIn("Bearer ", joined)

    async def test_audience_mismatch_logs_aud_without_token(self):
        token, _ = oa.mint_access_token(
            username="contador",
            resource="https://evil.example/mcp",
            scope="mcp",
            client_id="client-1",
        )
        with mock.patch.dict(
            os.environ,
            {
                "PUBLIC_BASE_URL": "https://facturia.sudata.co",
                "FACTURIA_MCP_OAUTH": "1",
                "FACTURIA_MCP_BEARER": "off",
            },
        ):
            result = await self._call(
                [
                    ("host", "facturia.sudata.co"),
                    ("authorization", f"Bearer {token}"),
                ]
            )
        self.assertEqual(result["status"], 401)
        joined = "\n".join(result["logs"])
        self.assertIn("reason=audience_mismatch", joined)
        self.assertIn("aud=https://evil.example/mcp", joined)
        self.assertNotIn(token, joined)

    async def test_cloud_run_token_accepted_behind_public_base(self):
        token, _ = oa.mint_access_token(
            username="contador",
            resource="https://matching-ui-odoo-5weh2lz2hq-rj.a.run.app/mcp",
            scope="mcp",
            client_id="client-1",
        )
        from facturia_matching.mcp.server import _oauth_resource_asgi

        status = {"code": None}

        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 204, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        async def send(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        mw = _oauth_resource_asgi(app)
        with mock.patch.dict(
            os.environ,
            {
                "PUBLIC_BASE_URL": "https://facturia.sudata.co",
                "FACTURIA_MCP_OAUTH": "1",
                "FACTURIA_MCP_BEARER": "off",
            },
        ):
            await mw(
                {
                    "type": "http",
                    "path": "/mcp/",
                    "headers": [
                        (b"host", b"facturia.sudata.co"),
                        (b"authorization", f"Bearer {token}".encode("latin1")),
                    ],
                },
                receive,
                send,
            )
        self.assertEqual(status["code"], 204)

    async def test_public_aud_accepted_when_host_is_cloud_run(self):
        token, _ = oa.mint_access_token(
            username="contador",
            resource="https://facturia.sudata.co/mcp",
            scope="mcp",
            client_id="client-1",
        )
        from facturia_matching.mcp.server import _oauth_resource_asgi

        status = {"code": None}

        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 204, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        async def send(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        mw = _oauth_resource_asgi(app)
        with mock.patch.dict(
            os.environ,
            {
                "PUBLIC_BASE_URL": "https://facturia.sudata.co",
                "FACTURIA_MCP_PUBLIC_URL": "https://matching-ui-odoo-5weh2lz2hq-rj.a.run.app",
                "FACTURIA_MCP_OAUTH": "1",
                "FACTURIA_MCP_BEARER": "off",
            },
        ):
            await mw(
                {
                    "type": "http",
                    "path": "/mcp/",
                    "headers": [
                        (
                            b"host",
                            b"matching-ui-odoo-1082816529926.southamerica-east1.run.app",
                        ),
                        (b"authorization", f"Bearer {token}".encode("latin1")),
                    ],
                },
                receive,
                send,
            )
        self.assertEqual(status["code"], 204)


class TestConnectorDisplayName(unittest.TestCase):
    def test_oauth_and_authless_protected_resource_name(self):
        oauth_meta = oa.protected_resource_metadata("https://facturia.sudata.co")
        self.assertEqual(oauth_meta["resource_name"], oa.MCP_CONNECTOR_NAME)
        self.assertEqual(oauth_meta["resource_name"], "FacturIA MCP")

        authless = oa.authless_protected_resource_metadata("https://labs.example/")
        self.assertEqual(authless["resource_name"], "FacturIA MCP")
        self.assertEqual(authless["resource"], "https://labs.example/mcp/")
        self.assertEqual(authless["authorization_servers"], [])

    def test_mcp_server_title_when_sdk_supports_it(self):
        try:
            from facturia_matching.mcp.server import create_mcp_server
        except SystemExit:
            self.skipTest("mcp package not installed")
        try:
            mcp = create_mcp_server()
        except SystemExit:
            self.skipTest("mcp package not installed")
        self.assertEqual(getattr(mcp, "name", None), "facturia-matching")
        title = getattr(mcp, "title", None)
        if title is not None:
            self.assertEqual(title, "FacturIA MCP")


if __name__ == "__main__":
    unittest.main()
