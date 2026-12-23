"""Upload process tool + FacturIA create_process helpers."""

from __future__ import annotations

import base64
import os
import unittest
from unittest import mock

os.environ.setdefault("FACTURIA_MCP_SECRET", "unit-test-mcp-oauth-secret")

from facturia_matching.mcp import auth_context
from facturia_matching.mcp.api_client import MatchingApiClient
from facturia_matching.mcp.facturia_client import (
    FacturiaApiClient,
    FacturiaApiError,
    _process_list_rows,
    extract_process_meta,
    extract_process_number,
    record_matches_process_number,
    rows_from_facturia_record,
    validated_cuit_delegados,
)
from facturia_matching.mcp import server as mcp_server


class TestExtractProcessNumber(unittest.TestCase):
    def test_nested_data(self):
        pn = extract_process_number(
            {"status": True, "data": {"process_number": 1045, "status": "pending"}}
        )
        self.assertEqual(pn, 1045)

    def test_prefers_process_number_not_global_id(self):
        meta = extract_process_meta(
            {
                "status": True,
                "data": {
                    "id": 613,
                    "process_number": 185,
                    "company_id": 6,
                    "status": "pending",
                },
            }
        )
        self.assertEqual(meta["process_number"], 185)
        self.assertEqual(meta["process_id"], 613)
        self.assertEqual(meta["company_id"], 6)
        self.assertEqual(
            extract_process_number(
                {"data": {"id": 613, "process_number": 185, "company_id": 6}}
            ),
            185,
        )

    def test_does_not_treat_global_id_as_process_number(self):
        self.assertIsNone(
            extract_process_number({"data": {"id": 613, "status": "pending"}})
        )


class TestCreateProcessAuth(unittest.TestCase):
    def test_uses_oauth_cookie_context(self):
        token = auth_context.set_auth_context(username="alice", session_cookie="abc123")
        try:
            client = FacturiaApiClient(base_url="https://facturia-staging.sudata.co")
            session = mock.MagicMock()
            client.session = session
            resp = mock.MagicMock()
            resp.status_code = 200
            resp.content = b'{"status":true,"data":{"process_number":9}}'
            resp.json.return_value = {
                "status": True,
                "data": {"process_number": 9, "status": "pending", "files_count": 1},
            }
            session.post.return_value = resp

            out = client.create_process(
                description="test",
                filename="factura.jpg",
                content=b"\xff\xd8\xff" + b"0" * 100,
                content_type="image/jpeg",
            )
            self.assertEqual(extract_process_number(out), 9)
            kwargs = session.post.call_args.kwargs
            self.assertEqual(kwargs["headers"]["Cookie"], "ci_session=abc123")
            self.assertEqual(kwargs["data"]["description"], "test")
            self.assertEqual(kwargs["files"][0][0], "files[]")
        finally:
            auth_context.reset_auth_context(token)

    def test_rejects_bad_extension(self):
        token = auth_context.set_auth_context(session_cookie="x")
        try:
            client = FacturiaApiClient(base_url="https://facturia-staging.sudata.co")
            with self.assertRaises(FacturiaApiError):
                client.create_process(
                    description="t", filename="x.gif", content=b"12345"
                )
        finally:
            auth_context.reset_auth_context(token)


class TestUploadTool(unittest.TestCase):
    def test_upload_with_base64_no_wait(self):
        png_b64 = base64.b64encode(b"\x89PNG" + b"0" * 80).decode()
        with mock.patch.object(mcp_server, "_facturia_api") as api_factory:
            api = mock.MagicMock()
            api.base_url = "https://facturia-staging.sudata.co"
            api.create_process.return_value = {
                "status": True,
                "message": "Proceso en ejecución...",
                "data": {"process_number": 77, "status": "pending", "files_count": 1},
            }
            api_factory.return_value = api
            result = mcp_server.tool_upload_invoice_process(
                description="MCP test",
                file_base64=png_b64,
                filename="factura.png",
                wait_seconds=0,
            )
        self.assertTrue(result["ok"])
        self.assertEqual(result["process_number"], 77)
        self.assertFalse(result["ready"])


