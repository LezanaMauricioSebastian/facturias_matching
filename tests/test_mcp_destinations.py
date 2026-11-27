"""Multi-destination MCP: odoo / excel / holistor parity with matching UI."""

from __future__ import annotations

import unittest
from unittest import mock

from facturia_matching.mcp.confirm import ConfirmStore, ConfirmationError
from facturia_matching.mcp.preview import (
    DESTINATION_EXCEL,
    DESTINATION_HOLISTOR,
    DESTINATION_ODOO,
    build_match_preview,
    destination_choices,
    next_step_after_confirm,
    normalize_destination,
    parse_destination_choice,
)
from facturia_matching.mcp import server as mcp_server
from facturia_matching.mcp import tools_export
from facturia_matching.mcp import tools_preview


def _odoo_row(**extra):
    base = {
        "__comprobante_idx": 0,
        "partner_id": "ACME SA",
        "CUIT": "30-11111111-1",
        "l10n_latam_document_number": "0001-00001234",
        "invoice_date": "2026-01-15",
        "journal_id": "Compras",
        "invoice_line_ids/name": "Servicio",
        "invoice_line_ids/product_id": "PROD-1",
        "invoice_line_ids/account_id": "ACC-1",
        "invoice_line_ids/quantity": "1",
        "invoice_line_ids/price_unit": "1000",
    }
    base.update(extra)
    return base


def _excel_row(**extra):
    base = {
        "__comprobante_idx": 0,
        "partner_id": "Verdulero",
        "Nombre de Proveedor": "Verdulero",
        "__excel_proveedor": "Verdulero",
        "l10n_latam_document_number": "0001-99",
        "invoice_date": "2026-08-24",
        "__excel_concepto": "Insumos",
        "__excel_categoria": "CMV",
        "invoice_line_ids/name": "Tomate",
        "invoice_line_ids/price_unit": "62000",
        "invoice_line_ids/quantity": "1",
    }
    base.update(extra)
    return base


class TestNormalizeDestination(unittest.TestCase):
    def test_aliases(self):
        self.assertEqual(normalize_destination("pepe"), DESTINATION_EXCEL)
        self.assertEqual(normalize_destination("HOLISTOR"), DESTINATION_HOLISTOR)
        self.assertEqual(normalize_destination(None), DESTINATION_ODOO)

    def test_bad(self):
        with self.assertRaises(ValueError):
            normalize_destination("sap")


class TestPreviewGapsByDestination(unittest.TestCase):
    def test_odoo_requires_journal_not_product(self):
        rows = [
            {
                "__comprobante_idx": 0,
                "partner_id": "12",
                "l10n_latam_document_number": "00001-00000001",
                "invoice_date": "2026-01-01",
                "journal_id": "",
                "invoice_line_ids/name": "X",
                "invoice_line_ids/product_id": "",
                "invoice_line_ids/account_id": "147",
            }
        ]
        summary = build_match_preview(
            rows, process_number="1", destination=DESTINATION_ODOO
        )
        joined = " ".join(summary["gaps"]).lower()
        self.assertIn("diario", joined)
        self.assertNotIn("producto", joined)
        self.assertIsNone(summary["comprobantes"][0]["lineas"][0]["producto"])
        self.assertFalse(summary["ready_for_export"])

    def test_excel_skips_journal_requires_concepto(self):
        rows = [
            {
                "__comprobante_idx": 0,
                "partner_id": "Verdulero",
                "l10n_latam_document_number": "1",
                "invoice_date": "2026-01-01",
                "journal_id": "",
                "invoice_line_ids/name": "",
                "__excel_concepto": "",
            }
        ]
        summary = build_match_preview(
            rows, process_number="1", destination=DESTINATION_EXCEL
        )
        joined = " ".join(summary["gaps"]).lower()
        self.assertNotIn("diario", joined)
        self.assertIn("concepto", joined)

    def test_excel_ready_with_concepto(self):
        summary = build_match_preview(
            [_excel_row()], process_number="2", destination=DESTINATION_EXCEL
        )
        self.assertTrue(summary["ready_for_export"])
        self.assertEqual(summary["destination"], DESTINATION_EXCEL)

    def test_holistor_ready_without_account(self):
        rows = [
            _excel_row(
                **{
                    "invoice_line_ids/account_id": "",
                    "l10n_latam_document_type_id": "",
                    "__doc_type_label": "FACTURAS B",
                    "cuit_proveedor": "30717025055",
                    "CUIT": "",
                    "__fac_subtotal": "0",
                    "__fac_iva_monto": "0",
                    "invoice_line_ids/price_unit": "211981.51",
                }
            )
        ]
        summary = build_match_preview(
            rows, process_number="3", destination=DESTINATION_HOLISTOR
        )
        self.assertTrue(summary["ready_for_export"])
        self.assertEqual(summary["gaps"], [])
        comp = summary["comprobantes"][0]
        self.assertEqual(comp["tipo"], "FACTURAS B")
        self.assertEqual(comp["cuit"], "30717025055")
        self.assertEqual(comp["total_fac"], "211981.51")
        self.assertEqual(comp["lineas"][0]["cuenta_id"], "1.1.5.01.000")
        self.assertIn("factura B", summary["ask_user"])
        self.assertIn("No le preguntes", summary["ask_user"])


