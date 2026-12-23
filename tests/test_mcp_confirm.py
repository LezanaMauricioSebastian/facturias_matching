"""Confirmation gate for Facturia MCP (no live Odoo / matching UI)."""

from __future__ import annotations

import os
import time
import unittest
from unittest import mock

from facturia_matching.mcp.confirm import ConfirmStore, ConfirmationError
from facturia_matching.mcp.facturia_client import extract_init_callback
from facturia_matching.mcp.preview import build_match_preview
from facturia_matching.mcp import server as mcp_server


def _sample_rows():
    return [
        {
            "__comprobante_idx": 0,
            "partner_id": "42",
            "CUIT": "30-11111111-1",
            "l10n_latam_document_number": "00001-00001234",
            "l10n_latam_document_type_id": "1",
            "invoice_date": "2026-01-15",
            "invoice_date_due": "2026-01-31",
            "journal_id": "10",
            "__fac_subtotal": "1000",
            "__fac_iva_monto": "210",
            "__oc_name": "P001",
            "invoice_line_ids/name": "Servicio",
            "invoice_line_ids/product_id": "740",
            "invoice_line_ids/account_id": "147",
            "invoice_line_ids/quantity": "1",
            "invoice_line_ids/price_unit": "1000",
            "iva_pct": "21",
        }
    ]


class TestMatchPreview(unittest.TestCase):
    def test_ready(self):
        summary = build_match_preview(
            _sample_rows(), process_number="42", odoo_profile="aliare"
        )
        self.assertTrue(summary["ready_for_draft_import"])
        self.assertEqual(summary["comprobante_count"], 1)
        self.assertEqual(summary["gaps"], [])
        self.assertIn("confirm_invoice_preview", summary["ask_user"])

    def test_labels_name_and_id(self):
        from facturia_matching.mcp.preview_catalog import format_catalog_ref

        self.assertEqual(
            format_catalog_ref("740", {"740": "CREMOSO TONUTTI"}),
            "CREMOSO TONUTTI (740)",
        )
        summary = build_match_preview(
            _sample_rows(),
            process_number="42",
            options={
                "proveedores": [{"id": "42", "name": "ACME SA"}],
                "productos": [{"id": "740", "name": "Servicio Tonutti"}],
                "cuentas": [{"id": "147", "name": "Mercaderías"}],
                "journals": [{"id": "10", "name": "Compras"}],
            },
        )
        comp = summary["comprobantes"][0]
        line = comp["lineas"][0]
        self.assertEqual(line["producto"], "Servicio Tonutti (740)")
        self.assertEqual(line["cuenta"], "Mercaderías (147)")
        self.assertEqual(line["producto_id"], "740")
        self.assertEqual(comp["fecha"], "15/01/2026")
        self.assertEqual(comp["vencimiento"], "31/01/2026")
        self.assertEqual(comp["oc"], "P001")
        self.assertEqual(comp["proveedor"], "ACME SA (42)")

    def test_gaps(self):
        rows = [
            {
                "__comprobante_idx": 0,
                "partner_id": "",
                "l10n_latam_document_number": "",
                "invoice_line_ids/name": "X",
                "invoice_line_ids/product_id": "",
                "invoice_line_ids/account_id": "",
            }
        ]
        summary = build_match_preview(rows, process_number="7")
        self.assertFalse(summary["ready_for_draft_import"])
        joined = " ".join(summary["gaps"]).lower()
        self.assertIn("proveedor", joined)
        self.assertIsNone(summary["comprobantes"][0]["lineas"][0]["producto"])

    def test_iso_date_is_ready_and_shown_as_ddmmyyyy(self):
        summary = build_match_preview(_sample_rows(), process_number="42")
        comp = summary["comprobantes"][0]
        self.assertTrue(summary["ready_for_draft_import"])
        self.assertEqual(comp["fecha"], "15/01/2026")

    def test_missing_otros_blocks_ready(self):
        rows = _sample_rows()
        rows[0]["otros_impuestos_monto"] = "10"
        rows[0]["__fac_percepciones"] = [
            {
                "amount_key": "percepcion_iibb",
                "monto": "10",
                "ui_monto_key": "otros_impuestos_monto",
            }
        ]
        summary = build_match_preview(rows, process_number="42")
        self.assertFalse(summary["ready_for_draft_import"])
        joined = " ".join(summary["gaps"])
        self.assertIn("IIBB", joined)
        self.assertEqual(summary["comprobantes"][0]["otros_faltantes"], ["IIBB"])

    def test_propagated_account_is_not_a_gap(self):
        first = _sample_rows()[0]
        second = dict(first)
        second["invoice_line_ids/name"] = "Otra"
        second["invoice_line_ids/account_id"] = ""
        second["invoice_line_ids/product_id"] = ""
        summary = build_match_preview([first, second], process_number="42")
        self.assertTrue(summary["ready_for_draft_import"], summary["gaps"])
        self.assertEqual(
            summary["comprobantes"][0]["lineas"][1]["cuenta_id"], "147"
        )