class TestCreateArcaProcess(unittest.TestCase):
    def test_posts_dates_and_cuit_with_oauth_cookie(self):
        token = auth_context.set_auth_context(username="alice", session_cookie="abc123")
        try:
            client = FacturiaApiClient(base_url="https://facturia.sudata.co")
            session = mock.MagicMock()
            client.session = session
            resp = mock.MagicMock()
            resp.status_code = 200
            resp.content = b"{}"
            resp.json.return_value = {
                "status": True,
                "data": {"process_number": 42, "status": "pending"},
            }
            session.post.return_value = resp
            out = client.create_arca_process(
                fecha_desde="2026-06-19",
                fecha_hasta="19/11/2026",
                cuit_delegado="20-42263226-4",
            )
            self.assertEqual(extract_process_number(out), 42)
            kwargs = session.post.call_args.kwargs
            self.assertEqual(kwargs["headers"]["Cookie"], "ci_session=abc123")
            self.assertEqual(
                kwargs["json"],
                {
                    "fecha_desde": "2026-06-19",
                    "fecha_hasta": "2026-11-19",
                    "cuit_delegado": "20422632264",
                },
            )
            self.assertTrue(session.post.call_args.args[0].endswith("/api/process/arca"))
        finally:
            auth_context.reset_auth_context(token)

    def test_rejects_bad_date(self):
        token = auth_context.set_auth_context(session_cookie="x")
        try:
            client = FacturiaApiClient(base_url="https://facturia.sudata.co")
            with self.assertRaises(FacturiaApiError):
                client.create_arca_process(fecha_desde="19-06-2026", fecha_hasta="19/11/2026")
        finally:
            auth_context.reset_auth_context(token)


class TestValidatedCuitDelegados(unittest.TestCase):
    def test_keeps_validated_unique_digits(self):
        cuits = validated_cuit_delegados(
            [
                {"cuit_delegado": "20-42263226-4", "validado": 1},
                {"cuit_delegado": "20422632264", "validado": "1"},
                {"cuit_delegado": "30718873858", "validado": 0},
                {"cuit_delegado": "30-71887385-8", "validado": True},
            ]
        )
        self.assertEqual(cuits, ["20422632264", "30718873858"])


class TestListArcaConnections(unittest.TestCase):
    def test_gets_connections_with_oauth_cookie(self):
        token = auth_context.set_auth_context(username="alice", session_cookie="abc123")
        try:
            client = FacturiaApiClient(base_url="https://facturia.sudata.co")
            session = mock.MagicMock()
            client.session = session
            resp = mock.MagicMock()
            resp.status_code = 200
            resp.content = b"{}"
            resp.json.return_value = {
                "status": True,
                "data": [{"cuit_delegado": "20422632264", "validado": 1}],
            }
            session.get.return_value = resp
            out = client.list_arca_connections()
            self.assertEqual(out[0]["cuit_delegado"], "20422632264")
            self.assertEqual(session.get.call_args.kwargs["headers"]["Cookie"], "ci_session=abc123")
            self.assertTrue(session.get.call_args.args[0].endswith("/api/arca"))
        finally:
            auth_context.reset_auth_context(token)


class TestStartArcaTool(unittest.TestCase):
    def test_returns_process_number_without_waiting(self):
        with mock.patch.object(mcp_server, "_facturia_api") as api_factory:
            api = mock.MagicMock()
            api.base_url = "https://facturia.sudata.co"
            api.create_arca_process.return_value = {
                "status": True,
                "data": {"process_number": 88, "status": "pending"},
            }
            api.session_company_id.return_value = "37"
            api_factory.return_value = api
            result = mcp_server.tool_start_arca_process(
                fecha_desde="01/09/2026",
                fecha_hasta="30/09/2026",
                cuit_delegado="20422632264",
                wait_seconds=0,
            )
        self.assertTrue(result["ok"])
        self.assertEqual(result["process_number"], 88)
        self.assertEqual(result["empresa"], "37")
        self.assertFalse(result["ready"])
        self.assertIn("preview_invoice_match", result["next_step"])
        self.assertIn("SIN destination", result["next_step"])
        self.assertIn("holistor", result["next_step"])
        self.assertIn("no lo trates como terminado", result["next_step"].lower())
        self.assertIn("no preguntes el destino todavía", result["next_step"].lower())
        self.assertNotIn("proceso arca 88 listo", result["next_step"].lower())
        api.create_arca_process.assert_called_once()
        api.list_arca_connections.assert_not_called()
        api.session_company_id.assert_called_once()

    def test_fills_cuit_from_single_validated_connection(self):
        with mock.patch.object(mcp_server, "_facturia_api") as api_factory:
            api = mock.MagicMock()
            api.base_url = "https://facturia.sudata.co"
            api.list_arca_connections.return_value = [
                {"cuit_delegado": "20-42263226-4", "validado": 1},
            ]
            api.list_process_records.return_value = []
            api.create_arca_process.return_value = {
                "status": True,
                "data": {"process_number": 91, "status": "pending"},
            }
            api.session_company_id.return_value = "37"
            api_factory.return_value = api
            result = mcp_server.tool_start_arca_process(
                fecha_desde="01/02/2026",
                fecha_hasta="01/04/2026",
                wait_seconds=0,
            )
        self.assertTrue(result["ok"])
        self.assertEqual(result["process_number"], 91)
        api.list_arca_connections.assert_called_once()
        api.create_arca_process.assert_called_once_with(
            fecha_desde="2026-02-01",
            fecha_hasta="2026-04-01",
            cuit_delegado="20422632264",
        )

    def test_returns_candidates_when_several_connections(self):
        with mock.patch.object(mcp_server, "_facturia_api") as api_factory:
            api = mock.MagicMock()
            api.list_arca_connections.return_value = [
                {"cuit_delegado": "20422632264", "validado": 1},
                {"cuit_delegado": "30718873858", "validado": 1},
            ]
            api_factory.return_value = api
            result = mcp_server.tool_start_arca_process(
                fecha_desde="01/02/2026",
                fecha_hasta="01/04/2026",
            )
        self.assertFalse(result["ok"])
        self.assertEqual(result["candidates"], ["20422632264", "30718873858"])
        api.create_arca_process.assert_not_called()

    def test_errors_when_no_validated_connection(self):
        with mock.patch.object(mcp_server, "_facturia_api") as api_factory:
            api = mock.MagicMock()
            api.list_arca_connections.return_value = [
                {"cuit_delegado": "20422632264", "validado": 0},
            ]
            api_factory.return_value = api
            result = mcp_server.tool_start_arca_process(
                fecha_desde="01/02/2026",
                fecha_hasta="01/04/2026",
            )
        self.assertFalse(result["ok"])
        self.assertIn("no hay conexión", result["error"].lower())
        api.create_arca_process.assert_not_called()