class TestConfirmNextStep(unittest.TestCase):
    def test_empty_destination_asks(self):
        out = tools_preview.tool_preview_invoice_match("10", destination="")
        self.assertTrue(out["ok"])
        self.assertTrue(out["needs_destination"])
        labels = [item["label"] for item in out["options"]]
        self.assertEqual(labels, ["Borrador en Odoo", "CSV", "Planilla", "Holistor"])
        self.assertNotIn("preview_id", out)

    def test_csv_and_planilla_share_excel_destination(self):
        self.assertEqual(parse_destination_choice("csv"), (DESTINATION_EXCEL, "export_csv"))
        self.assertEqual(
            parse_destination_choice("planilla"),
            (DESTINATION_EXCEL, "append_gastos_sheet"),
        )
        menu = destination_choices()
        self.assertEqual(len(menu["options"]), 4)

    def test_next_step_by_destination(self):
        self.assertIn("import_odoo_draft", next_step_after_confirm("odoo"))
        self.assertIn("append_gastos_sheet", next_step_after_confirm("excel"))
        self.assertIn("download_holistor_asientos", next_step_after_confirm("holistor"))

    def test_confirm_tool_returns_destination_next_step(self):
        store = ConfirmStore(secret="dest-secret")
        with mock.patch.object(mcp_server, "_store", store):
            rows = [_excel_row()]
            rec = store.create_preview(
                process_number="10",
                rows=rows,
                summary=build_match_preview(
                    rows, process_number="10", destination=DESTINATION_EXCEL
                ),
                destination=DESTINATION_EXCEL,
            )
            out = tools_preview.tool_confirm_invoice_preview(rec.preview_id)
            self.assertTrue(out["ok"])
            self.assertEqual(out["destination"], DESTINATION_EXCEL)
            self.assertIn("append_gastos_sheet", out["next_step"])