class TestConfirmStore(unittest.TestCase):
    def test_requires_token_for_import(self):
        store = ConfirmStore(secret="test-secret")
        with self.assertRaises(ConfirmationError) as ctx:
            store.consume_for_import("")
        self.assertIn("confirmation_token", str(ctx.exception).lower())

    def test_happy_path_single_use(self):
        store = ConfirmStore(secret="test-secret")
        rows = _sample_rows()
        summary = build_match_preview(rows, process_number="99")
        rec = store.create_preview(
            process_number="99",
            rows=rows,
            summary=summary,
            empresa="1",
            odoo_profile="aliare",
        )
        token = store.confirm(rec.preview_id)
        self.assertTrue(token.startswith("v1."))
        bound = store.consume_for_import(token)
        self.assertEqual(bound.process_number, "99")
        self.assertEqual(bound.rows, rows)
        with self.assertRaises(ConfirmationError):
            store.consume_for_import(token)

    def test_portable_token_other_instance(self):
        """Confirm en instancia A, import en B (mismo secret) → rows_pending_reload."""
        a = ConfirmStore(secret="shared-secret")
        b = ConfirmStore(secret="shared-secret")
        rows = _sample_rows()
        rec = a.create_preview(
            process_number="42",
            rows=rows,
            summary={},
            empresa="7",
            odoo_profile="aliare",
            erp_import_id=9,
            erp_import_token="tok",
        )
        token = a.confirm(rec.preview_id)
        bound = b.consume_for_import(token)
        self.assertEqual(bound.process_number, "42")
        self.assertEqual(bound.empresa, "7")
        self.assertEqual(bound.erp_import_id, 9)
        self.assertTrue(bound.rows_pending_reload)

    def test_bound_destination_checks_signature(self):
        store = ConfirmStore(secret="test-secret")
        rec = store.create_preview(
            process_number="1", rows=_sample_rows(), summary={}
        )
        token = store.confirm(rec.preview_id)
        other = ConfirmStore(secret="test-secret")
        self.assertEqual(other.bound_destination(token), "odoo")
        parts = token.split(".")
        flipped = "0" if parts[2][-1] != "0" else "1"
        bad = f"{parts[0]}.{parts[1]}.{parts[2][:-1]}{flipped}"
        with self.assertRaises(ConfirmationError) as ctx:
            other.bound_destination(bad)
        self.assertIn("firma", str(ctx.exception).lower())

    def test_confirm_expires(self):
        store = ConfirmStore(secret="test-secret", preview_ttl_sec=60, confirm_ttl_sec=1)
        rec = store.create_preview(
            process_number="1",
            rows=_sample_rows(),
            summary={},
        )
        token = store.confirm(rec.preview_id)
        with store._lock:
            store._previews[rec.preview_id].confirmed_at = time.time() - 5
        with self.assertRaises(ConfirmationError) as ctx:
            store.consume_for_import(token)
        self.assertIn("expir", str(ctx.exception).lower())


class TestFacturiaInitExtract(unittest.TestCase):
    def test_nested_callback_token(self):
        import_id, token = extract_init_callback(
            {"data": {"import_id": "12", "callback_token": "abc"}}
        )
        self.assertEqual(import_id, 12)
        self.assertEqual(token, "abc")