class TestSessionCompany(unittest.TestCase):
    def test_reads_company_from_userdata(self):
        token = auth_context.set_auth_context(session_cookie="abc")
        try:
            client = FacturiaApiClient(base_url="https://facturia.sudata.co")
            session = mock.MagicMock()
            client.session = session
            resp = mock.MagicMock()
            resp.status_code = 200
            resp.content = b"{}"
            resp.json.return_value = {
                "status": True,
                "data": {"user_name": "estudiosigma", "company_id": "37"},
            }
            session.get.return_value = resp
            self.assertEqual(client.session_company_id(), "37")
            self.assertTrue(session.get.call_args.args[0].endswith("/api/users/getuserdata"))
        finally:
            auth_context.reset_auth_context(token)


class TestFacturiaArcaRows(unittest.TestCase):
    def test_header_only_factura_becomes_one_row(self):
        record = {
            "process_number": "11",
            "json_data": {
                "facturas": [
                    {
                        "json": {
                            "factura": {
                                "numero_factura": "0003-00019990",
                                "fecha": "01/07/2026",
                                "tipo_comprobante": "B",
                                "subtotal": 0.0,
                                "iva_total": 0.0,
                                "total": 211981.51,
                                "items": [],
                                "proveedor": {"razon_social": "CHJ SA", "cuit": "30717025055"},
                            }
                        }
                    }
                ]
            },
        }
        rows = rows_from_facturia_record(record)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["cuit_proveedor"], "30717025055")
        self.assertEqual(rows[0]["__fac_total"], 211981.51)
        self.assertEqual(rows[0]["partner_id"], "CHJ SA")
        self.assertEqual(rows[0]["invoice_date"], "01/07/2026")