class TestDestinationGate(unittest.TestCase):
    def test_odoo_import_rejects_excel_token(self):
        store = ConfirmStore(secret="gate-secret")
        with mock.patch.object(mcp_server, "_store", store):
            rows = [_excel_row()]
            rec = store.create_preview(
                process_number="11",
                rows=rows,
                summary={},
                destination=DESTINATION_EXCEL,
            )
            token = store.confirm(rec.preview_id)
            out = tools_preview.tool_import_odoo_draft(token)
            self.assertFalse(out["ok"])
            self.assertIn("excel", out["error"].lower())

    def test_append_requires_excel(self):
        store = ConfirmStore(secret="gate-secret-2")
        with mock.patch.object(mcp_server, "_store", store):
            rows = [_odoo_row()]
            rec = store.create_preview(
                process_number="12",
                rows=rows,
                summary={},
                destination=DESTINATION_ODOO,
            )
            token = store.confirm(rec.preview_id)
            out = tools_export.tool_append_gastos_sheet(token)
            self.assertFalse(out["ok"])
            self.assertIn("odoo", out["error"].lower())

    def test_export_csv_pepe(self):
        store = ConfirmStore(secret="csv-secret")
        with mock.patch.object(mcp_server, "_store", store):
            rows = [_excel_row()]
            rec = store.create_preview(
                process_number="13",
                rows=rows,
                summary={},
                destination=DESTINATION_EXCEL,
            )
            token = store.confirm(rec.preview_id)
            out = tools_export.tool_export_csv(token)
            self.assertTrue(out["ok"], out)
            self.assertEqual(out["format"], "pepe_gastos_csv")
            self.assertIn("Proveedor", out["csv"])
            self.assertIn("Verdulero", out["csv"])

    def test_append_sheet_calls_api(self):
        store = ConfirmStore(secret="append-secret")
        calls = {}

        class FakeApi:
            def append_gastos_sheet(self, rows, **kwargs):
                calls["rows"] = rows
                calls["kwargs"] = kwargs
                return {"ok": True, "appended": len(rows), "sheet_title": "Gastos"}

        with mock.patch.object(mcp_server, "_store", store), mock.patch.object(
            mcp_server, "_client", FakeApi()
        ):
            rows = [_excel_row()]
            rec = store.create_preview(
                process_number="14",
                rows=rows,
                summary={},
                empresa="7",
                destination=DESTINATION_EXCEL,
            )
            token = store.confirm(rec.preview_id)
            out = tools_export.tool_append_gastos_sheet(token, sheet_gid="123")
            self.assertTrue(out["ok"], out)
            self.assertEqual(out["appended"], 1)
            self.assertEqual(calls["kwargs"]["company_id"], 7)
            self.assertEqual(len(calls["rows"][0]), 12)

    def test_download_holistor_calls_api(self):
        store = ConfirmStore(secret="hol-secret")

        class FakeApi:
            def holistor_asientos(self, rows, **kwargs):
                fmt = kwargs.get("fmt") or "xlsx"
                if fmt == "json":
                    return {
                        "ok": True,
                        "balanced": True,
                        "lines": [
                            {
                                "Fecha": "30/09/2026",
                                "Cuenta Cód.": "1.1.5.01.000",
                                "Debe": "10,00",
                                "Haber": "",
                            }
                        ],
                    }, None, "application/json"
                return None, b"PK\x03\x04fake", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

            @staticmethod
            def bytes_as_base64(raw: bytes) -> str:
                import base64

                return base64.b64encode(raw).decode("ascii")

        with mock.patch.object(mcp_server, "_store", store), mock.patch.object(
            mcp_server, "_client", FakeApi()
        ):
            rows = [_excel_row(**{"invoice_line_ids/account_id": "4.1.01"})]
            rec = store.create_preview(
                process_number="15",
                rows=rows,
                summary={},
                destination=DESTINATION_HOLISTOR,
            )
            token = store.confirm(rec.preview_id)
            out = tools_export.tool_download_holistor_asientos(token)
            self.assertTrue(out["ok"], out)
            self.assertTrue(out["xlsx_base64"])
            self.assertTrue(out["download_url"].endswith(".xlsx") or "/api/holistor/asientos/" in out["download_url"])
            self.assertEqual(out["destination"], DESTINATION_HOLISTOR)

    def test_portable_token_keeps_destination(self):
        a = ConfirmStore(secret="shared-dest")
        b = ConfirmStore(secret="shared-dest")
        rec = a.create_preview(
            process_number="42",
            rows=[_excel_row()],
            summary={},
            destination=DESTINATION_HOLISTOR,
        )
        token = a.confirm(rec.preview_id)
        bound = b.consume_for_import(token)
        self.assertEqual(bound.destination, DESTINATION_HOLISTOR)
        with self.assertRaises(ConfirmationError):
            b.consume_for_import(token, expected_destination=DESTINATION_ODOO)


class TestPepeMapping(unittest.TestCase):
    def test_proceso_rows_to_pepe(self):
        lists = tools_export.proceso_rows_to_pepe_lists([_excel_row()])
        self.assertEqual(len(lists), 1)
        self.assertEqual(lists[0][2], "Verdulero")  # Proveedor
        self.assertEqual(lists[0][3], "Insumos")  # Concepto


if __name__ == "__main__":
    unittest.main()
