"""HTTP client against the matching-ui FastAPI (and optional FacturIA base)."""

from __future__ import annotations

import base64
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import requests

from facturia_matching.infra.settings import mcp_settings


class MatchingApiError(RuntimeError):
    def __init__(self, message: str, *, status_code: Optional[int] = None, body: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.body = body


class MatchingApiClient:
    """Calls local/remote matching-ui REST endpoints used by MCP tools."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        *,
        timeout: float = 120.0,
        session: Optional[requests.Session] = None,
    ):
        self.base_url = (base_url or mcp_settings().matching_url or "http://127.0.0.1:8080").rstrip("/")
        self.timeout = timeout
        self.session = session or requests.Session()

    def is_loopback(self) -> bool:
        """La base apunta a este mismo proceso (Cloud Run / uvicorn en 8080)."""
        host = (urlparse(self.base_url).hostname or "").lower()
        return host in {"127.0.0.1", "localhost", "::1"}

    def _url(self, path: str) -> str:
        return urljoin(self.base_url + "/", path.lstrip("/"))

    def _params(
        self,
        *,
        empresa: Optional[str] = None,
        odoo_profile: Optional[str] = None,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {}
        if empresa:
            params["empresa"] = empresa
        # El perfil Odoo lo resuelve el matching UI desde empresa.
        # Un odoo_profile explícito pisaba ese mapa y el borrador caía en otro Odoo.
        del odoo_profile
        if extra:
            params.update({k: v for k, v in extra.items() if v is not None})
        return params

    def _raise_for_status(self, resp: requests.Response, action: str) -> Any:
        try:
            data = resp.json() if resp.content else None
        except ValueError:
            data = resp.text
        if resp.status_code >= 400:
            detail = data
            if isinstance(data, dict):
                detail = data.get("detail") or data.get("message") or data
            raise MatchingApiError(
                f"{action} falló ({resp.status_code}): {detail}",
                status_code=resp.status_code,
                body=data,
            )
        return data

    def _call_route(self, action: str, fn):
        """Llama la ruta en proceso. Un HTTP a 127.0.0.1 desde este worker no entra."""
        from fastapi import HTTPException

        try:
            return fn()
        except HTTPException as exc:
            raise MatchingApiError(
                f"{action} falló ({exc.status_code}): {exc.detail}",
                status_code=exc.status_code,
                body=exc.detail,
            ) from exc

    def get_proceso(
        self,
        process_number: str,
        *,
        empresa: Optional[str] = None,
        odoo_profile: Optional[str] = None,
        regenerate: bool = False,
        excel_user: bool = False,
    ) -> Dict[str, Any]:
        # Un GET a 127.0.0.1 desde el mismo worker se queda esperando su propio
        # event loop (read timeout de 120s) y el tool vuelve sin filas.
        if self.is_loopback():
            return self._get_proceso_local(
                process_number,
                empresa=empresa,
                odoo_profile=odoo_profile,
                regenerate=regenerate,
                excel_user=excel_user,
            )
        extra: Dict[str, str] = {}
        if regenerate:
            extra["regenerate"] = "true"
        if excel_user:
            extra["excel_user"] = "1"
        resp = self.session.get(
            self._url(f"/api/proceso/{process_number}"),
            params=self._params(
                empresa=empresa,
                odoo_profile=odoo_profile,
                extra=extra or None,
            ),
            timeout=self.timeout,
        )
        return self._raise_for_status(resp, "GET /api/proceso")

    def _get_proceso_local(
        self,
        process_number: str,
        *,
        empresa: Optional[str] = None,
        odoo_profile: Optional[str] = None,
        regenerate: bool = False,
        excel_user: bool = False,
    ) -> Dict[str, Any]:
        """Misma carga que GET /api/proceso, sin salir por HTTP."""
        from fastapi import HTTPException

        from facturia_matching.api.proceso_response import (
            _build_proceso_response,
            _handle_process_load_errors,
        )
        from facturia_matching.api.profile import (
            _resolve_request_odoo_profile,
            _with_odoo_profile,
        )
        from facturia_matching.persistence.process_conversions import load_process_rows

        use_excel = bool(excel_user)
        # Igual que el GET HTTP: un odoo_profile explícito no pisa el mapa de empresa.
        _ = odoo_profile
        profile = None if use_excel else _resolve_request_odoo_profile(empresa=empresa)

        def _load() -> Dict[str, Any]:
            filas, etiqueta_options, purchase_summary, source, conversion_meta = load_process_rows(
                str(process_number),
                empresa=empresa,
                regenerate=regenerate or use_excel,
                excel_user=use_excel,
            )
            return _build_proceso_response(
                str(process_number),
                empresa,
                filas,
                etiqueta_options,
                purchase_summary,
                source,
                conversion_meta,
                excel_user=use_excel,
            )

        try:
            if use_excel:
                return _handle_process_load_errors(_load)
            return _handle_process_load_errors(
                lambda: _with_odoo_profile(profile, _load, empresa=empresa)
            )
        except HTTPException as exc:
            raise MatchingApiError(
                f"GET /api/proceso falló ({exc.status_code}): {exc.detail}",
                status_code=exc.status_code,
                body=exc.detail,
            ) from exc

    def search_partners(
        self,
        query: str,
        *,
        limit: int = 20,
        empresa: Optional[str] = None,
        odoo_profile: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        limit_n = max(1, min(int(limit), 100))
        if self.is_loopback():
            from facturia_matching.api.route_meta import api_partners_search

            return self._call_route(
                "GET /api/partners/search",
                lambda: api_partners_search(
                    q=query,
                    limit=limit_n,
                    empresa=empresa,
                    perfil=None,
                    odoo_profile_q=None,
                    odoo_cloud=None,
                ),
            )
        resp = self.session.get(
            self._url("/api/partners/search"),
            params=self._params(
                empresa=empresa,
                odoo_profile=odoo_profile,
                extra={"q": query, "limit": limit_n},
            ),
            timeout=self.timeout if timeout is None else timeout,
        )
        return self._raise_for_status(resp, "GET /api/partners/search")

    def search_products(
        self,
        query: str,
        *,
        limit: int = 20,
        empresa: Optional[str] = None,
        odoo_profile: Optional[str] = None,
    ) -> Dict[str, Any]:
        limit_n = max(1, min(int(limit), 100))
        if self.is_loopback():
            from facturia_matching.api.route_meta import api_products_search

            return self._call_route(
                "GET /api/products/search",
                lambda: api_products_search(
                    q=query,
                    limit=limit_n,
                    empresa=empresa,
                    perfil=None,
                    odoo_profile_q=None,
                    odoo_cloud=None,
                ),
            )
        resp = self.session.get(
            self._url("/api/products/search"),
            params=self._params(
                empresa=empresa,
                odoo_profile=odoo_profile,
                extra={"q": query, "limit": limit_n},
            ),
            timeout=self.timeout,
        )
        return self._raise_for_status(resp, "GET /api/products/search")

    def search_accounts(
        self,
        query: str,
        *,
        limit: int = 20,
        empresa: Optional[str] = None,
        odoo_profile: Optional[str] = None,
    ) -> Dict[str, Any]:
        limit_n = max(1, min(int(limit), 100))
        if self.is_loopback():
            from facturia_matching.api.route_meta import api_accounts_search

            return self._call_route(
                "GET /api/accounts/search",
                lambda: api_accounts_search(
                    q=query,
                    limit=limit_n,
                    empresa=empresa,
                    perfil=None,
                    odoo_profile_q=None,
                    odoo_cloud=None,
                ),
            )
        resp = self.session.get(
            self._url("/api/accounts/search"),
            params=self._params(
                empresa=empresa,
                odoo_profile=odoo_profile,
                extra={"q": query, "limit": limit_n},
            ),
            timeout=self.timeout,
        )
        return self._raise_for_status(resp, "GET /api/accounts/search")

    def put_conversion(
        self,
        process_number: str,
        rows: list,
        *,
        empresa: Optional[str] = None,
        odoo_profile: Optional[str] = None,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {"rows": rows}
        if empresa:
            body["empresa"] = empresa
        if self.is_loopback():
            from facturia_matching.api.route_proceso import put_proceso_conversion

            return self._call_route(
                "PUT /api/proceso/.../conversion",
                lambda: put_proceso_conversion(
                    str(process_number),
                    body,
                    perfil=None,
                    odoo_profile_q=None,
                    odoo_cloud=None,
                ),
            )
        resp = self.session.put(
            self._url(f"/api/proceso/{process_number}/conversion"),
            json=body,
            params=self._params(empresa=empresa, odoo_profile=odoo_profile),
            timeout=self.timeout,
        )
        return self._raise_for_status(resp, "PUT /api/proceso/.../conversion")

    def odoo_health(
        self,
        *,
        empresa: Optional[str] = None,
        odoo_profile: Optional[str] = None,
    ) -> Dict[str, Any]:
        if self.is_loopback():
            from facturia_matching.api.route_odoo import odoo_health as route_odoo_health

            return self._call_route(
                "GET /api/odoo/health",
                lambda: route_odoo_health(
                    empresa=empresa,
                    perfil=None,
                    odoo_profile_q=None,
                    odoo_cloud=None,
                ),
            )
        resp = self.session.get(
            self._url("/api/odoo/health"),
            params=self._params(empresa=empresa, odoo_profile=odoo_profile),
            timeout=min(self.timeout, 30.0),
        )
        return self._raise_for_status(resp, "GET /api/odoo/health")

    def get_options(
        self,
        *,
        empresa: Optional[str] = None,
        odoo_profile: Optional[str] = None,
        padron: bool = False,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Catálogo de comboboxes (proveedores, productos, cuentas, diarios, …)."""
        if self.is_loopback():
            from facturia_matching.api.route_meta import api_options

            data = self._call_route(
                "GET /api/options",
                lambda: api_options(
                    padron=bool(padron),
                    empresa=empresa,
                    perfil=None,
                    odoo_profile_q=None,
                    odoo_cloud=None,
                ),
            )
            return data if isinstance(data, dict) else {}
        extra = {"padron": "true"} if padron else None
        resp = self.session.get(
            self._url("/api/options"),
            params=self._params(empresa=empresa, odoo_profile=odoo_profile, extra=extra),
            timeout=self.timeout if timeout is None else timeout,
        )
        data = self._raise_for_status(resp, "GET /api/options")
        return data if isinstance(data, dict) else {}

    def import_odoo(
        self,
        rows: list,
        *,
        empresa: Optional[str] = None,
        odoo_profile: Optional[str] = None,
        skip_duplicates: bool = True,
        update_taxes_if_exists: bool = True,
        import_id: Optional[int] = None,
        token: Optional[str] = None,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "rows": rows,
            "skip_duplicates": skip_duplicates,
            "update_taxes_if_exists": update_taxes_if_exists,
            "target_state": "draft",
        }
        if empresa:
            body["empresa"] = empresa
        # odoo_profile no va en el body: _params lo descarta y la ruta usa empresa.
        _ = odoo_profile
        if import_id is not None:
            body["import_id"] = import_id
        if token:
            body["token"] = token
        if self.is_loopback():
            from facturia_matching.api.route_odoo import odoo_import

            return self._call_route(
                "POST /api/odoo/import",
                lambda: odoo_import(
                    body,
                    perfil=None,
                    odoo_profile_q=None,
                    odoo_cloud=None,
                ),
            )
        resp = self.session.post(
            self._url("/api/odoo/import"),
            json=body,
            params=self._params(empresa=empresa, odoo_profile=odoo_profile),
            timeout=self.timeout,
        )
        return self._raise_for_status(resp, "POST /api/odoo/import")

    def export_csv(self, rows: list) -> str:
        """POST /api/csv → Odoo-import CSV text (same as Descargar CSV en modo Odoo)."""
        if self.is_loopback():
            from facturia_matching.export.csv_export import build_csv_bytes

            if not isinstance(rows, list):
                raise MatchingApiError(
                    "POST /api/csv falló (400): payload.rows debe ser una lista",
                    status_code=400,
                )
            return build_csv_bytes(rows).decode("utf-8")
        resp = self.session.post(
            self._url("/api/csv"),
            json={"rows": rows},
            timeout=self.timeout,
        )
        if resp.status_code >= 400:
            self._raise_for_status(resp, "POST /api/csv")
        return resp.text or ""

    def append_gastos_sheet(
        self,
        rows: List[List[str]],
        *,
        company_id: int = 0,
        sheet_title: str = "",
        sheet_gid: str = "",
        id_template: Optional[int] = None,
        use_gastos_alias: bool = True,
    ) -> Dict[str, Any]:
        """Write-back a Google Sheet tab (UI “Enviar al Sheet”)."""
        path = (
            "/api/padron-excel/gastos/append"
            if use_gastos_alias
            else "/api/padron-excel/sheets/append"
        )
        body: Dict[str, Any] = {
            "company_id": int(company_id or 0),
            "rows": rows,
            "sheet_title": sheet_title or "",
            "sheet_gid": sheet_gid or "",
        }
        if id_template is not None:
            body["id_template"] = int(id_template)
        if self.is_loopback():
            from facturia_matching.api.route_padron_excel import (
                SheetsAppendRequest,
                append_gastos,
                append_sheet_rows,
            )

            req = SheetsAppendRequest(
                company_id=int(company_id or 0),
                rows=rows,
                sheet_title=sheet_title or "",
                sheet_gid=sheet_gid or "",
                id_template=None if id_template is None else int(id_template),
            )
            route = append_gastos if use_gastos_alias else append_sheet_rows
            return self._call_route(f"POST {path}", lambda: route(req))
        resp = self.session.post(self._url(path), json=body, timeout=self.timeout)
        return self._raise_for_status(resp, f"POST {path}")

    def holistor_planes(
        self,
        *,
        empresa: Optional[str] = None,
        company_id: Optional[int] = None,
        include_summary: bool = True,
    ) -> Dict[str, Any]:
        cid = int(company_id) if company_id not in (None, "") else None
        if self.is_loopback():
            from facturia_matching.api.route_padron_excel import holistor_planes

            return self._call_route(
                "GET /api/padron-excel/holistor/planes",
                lambda: holistor_planes(
                    empresa=empresa or "",
                    company_id=cid,
                    include_summary=bool(include_summary),
                ),
            )
        params: Dict[str, Any] = {
            "empresa": empresa or "",
            "include_summary": "true" if include_summary else "false",
        }
        if cid is not None:
            params["company_id"] = cid
        resp = self.session.get(
            self._url("/api/padron-excel/holistor/planes"),
            params=params,
            timeout=self.timeout,
        )
        return self._raise_for_status(resp, "GET /api/padron-excel/holistor/planes")

    def holistor_plan_cuentas(
        self,
        query: str = "",
        *,
        queries: Optional[List[str]] = None,
        imputable_only: bool = True,
        limit: int = 50,
        empresa: Optional[str] = None,
        plan: Optional[str] = None,
        company_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        import json as _json

        limit_n = max(1, min(int(limit), 500))
        cid = int(company_id) if company_id not in (None, "") else None
        q_list = [str(item).strip() for item in (queries or []) if str(item or "").strip()]
        queries_param = _json.dumps(q_list, ensure_ascii=False) if q_list else ""
        if self.is_loopback():
            from facturia_matching.api.route_padron_excel import holistor_plan_cuentas

            return self._call_route(
                "GET /api/padron-excel/holistor/plan-cuentas",
                lambda: holistor_plan_cuentas(
                    q=query or "",
                    queries=queries_param,
                    imputable_only=bool(imputable_only),
                    limit=limit_n,
                    empresa=empresa or "",
                    plan=plan or "",
                    company_id=cid,
                ),
            )
        params: Dict[str, Any] = {
            "q": query or "",
            "imputable_only": "true" if imputable_only else "false",
            "limit": limit_n,
            "empresa": empresa or "",
            "plan": plan or "",
        }
        if queries_param:
            params["queries"] = queries_param
        if cid is not None:
            params["company_id"] = cid
        resp = self.session.get(
            self._url("/api/padron-excel/holistor/plan-cuentas"),
            params=params,
            timeout=self.timeout,
        )
        return self._raise_for_status(resp, "GET /api/padron-excel/holistor/plan-cuentas")

    def holistor_asientos(
        self,
        rows: list,
        *,
        year_month: Optional[str] = None,
        numero_asiento: int = 1,
        leyenda: Optional[str] = None,
        padron_rows: Optional[list] = None,
        proveedores_cuenta: Optional[str] = None,
        iva_cuenta: Optional[str] = None,
        default_cuenta: Optional[str] = None,
        empresa: Optional[str] = None,
        plan: Optional[str] = None,
        company_id: Optional[int] = None,
        include_xlsx_base64: bool = False,
        fmt: str = "xlsx",
    ) -> Tuple[Optional[Dict[str, Any]], Optional[bytes], str]:
        """
        POST holistor/asientos.

        Returns (json_payload, raw_bytes, content_type).
        For format=json → (dict, None, application/json).
        For xlsx/csv → (None, bytes, media_type).
        """
        body: Dict[str, Any] = {
            "rows": rows,
            "numero_asiento": int(numero_asiento or 1),
            "format": (fmt or "xlsx").strip().lower(),
            "include_xlsx_base64": bool(include_xlsx_base64),
        }
        if year_month:
            body["year_month"] = year_month
        if leyenda:
            body["leyenda"] = leyenda
        if padron_rows:
            body["padron_rows"] = list(padron_rows)
        if proveedores_cuenta:
            body["proveedores_cuenta"] = proveedores_cuenta
        if iva_cuenta:
            body["iva_cuenta"] = iva_cuenta
        if default_cuenta:
            body["default_cuenta"] = default_cuenta
        if empresa:
            body["empresa"] = empresa
        if plan:
            body["plan"] = plan
        if company_id not in (None, ""):
            body["company_id"] = int(company_id)
        if self.is_loopback():
            from facturia_matching.api.route_padron_excel import (
                HolistorAsientoRequest,
                export_holistor_asiento_parts,
            )

            req = HolistorAsientoRequest(**body)
            payload, raw, ctype, _headers = self._call_route(
                "POST /api/padron-excel/holistor/asientos",
                lambda: export_holistor_asiento_parts(req),
            )
            if payload is not None:
                return payload if isinstance(payload, dict) else {"raw": payload}, None, "application/json"
            return None, raw or b"", ctype or "application/octet-stream"
        resp = self.session.post(
            self._url("/api/padron-excel/holistor/asientos"),
            json=body,
            timeout=self.timeout,
        )
        if resp.status_code >= 400:
            self._raise_for_status(resp, "POST /api/padron-excel/holistor/asientos")
        ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
        if "json" in ctype or body["format"] == "json":
            data = resp.json() if resp.content else {}
            return (data if isinstance(data, dict) else {"raw": data}), None, "application/json"
        return None, resp.content or b"", ctype or "application/octet-stream"

    @staticmethod
    def bytes_as_base64(raw: bytes) -> str:
        return base64.b64encode(raw or b"").decode("ascii")