class TestHolistorSkipsMatchingDb(unittest.TestCase):
    def test_wait_ready_from_facturia_without_mysql(self):
        row = {
            "invoice_date": "01/07/2026",
            "partner_id": "CHJ SA",
            "l10n_latam_document_number": "0003-00019990",
        }
        with mock.patch(
            "facturia_matching.mcp.tools_upload.facturia_process_view",
            return_value={"status": "success", "rows": [row], "record": {}, "records": []},
        ), mock.patch("facturia_matching.mcp.tools_upload._api") as api:
            out = mcp_server.tool_wait_process_ready("13", timeout_seconds=5)
        self.assertTrue(out["ready"], out)
        self.assertEqual(out["row_count"], 1)
        api.assert_not_called()

    def test_partial_status_asks_to_wait_and_skips_matching(self):
        record = {"process_number": "269", "status": "partial", "json_data": {}}
        facturia = mock.MagicMock()
        facturia.list_process_records.return_value = [record]
        with mock.patch(
            "facturia_matching.mcp.tools_upload.resolve_session_empresa",
            return_value="1",
        ), mock.patch(
            "facturia_matching.mcp.tools_upload._facturia_api",
            return_value=facturia,
        ), mock.patch("facturia_matching.mcp.tools_upload._api") as matching:
            matching.return_value.get_proceso.return_value = {
                "rows": [],
                "found": True,
                "empresa": "1",
            }
            out = mcp_server.tool_wait_process_ready(
                "269", timeout_seconds=5, poll_seconds=2
            )
        self.assertTrue(out["ok"], out)
        self.assertFalse(out["ready"])
        self.assertEqual(out["facturia_status"], "partial")
        self.assertIn("partial", out["error"])
        self.assertIn("esperar", out["error"].lower())
        self.assertIn("success", out["error"])
        self.assertNotEqual(out["error"], "proceso sin filas aún")
        self.assertIn("No vuelvas a llamar", out["next_step"])
        self.assertEqual(out["attempts"], 1)
        matching.return_value.get_proceso.assert_called()

    def test_partial_with_invoices_is_ready(self):
        record = {
            "process_number": "270",
            "status": "partial",
            "json_data": {
                "facturas": [
                    {
                        "json": {
                            "factura": {
                                "numero_factura": "0001-00000002",
                                "fecha": "01/10/2026",
                                "total": 20,
                                "proveedor": {
                                    "razon_social": "ACME",
                                    "cuit": "30717025055",
                                },
                            }
                        }
                    }
                ]
            },
        }
        facturia = mock.MagicMock()
        facturia.list_process_records.return_value = [record]
        with mock.patch(
            "facturia_matching.mcp.tools_upload.resolve_session_empresa",
            return_value="1",
        ), mock.patch(
            "facturia_matching.mcp.tools_upload._facturia_api",
            return_value=facturia,
        ), mock.patch("facturia_matching.mcp.tools_upload._api") as matching:
            out = mcp_server.tool_wait_process_ready("270", timeout_seconds=5)
        self.assertTrue(out["ready"], out)
        self.assertEqual(out["facturia_status"], "partial")
        self.assertEqual(out["row_count"], 1)
        self.assertIn("preview_invoice_match", out["next_step"])
        self.assertIn("SIN destination", out["next_step"])
        self.assertIn("odoo", out["next_step"])
        self.assertNotIn("esperar", (out.get("error") or "").lower())
        matching.assert_not_called()

    def test_partial_without_list_json_uses_matching_rows(self):
        record = {"process_number": "270", "status": "pending", "json_data": {}}
        facturia = mock.MagicMock()
        facturia.list_process_records.return_value = [record]
        with mock.patch(
            "facturia_matching.mcp.tools_upload.resolve_session_empresa",
            return_value="1",
        ), mock.patch(
            "facturia_matching.mcp.tools_upload._facturia_api",
            return_value=facturia,
        ), mock.patch("facturia_matching.mcp.tools_upload._api") as matching:
            matching.return_value.get_proceso.return_value = {
                "rows": [{"invoice_date": "01/10/2026", "partner_id": "ACME"}],
                "found": True,
                "empresa": "1",
            }
            out = mcp_server.tool_wait_process_ready("270", timeout_seconds=5)
        self.assertTrue(out["ready"], out)
        self.assertEqual(out["row_count"], 1)
        self.assertEqual(out["facturia_status"], "pending")
        matching.return_value.get_proceso.assert_called()

    def test_success_with_rows_skips_matching(self):
        record = {
            "process_number": "270",
            "status": "success",
            "json_data": {
                "facturas": [
                    {
                        "json": {
                            "factura": {
                                "numero_factura": "0001-00000001",
                                "fecha": "01/10/2026",
                                "total": 10,
                                "proveedor": {
                                    "razon_social": "ACME",
                                    "cuit": "30717025055",
                                },
                            }
                        }
                    }
                ]
            },
        }
        facturia = mock.MagicMock()
        facturia.list_process_records.return_value = [record]
        with mock.patch(
            "facturia_matching.mcp.tools_upload.resolve_session_empresa",
            return_value="1",
        ), mock.patch(
            "facturia_matching.mcp.tools_upload._facturia_api",
            return_value=facturia,
        ), mock.patch("facturia_matching.mcp.tools_upload._api") as matching:
            out = mcp_server.tool_wait_process_ready("270", timeout_seconds=5)
        self.assertTrue(out["ready"], out)
        self.assertEqual(out["facturia_status"], "success")
        self.assertEqual(out["row_count"], 1)
        self.assertIn("preview_invoice_match", out["next_step"])
        self.assertIn("SIN destination", out["next_step"])
        self.assertIn("odoo", out["next_step"])
        self.assertNotIn("127.0.0.1", out.get("error") or "")
        matching.assert_not_called()
        facturia.list_process_records.assert_called_once()

    def test_success_without_parsed_rows_does_not_blame_matching(self):
        record = {
            "process_number": "270",
            "status": "success",
            "json_data": {"facturas": [{}]},
        }
        facturia = mock.MagicMock()
        facturia.list_process_records.return_value = [record]
        with mock.patch(
            "facturia_matching.mcp.tools_upload.resolve_session_empresa",
            return_value="1",
        ), mock.patch(
            "facturia_matching.mcp.tools_upload._facturia_api",
            return_value=facturia,
        ), mock.patch("facturia_matching.mcp.tools_upload._api") as matching:
            matching.return_value.get_proceso.return_value = {
                "rows": [{"invoice_date": "25/08/2026", "partner_id": "Cetrogar"}],
                "found": True,
                "company_id": 1,
                "empresa": "1",
            }
            out = mcp_server.tool_wait_process_ready("270", timeout_seconds=5)
        self.assertTrue(out["ready"], out)
        self.assertEqual(out["facturia_status"], "success")
        self.assertEqual(out["row_count"], 1)
        self.assertNotIn("esperar", out.get("message", "").lower())
        self.assertNotIn("error", out)
        facturia.list_process_records.assert_called_once()
        matching.return_value.get_proceso.assert_called()

    def test_preview_odoo_prefers_matching_rows(self):
        listed = {
            "__comprobante_idx": 0,
            "partner_id": "BAI Logistica S.A.",
            "l10n_latam_document_number": "00038-00156733",
            "invoice_date": "10/10/2026",
            "__fac_total": "10",
        }
        matched = {
            "__comprobante_idx": 0,
            "partner_id": "1177",
            "journal_id": "8",
            "l10n_latam_document_number": "00038-00156733",
            "invoice_date": "10/10/2026",
            "invoice_line_ids/name": "Flete",
            "invoice_line_ids/account_id": "147",
            "__fac_total": "10",
        }
        with mock.patch(
            "facturia_matching.mcp.session_company.session_company_id",
            return_value="1",
        ), mock.patch(
            "facturia_matching.mcp.tools_upload.facturia_process_view",
            return_value={"status": "success", "rows": [listed], "record": {}, "records": []},
        ), mock.patch("facturia_matching.mcp.tools_upload._api") as api, mock.patch(
            "facturia_matching.mcp.server._resolve_preview_labels", return_value={}
        ):
            api.return_value.get_proceso.return_value = {
                "rows": [matched],
                "found": True,
                "empresa": "1",
                "company_id": 1,
            }
            out = mcp_server.tool_preview_invoice_match("124", destination="odoo")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["row_count"], 1)
        self.assertEqual(out["summary"]["comprobantes"][0]["proveedor_id"], "1177")
        api.return_value.get_proceso.assert_called()

    def test_preview_holistor_skips_mysql(self):
        row = {
            "__comprobante_idx": 0,
            "partner_id": "CHJ SA",
            "l10n_latam_document_number": "0003-00019990",
            "invoice_date": "01/07/2026",
            "__fac_total": "211981.51",
        }
        with mock.patch(
            "facturia_matching.mcp.session_company.session_company_id",
            return_value="37",
        ), mock.patch(
            "facturia_matching.mcp.tools_upload.facturia_process_view",
            return_value={"status": "success", "rows": [row], "record": {}, "records": []},
        ), mock.patch("facturia_matching.mcp.tools_preview._api") as api:
            out = mcp_server.tool_preview_invoice_match("13", destination="holistor")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["row_count"], 1)
        self.assertEqual(out["empresa"], "37")
        api.assert_not_called()

    def test_preview_success_without_list_rows_reads_matching(self):
        with mock.patch(
            "facturia_matching.mcp.session_company.session_company_id",
            return_value="1",
        ), mock.patch(
            "facturia_matching.mcp.tools_upload.facturia_process_view",
            return_value={
                "status": "success",
                "rows": [],
                "record": {"process_number": "270", "status": "success"},
                "records": [],
            },
        ), mock.patch("facturia_matching.mcp.tools_upload._api") as api:
            api.return_value.get_proceso.return_value = {
                "rows": [
                    {"invoice_date": "25/08/2026", "partner_id": "Cetrogar"},
                    {"invoice_date": "27/08/2026", "partner_id": "Bellini"},
                ],
                "found": True,
                "empresa": "1",
                "company_id": 1,
            }
            out = mcp_server.tool_preview_invoice_match("270", destination="odoo")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["row_count"], 2)
        self.assertEqual(out["destination"], "odoo")
        self.assertNotIn("empresa_profile", str(out))
        api.return_value.get_proceso.assert_called()

    def test_does_not_borrow_another_companys_process(self):
        facturia = mock.MagicMock()
        facturia.list_process_records.return_value = []
        seen = []

        def get_proceso(pn, empresa=None, **kwargs):
            del pn, kwargs
            seen.append(empresa)
            return {"rows": [], "found": False}

        with mock.patch(
            "facturia_matching.mcp.tools_upload.resolve_session_empresa",
            return_value="37",
        ), mock.patch(
            "facturia_matching.mcp.tools_upload._facturia_api",
            return_value=facturia,
        ), mock.patch("facturia_matching.mcp.tools_upload._api") as matching:
            matching.return_value.get_proceso.side_effect = get_proceso
            out = mcp_server.tool_wait_process_ready("270", timeout_seconds=5, poll_seconds=2)
        self.assertFalse(out["ready"])
        self.assertEqual(set(seen), {"37"})

    def test_odoo_preview_for_unmapped_company_does_not_leak_config(self):
        with mock.patch(
            "facturia_matching.mcp.session_company.session_company_id",
            return_value="37",
        ), mock.patch(
            "facturia_matching.mcp.tools_upload.facturia_process_view",
            return_value={"status": "", "rows": [], "record": None, "records": []},
        ), mock.patch("facturia_matching.mcp.tools_upload._api") as api:
            api.return_value.get_proceso.return_value = {
                "rows": [{"invoice_date": "25/08/2026"}],
                "found": True,
                "empresa": "37",
                "company_id": 37,
            }
            out = mcp_server.tool_preview_invoice_match("270", destination="odoo")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["row_count"], 1)
        self.assertNotIn("preview_id", out)
        blob = str(out)
        self.assertNotIn("empresa_profile", blob)
        self.assertNotIn("EMPRESA_ODOO", blob)
        self.assertIn("csv", out["next_step"])