class TestImportTool(unittest.TestCase):
    def test_blocks_without_token(self):
        out = mcp_server.tool_import_odoo_draft("")
        self.assertFalse(out["ok"])
        self.assertTrue(
            "confirmation_token" in out["error"].lower() or "Falta" in out["error"]
        )

    def test_uses_api_after_confirm(self):
        calls = {}

        class FakeApi:
            def import_odoo(self, rows, **kwargs):
                calls["rows"] = rows
                calls["kwargs"] = kwargs
                return {
                    "ok": True,
                    "created": [{"id": 501, "document_number": "00001-00001234", "state": "draft"}],
                    "errors": [],
                }

        with mock.patch.object(mcp_server, "_client", FakeApi()), mock.patch.object(
            mcp_server, "_store", ConfirmStore(secret="t")
        ), mock.patch(
            "facturia_matching.mcp.session_company.session_company_id",
            return_value="4",
        ), mock.patch.dict(os.environ, {"PROCESS_SCHEMA": "sudataco_facturia"}):
            rows = _sample_rows()
            rec = mcp_server._store.create_preview(
                process_number="55",
                rows=rows,
                summary=build_match_preview(rows, process_number="55"),
                empresa="1",
                odoo_profile="sudata",
                erp_import_id=99,
                erp_import_token="cb-tok",
            )
            conf = mcp_server.tool_confirm_invoice_preview(rec.preview_id)
            self.assertTrue(conf["ok"])
            out = mcp_server.tool_import_odoo_draft(conf["confirmation_token"])
            self.assertTrue(out["ok"], out)
            self.assertEqual(out["target_state"], "draft")
            self.assertTrue(out["facturia_webhook_requested"])
            self.assertNotIn("odoo_profile", calls["kwargs"])
            self.assertEqual(calls["kwargs"]["empresa"], "4")
            self.assertEqual(out["odoo_profile"], "aliare")
            self.assertEqual(out["created_ids"], [501])
            self.assertIn("501", out["message"])
            self.assertEqual(calls["kwargs"]["import_id"], 99)
            self.assertEqual(calls["kwargs"]["token"], "cb-tok")
            sent = calls["rows"]
            self.assertEqual(sent[0]["invoice_date"], "15/01/2026")
            self.assertEqual(sent[0]["partner_id"], "42")
            self.assertEqual(sent[0]["invoice_line_ids/account_id"], "147")

    def test_unmapped_company_does_not_import(self):
        class FakeApi:
            def import_odoo(self, rows, **kwargs):
                raise AssertionError("no debe importar")

        with mock.patch.object(mcp_server, "_client", FakeApi()), mock.patch.object(
            mcp_server, "_store", ConfirmStore(secret="t")
        ), mock.patch(
            "facturia_matching.mcp.session_company.session_company_id",
            return_value="99",
        ):
            rows = _sample_rows()
            rec = mcp_server._store.create_preview(
                process_number="55",
                rows=rows,
                summary=build_match_preview(rows, process_number="55"),
                empresa="99",
                odoo_profile="",
            )
            conf = mcp_server.tool_confirm_invoice_preview(rec.preview_id)
            out = mcp_server.tool_import_odoo_draft(conf["confirmation_token"])
            self.assertFalse(out["ok"])
            self.assertIn("no tiene Odoo", out["error"])
            self.assertIn("99", out["error"])
            self.assertNotIn("empresa_profile", out["error"])

    def test_update_without_created_is_not_a_new_draft(self):
        class FakeApi:
            def import_odoo(self, rows, **kwargs):
                return {
                    "ok": True,
                    "created": [],
                    "updated_taxes": [
                        {"document_number": "00001-00001234", "move_id": 88, "state": "posted"}
                    ],
                    "errors": [],
                }

        with mock.patch.object(mcp_server, "_client", FakeApi()), mock.patch.object(
            mcp_server, "_store", ConfirmStore(secret="t")
        ), mock.patch(
            "facturia_matching.mcp.session_company.session_company_id",
            return_value="1",
        ):
            rows = _sample_rows()
            rec = mcp_server._store.create_preview(
                process_number="55",
                rows=rows,
                summary=build_match_preview(rows, process_number="55"),
            )
            conf = mcp_server.tool_confirm_invoice_preview(rec.preview_id)
            out = mcp_server.tool_import_odoo_draft(conf["confirmation_token"])
            self.assertFalse(out["ok"])
            self.assertIn("88", out["error"])
            self.assertIn("posted", out["error"])
            self.assertNotIn("creado en", out["error"].lower())

    def test_import_ok_false_is_not_success(self):
        class FakeApi:
            def import_odoo(self, rows, **kwargs):
                return {
                    "ok": False,
                    "error": "00001-00001234: faltan impuestos de la factura en Otros impuestos (IIBB).",
                }

        with mock.patch.object(mcp_server, "_client", FakeApi()), mock.patch.object(
            mcp_server, "_store", ConfirmStore(secret="t")
        ), mock.patch(
            "facturia_matching.mcp.session_company.session_company_id",
            return_value="1",
        ):
            rows = _sample_rows()
            rec = mcp_server._store.create_preview(
                process_number="55",
                rows=rows,
                summary=build_match_preview(rows, process_number="55"),
            )
            conf = mcp_server.tool_confirm_invoice_preview(rec.preview_id)
            out = mcp_server.tool_import_odoo_draft(conf["confirmation_token"])
            self.assertFalse(out["ok"])
            self.assertIn("IIBB", out["error"])
            self.assertNotIn("enviado", out.get("message", "").lower())

    def test_other_instance_rejects_changed_rows(self):
        class FakeApi:
            def import_odoo(self, rows, **kwargs):
                raise AssertionError("no debe importar filas distintas a las confirmadas")

        rows = _sample_rows()
        issuer = ConfirmStore(secret="shared")
        other = ConfirmStore(secret="shared")
        rec = issuer.create_preview(
            process_number="55",
            rows=rows,
            summary={},
            empresa="1",
            odoo_profile="aliare",
        )
        token = issuer.confirm(rec.preview_id)
        with mock.patch.object(mcp_server, "_client", FakeApi()), mock.patch.object(
            mcp_server, "_store", other
        ), mock.patch(
            "facturia_matching.mcp.session_company.session_company_id",
            return_value="4",
        ), mock.patch.dict(os.environ, {"PROCESS_SCHEMA": "sudataco_facturia"}), mock.patch(
            "facturia_matching.mcp.tools_confirm._reload_proceso_rows",
            return_value=[{"invoice_date": "01/01/2020"}],
        ):
            out = mcp_server.tool_import_odoo_draft(token)
        self.assertFalse(out["ok"], out)
        self.assertIn("preview", out["error"].lower())

    def test_other_instance_imports_when_rows_match(self):
        calls = {}

        class FakeApi:
            def import_odoo(self, rows, **kwargs):
                calls["rows"] = rows
                return {
                    "ok": True,
                    "created": [{"id": 7, "document_number": "A", "state": "draft"}],
                }

        rows = _sample_rows()
        issuer = ConfirmStore(secret="shared")
        other = ConfirmStore(secret="shared")
        rec = issuer.create_preview(
            process_number="55",
            rows=rows,
            summary={},
            empresa="1",
            odoo_profile="aliare",
        )
        token = issuer.confirm(rec.preview_id)
        with mock.patch.object(mcp_server, "_client", FakeApi()), mock.patch.object(
            mcp_server, "_store", other
        ), mock.patch(
            "facturia_matching.mcp.session_company.session_company_id",
            return_value="4",
        ), mock.patch.dict(os.environ, {"PROCESS_SCHEMA": "sudataco_facturia"}), mock.patch(
            "facturia_matching.mcp.tools_confirm._reload_proceso_rows",
            return_value=rows,
        ):
            out = mcp_server.tool_import_odoo_draft(token)
        self.assertTrue(out["ok"], out)
        self.assertEqual(calls["rows"][0]["partner_id"], "42")


if __name__ == "__main__":
    unittest.main()
