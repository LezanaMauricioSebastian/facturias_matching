"""Cliente HTTP de Miguitas Gastos (login Bearer, re-login ante 401).

Config por env: ``MIGUITAS_BASE_URL`` (default ``https://sisp.miguitas.site``),
``MIGUITAS_EMAIL`` / ``MIGUITAS_PASSWORD`` (cuenta rol Operador) y
``MIGUITAS_TIMEOUT``. Ver docs/miguitas.md.
"""

from __future__ import annotations

import threading
from typing import Any, Dict, List, Optional

import requests

from facturia_matching.infra.env import env_strip

DEFAULT_BASE_URL = "https://sisp.miguitas.site"


class MiguitasError(RuntimeError):
    """Error de la API de Miguitas (``status`` HTTP o 0 si no hubo respuesta)."""

    def __init__(self, message: str, status: int = 0, detail: Any = None):
        super().__init__(message)
        self.status = status
        self.detail = detail


class MiguitasNotConfiguredError(MiguitasError):
    """Faltan MIGUITAS_EMAIL / MIGUITAS_PASSWORD."""


def _api_base(raw: str) -> str:
    base = (raw or DEFAULT_BASE_URL).strip().rstrip("/")
    return base if base.endswith("/api") else f"{base}/api"


def _detail_text(detail: Any) -> str:
    if isinstance(detail, list):
        parts = []
        for item in detail:
            if isinstance(item, dict):
                loc = ".".join(str(x) for x in item.get("loc") or [])
                parts.append(f"{loc}: {item.get('msg')}" if loc else str(item.get("msg")))
            else:
                parts.append(str(item))
        return "; ".join(parts)
    return str(detail)


class MiguitasClient:
    def __init__(
        self,
        base_url: Optional[str] = None,
        email: Optional[str] = None,
        password: Optional[str] = None,
        *,
        session: Optional[requests.Session] = None,
        timeout: Optional[float] = None,
    ):
        self.base = _api_base(base_url or env_strip("MIGUITAS_BASE_URL"))
        self.email = email if email is not None else env_strip("MIGUITAS_EMAIL")
        self.password = password if password is not None else env_strip("MIGUITAS_PASSWORD")
        raw_timeout = timeout if timeout is not None else env_strip("MIGUITAS_TIMEOUT", "30")
        try:
            self.timeout = float(raw_timeout)
        except (TypeError, ValueError):
            self.timeout = 30.0
        self.session = session or requests.Session()
        self._token: Optional[str] = None
        self._lock = threading.Lock()
        self.usuario: Dict[str, Any] = {}

    # -- auth -------------------------------------------------------------
    def login(self) -> str:
        if not self.email or not self.password:
            raise MiguitasNotConfiguredError(
                "Faltan MIGUITAS_EMAIL / MIGUITAS_PASSWORD (cuenta Operador de Miguitas)."
            )
        try:
            r = self.session.post(
                f"{self.base}/auth/login",
                json={"email": self.email, "password": self.password},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise MiguitasError(f"No se pudo conectar con Miguitas: {exc}") from exc
        if r.status_code != 200:
            raise MiguitasError(
                "Login Miguitas rechazado (credencial inválida o cuenta desactivada).",
                status=r.status_code,
                detail=_safe_json(r),
            )
        body = _safe_json(r)
        token = body.get("access_token") if isinstance(body, dict) else None
        if not token:
            raise MiguitasError("Login Miguitas sin access_token.", status=r.status_code, detail=body)
        self._token = str(token)
        self.usuario = body.get("usuario") or {}
        return self._token

    def _ensure_token(self) -> str:
        with self._lock:
            if not self._token:
                self.login()
            return self._token or ""

    # -- http -------------------------------------------------------------
    def request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json: Any = None,
    ) -> Any:
        url = f"{self.base}/{path.lstrip('/')}"
        for attempt in (0, 1):
            token = self._ensure_token()
            try:
                r = self.session.request(
                    method,
                    url,
                    params=params,
                    json=json,
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                raise MiguitasError(f"No se pudo conectar con Miguitas: {exc}") from exc
            if r.status_code == 401 and attempt == 0:
                with self._lock:
                    self._token = None
                continue
            break
        body = _safe_json(r)
        if r.status_code >= 400:
            detail = body.get("detail") if isinstance(body, dict) else body
            hint = ""
            if r.status_code == 403:
                hint = " (la cuenta necesita rol Operador)"
            raise MiguitasError(
                f"Miguitas {method} /{path.lstrip('/')} → {r.status_code}: {_detail_text(detail)}{hint}",
                status=r.status_code,
                detail=detail,
            )
        return body

    # -- recursos ---------------------------------------------------------
    def list_proveedores(self, activo: bool = True) -> List[Dict[str, Any]]:
        return _as_list(self.request("GET", "proveedores", params={"activo": str(activo).lower()}))

    def list_maestro(self, name: str) -> List[Dict[str, Any]]:
        return _as_list(self.request("GET", f"maestros/{name}"))

    def list_facturas(self, **filters: Any) -> List[Dict[str, Any]]:
        params = {k: v for k, v in filters.items() if v not in (None, "")}
        return _as_list(self.request("GET", "facturas", params=params))

    def get_factura(self, factura_id: int) -> Dict[str, Any]:
        body = self.request("GET", f"facturas/{int(factura_id)}")
        return body if isinstance(body, dict) else {}

    def create_factura(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        body = self.request("POST", "facturas", json=payload)
        return body if isinstance(body, dict) else {"result": body}


def _safe_json(r: requests.Response) -> Any:
    try:
        return r.json()
    except ValueError:
        return {"detail": (r.text or "")[:300]}


def _as_list(body: Any) -> List[Dict[str, Any]]:
    if isinstance(body, list):
        return [x for x in body if isinstance(x, dict)]
    if isinstance(body, dict):
        for key in ("data", "items", "results"):
            if isinstance(body.get(key), list):
                return [x for x in body[key] if isinstance(x, dict)]
    return []


_client: Optional[MiguitasClient] = None
_client_lock = threading.Lock()


def get_client() -> MiguitasClient:
    global _client
    with _client_lock:
        if _client is None:
            _client = MiguitasClient()
        return _client


def reset_client() -> None:
    """Descarta el cliente singleton (tests / cambio de credenciales)."""
    global _client
    with _client_lock:
        _client = None