def _sheet_values(content: bytes) -> list:
    from io import BytesIO

    from openpyxl import load_workbook

    book = load_workbook(BytesIO(content))
    return [[cell.value for cell in row] for row in book.active.iter_rows()]


class TestHolistorDownloadLink(unittest.TestCase):
    def setUp(self):
        from facturia_matching.mcp.holistor_download import clear_short_links

        clear_short_links()

    def _sample_rows(self):
        return [
            {
                "Fecha": "30/09/2026",
                "Orden": 1,
                "Leyenda": "Compras ARCA septiembre 2026",
                "Número Asiento": 1,
                "Tipo Cód.": "HIVC",
                "Cuenta Cód.": "1.1.5.01.000",
                "Debe": "174.309,84",
                "Haber": "",
            },
            {
                "Fecha": "30/09/2026",
                "Orden": 2,
                "Leyenda": "Compras ARCA septiembre 2026",
                "Número Asiento": 1,
                "Tipo Cód.": "HIVC",
                "Cuenta Cód.": "2.1.1.01.001",
                "Debe": "",
                "Haber": "174.309,84",
            },
        ]

    def test_link_downloads_xlsx_more_than_once(self):
        from datetime import date
        from io import BytesIO

        from fastapi.testclient import TestClient
        from openpyxl import load_workbook

        from facturia_matching.main import app
        from facturia_matching.mcp.holistor_download import publish_xlsx

        link = publish_xlsx(
            b"",
            "holistor_asientos.xlsx",
            sheet_rows=self._sample_rows(),
        )
        self.assertNotIn("download_ttl_seconds", link)
        url = link["download_url"]
        self.assertIn("/api/holistor/asientos/d/", url)
        # URL corta: sin JWT enorme en el path
        short_tail = url.split("/api/holistor/asientos/d/", 1)[1]
        self.assertLess(len(short_tail), 40)
        self.assertNotIn(".", short_tail)
        path = url[url.index("/api/holistor/") :]
        client = TestClient(app)
        first = client.get(path)
        second = client.get(path)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertIn("spreadsheetml", first.headers["content-type"])
        self.assertIn("attachment", first.headers["content-disposition"])
        self.assertTrue(first.content.startswith(b"PK"))

        self.assertEqual(_sheet_values(first.content), _sheet_values(second.content))

        # Holistor Validar: fecha Excel, cuenta sin puntos, montos numéricos ≥ 0
        # (no volcar as_dict crudo: fecha texto / 1.1.5… / "174.309,84").
        wb = load_workbook(BytesIO(first.content))
        ws = wb["Asientos"]
        self.assertEqual(ws.cell(2, 1).value.date(), date(2026, 9, 30))
        self.assertEqual(ws.cell(2, 1).number_format, "DD/MM/YYYY")
        self.assertEqual(ws.cell(2, 6).value, "11501000")
        self.assertEqual(ws.cell(2, 7).value, 174309.84)
        self.assertIsNone(ws.cell(2, 8).value)
        self.assertEqual(ws.cell(3, 6).value, "21101001")
        self.assertEqual(ws.cell(3, 8).value, 174309.84)
        self.assertEqual(ws.cell(2, 2).value, 1)
        self.assertEqual(ws.cell(3, 2).value, 1)
        self.assertEqual(ws.cell(2, 4).value, 1)
        self.assertEqual(ws.cell(3, 4).value, 1)

    def test_long_token_route_still_works(self):
        """Compat: GET /api/holistor/asientos/{token} con JWT largo."""
        import time

        from fastapi.testclient import TestClient

        from facturia_matching.main import app
        from facturia_matching.mcp.holistor_download import (
            _LINK_TTL_SEC,
            _sheet_rows,
            register_short_link,
        )
        from facturia_matching.mcp.oauth_as import sign_payload

        rows = _sheet_rows(self._sample_rows())
        token = sign_payload(
            {
                "typ": "holistor_xlsx",
                "fn": "holistor_asientos.xlsx",
                "rows": rows,
                "exp": int(time.time()) + _LINK_TTL_SEC,
            }
        )
        # No registrar short: la ruta larga debe bastar sola.
        self.assertGreater(len(token), 80)
        client = TestClient(app)
        resp = client.get(f"/api/holistor/asientos/{token}")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content.startswith(b"PK"))
        # short desconocido → 404
        miss = client.get("/api/holistor/asientos/d/does-not-exist")
        self.assertEqual(miss.status_code, 404)
        # registrar y bajar por corto
        sid = register_short_link(token)
        short = client.get(f"/api/holistor/asientos/d/{sid}")
        self.assertEqual(short.status_code, 200)
        # Por contenido: el zip del XLSX lleva la hora y los bytes pueden diferir.
        self.assertEqual(_sheet_values(short.content), _sheet_values(resp.content))


class TestProcessListShape(unittest.TestCase):
    def test_rows_nested_under_data(self):
        rows = _process_list_rows(
            {"data": {"Rows": [{"process_number": 270, "status": "success"}]}}
        )
        self.assertEqual(rows[0]["process_number"], 270)

    def test_rows_under_processes_and_stringified_data(self):
        nested = _process_list_rows(
            {"result": {"processes": [{"process_number": 270, "status": "success"}]}}
        )
        self.assertEqual(nested[0]["process_number"], 270)
        encoded = _process_list_rows(
            {"data": '[{"processNumber": 270, "status": "success"}]'}
        )
        self.assertEqual(encoded[0]["processNumber"], 270)

    def test_process_number_alias(self):
        self.assertTrue(
            record_matches_process_number(
                {"processNumber": 270, "status": "success"}, "270"
            )
        )


class TestMissingListUsesMatchingRows(unittest.TestCase):
    def test_wait_ready_when_list_omits_process(self):
        facturia = mock.MagicMock()
        facturia.list_process_records.return_value = []
        matching = mock.MagicMock()
        matching.get_proceso.return_value = {
            "rows": [{"invoice_date": "01/10/2026", "partner_id": "ACME"}]
        }
        with mock.patch(
            "facturia_matching.mcp.tools_upload.resolve_session_empresa",
            return_value="1",
        ), mock.patch(
            "facturia_matching.mcp.tools_upload._facturia_api",
            return_value=facturia,
        ), mock.patch(
            "facturia_matching.mcp.tools_upload._api",
            return_value=matching,
        ):
            out = mcp_server.tool_wait_process_ready(
                "270", timeout_seconds=5, poll_seconds=1
            )
        self.assertTrue(out["ready"], out)
        self.assertEqual(out["row_count"], 1)
        matching.get_proceso.assert_called()

    def test_second_list_call_finds_process_missing_from_first_page(self):
        record = {
            "process_number": "270",
            "status": "success",
            "json_data": {
                "facturas": [
                    {
                        "json": {
                            "factura": {
                                "numero_factura": "0001-00000001",
                                "fecha": "01/10/2026",
                                "total": 10,
                                "proveedor": {"razon_social": "ACME", "cuit": "30717025055"},
                            }
                        }
                    }
                ]
            },
        }
        facturia = mock.MagicMock()
        facturia.list_process_records.side_effect = [[], [record]]
        with mock.patch(
            "facturia_matching.mcp.tools_upload.resolve_session_empresa",
            return_value="1",
        ), mock.patch(
            "facturia_matching.mcp.tools_upload._facturia_api",
            return_value=facturia,
        ), mock.patch("facturia_matching.mcp.tools_upload._api") as matching:
            out = mcp_server.tool_wait_process_ready("270")
        self.assertTrue(out["ready"], out)
        self.assertEqual(out["row_count"], 1)
        self.assertEqual(facturia.list_process_records.call_count, 2)
        matching.assert_not_called()

    def test_missing_process_is_not_pending_ocr(self):
        facturia = mock.MagicMock()
        facturia.list_process_records.return_value = []
        matching = mock.MagicMock()
        matching.get_proceso.return_value = {
            "rows": [],
            "found": False,
            "message": "Ese proceso no está en esa empresa.",
            "empresa": "37",
        }
        with mock.patch(
            "facturia_matching.mcp.tools_upload.resolve_session_empresa",
            return_value="37",
        ), mock.patch(
            "facturia_matching.mcp.tools_upload._facturia_api",
            return_value=facturia,
        ), mock.patch(
            "facturia_matching.mcp.tools_upload._api",
            return_value=matching,
        ):
            out = mcp_server.tool_wait_process_ready("270")
        self.assertFalse(out["ready"])
        self.assertIn("no está", out["error"])
        self.assertNotIn("sin filas", out["error"])
        self.assertNotIn("todavía no devolvió", out["next_step"])
        self.assertIn("No es el OCR", out["next_step"])

    def test_loopback_get_proceso_does_not_http(self):
        session = mock.Mock()
        client = MatchingApiClient(base_url="http://127.0.0.1:8080", session=session)
        with mock.patch.object(
            client, "_get_proceso_local", return_value={"rows": [{"a": 1}]}
        ) as local:
            out = client.get_proceso("270")
        local.assert_called_once()
        session.get.assert_not_called()
        self.assertEqual(out["rows"][0]["a"], 1)


class TestLoopbackSkipsSelfHttp(unittest.TestCase):
    def _client(self, base="http://127.0.0.1:8080"):
        session = mock.Mock()
        return MatchingApiClient(base_url=base, session=session), session

    def test_import_put_and_search_stay_in_process(self):
        client, session = self._client()
        with mock.patch(
            "facturia_matching.api.route_odoo.odoo_import",
            return_value={"ok": True, "created": []},
        ) as import_route, mock.patch(
            "facturia_matching.api.route_proceso.put_proceso_conversion",
            return_value={"ok": True},
        ) as put_route, mock.patch(
            "facturia_matching.api.route_meta.api_partners_search",
            return_value={"proveedores": []},
        ) as search_route, mock.patch(
            "facturia_matching.export.csv_export.build_csv_bytes",
            return_value=b"a,b\n",
        ), mock.patch(
            "facturia_matching.api.route_padron_excel.export_holistor_asiento_parts",
            return_value=({"lines": []}, None, "application/json", {}),
        ):
            self.assertTrue(client.import_odoo([{"a": 1}], empresa="1")["ok"])
            self.assertTrue(client.put_conversion("9", [{"a": 1}], empresa="1")["ok"])
            self.assertEqual(client.search_partners("acme")["proveedores"], [])
            self.assertIn("a,b", client.export_csv([{"a": 1}]))
            payload, raw, _ctype = client.holistor_asientos([{"a": 1}], fmt="json")
        import_route.assert_called_once()
        put_route.assert_called_once()
        search_route.assert_called_once()
        session.post.assert_not_called()
        session.put.assert_not_called()
        session.get.assert_not_called()
        self.assertEqual(payload["lines"], [])
        self.assertIsNone(raw)

    def test_remote_import_still_uses_http(self):
        client, session = self._client("https://matching.example")
        resp = mock.Mock(status_code=200, content=b"{}")
        resp.json.return_value = {"ok": True}
        session.post.return_value = resp
        with mock.patch("facturia_matching.api.route_odoo.odoo_import") as route:
            out = client.import_odoo([{"a": 1}], empresa="1")
        route.assert_not_called()
        session.post.assert_called_once()
        self.assertTrue(out["ok"])


if __name__ == "__main__":
    unittest.main()
