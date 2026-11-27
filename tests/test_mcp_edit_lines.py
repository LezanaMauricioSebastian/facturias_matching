"""MCP tools to assign product/account on preview lines."""

from __future__ import annotations

import os
import unittest
from unittest import mock

os.environ.setdefault("FACTURIA_MCP_SECRET", "unit-test-mcp-oauth-secret")

from facturia_matching.mcp.confirm import ConfirmStore
from facturia_matching.mcp.preview import build_match_preview
from facturia_matching.mcp import server as mcp_server


def _rows():
    return [
        {
            "__comprobante_idx": 0,
            "partner_id": "1",
            "l10n_latam_document_number": "0001-1",
            "invoice_date": "2026-01-01",
            "journal_id": "10",
            "invoice_line_ids/name": "CREMOSO",
            "invoice_line_ids/product_id": "740",
            "invoice_line_ids/account_id": "147",
        },
        {
            "__comprobante_idx": 0,
            "partner_id": "1",
            "l10n_latam_document_number": "0001-1",
            "invoice_date": "2026-01-01",
            "journal_id": "10",
            "invoice_line_ids/name": "BARRA",
            "invoice_line_ids/product_id": "",
            "invoice_line_ids/account_id": "",
        },
        {
            "__comprobante_idx": 0,
            "partner_id": "1",
            "l10n_latam_document_number": "0001-1",
            "invoice_date": "2026-01-01",
            "journal_id": "10",
            "invoice_line_ids/name": "MOZA",
            "invoice_line_ids/product_id": "",
            "invoice_line_ids/account_id": "",
        },
    ]


class TestAssignLineFields(unittest.TestCase):
    def setUp(self):
        mcp_server._store = ConfirmStore(secret="unit-test-mcp-oauth-secret")

    def test_assign_product_and_fill_accounts(self):
        rows = _rows()
        summary = build_match_preview(rows, process_number="9")
        rec = mcp_server._store.create_preview(
            process_number="9", rows=rows, summary=summary, empresa="1"
        )
        with mock.patch.object(mcp_server, "_resolve_preview_labels", return_value={}), mock.patch.object(
            mcp_server, "_persist_preview_rows", return_value=None
        ):
            out = mcp_server.tool_assign_line_fields(
                rec.preview_id, line=2, product_id="900"
            )
            self.assertTrue(out["ok"], out)
            self.assertEqual(rows[1]["invoice_line_ids/product_id"], "900")

            filled = mcp_server.tool_fill_missing_accounts(
                rec.preview_id, account_id="147"
            )
            self.assertTrue(filled["ok"], filled)
            self.assertEqual(filled["lines_updated"], 2)
            self.assertEqual(rows[1]["invoice_line_ids/account_id"], "147")
            self.assertEqual(rows[2]["invoice_line_ids/account_id"], "147")
            # línea 1 ya tenía cuenta → no se toca con only_missing
            self.assertEqual(rows[0]["invoice_line_ids/account_id"], "147")

    def test_assign_otros_from_catalog(self):
        rows = _rows()
        rows[0]["otros_impuestos_monto"] = "12,50"
        rows[0]["__fac_percepciones"] = [
            {
                "amount_key": "percepcion_iibb",
                "monto": "12.50",
                "ui_monto_key": "otros_impuestos_monto",
            }
        ]
        summary = build_match_preview(rows, process_number="9")
        rec = mcp_server._store.create_preview(
            process_number="9", rows=rows, summary=summary, empresa="1"
        )

        class FakeApi:
            def get_options(self, **kwargs):
                return {
                    "otros_impuestos_options": [
                        "Percepción IIBB CABA Sufrida",
                        "Percepción IVA Sufrida",
                    ]
                }

        with mock.patch.object(mcp_server, "_api", return_value=FakeApi()), mock.patch.object(
            mcp_server, "_resolve_preview_labels", return_value={}
        ), mock.patch.object(mcp_server, "_persist_preview_rows", return_value=None):
            bad = mcp_server.tool_assign_line_fields(
                rec.preview_id, line=1, otros_impuestos="IIBB"
            )
            self.assertFalse(bad["ok"])
            self.assertIn("Percepción IIBB CABA Sufrida", bad["error"])
            self.assertIn("Percepción IIBB CABA Sufrida", bad["candidatos"])
            self.assertFalse(str(rows[0].get("otros_impuestos") or "").strip())

            out = mcp_server.tool_assign_line_fields(
                rec.preview_id,
                line=1,
                otros_impuestos="percepción iibb caba sufrida",
            )
            self.assertTrue(out["ok"], out)
            self.assertEqual(rows[0]["otros_impuestos"], "Percepción IIBB CABA Sufrida")
            self.assertEqual(out["summary"]["comprobantes"][0]["otros_faltantes"], [])


class TestAssignComprobanteHeader(unittest.TestCase):
    def setUp(self):
        mcp_server._store = ConfirmStore(secret="unit-test-mcp-oauth-secret")

    def _preview(self):
        rows = [
            {
                "__comprobante_idx": 0,
                "partner_id": "BAI Logistica S.A.",
                "journal_id": "",
                "l10n_latam_document_number": "00038-00156733",
                "invoice_date": "10/10/2026",
                "invoice_line_ids/name": "Flete",
                "invoice_line_ids/account_id": "147",
            },
            {
                "__comprobante_idx": 0,
                "partner_id": "BAI Logistica S.A.",
                "journal_id": "",
                "l10n_latam_document_number": "00038-00156733",
                "invoice_date": "10/10/2026",
                "invoice_line_ids/name": "Seguro",
                "invoice_line_ids/account_id": "147",
            },
            {
                "__comprobante_idx": 1,
                "partner_id": "OTRO",
                "journal_id": "",
                "l10n_latam_document_number": "0001-00000001",
                "invoice_date": "11/10/2026",
                "invoice_line_ids/name": "Otra",
                "invoice_line_ids/account_id": "147",
            },
        ]
        summary = build_match_preview(rows, process_number="124")
        rec = mcp_server._store.create_preview(
            process_number="124", rows=rows, summary=summary, empresa="1"
        )
        return rows, rec

    def test_assigns_partner_and_journal_on_every_line(self):
        rows, rec = self._preview()

        class FakeApi:
            def get_options(self, **kwargs):
                return {
                    "proveedores": [{"id": 1177, "name": "BAI LOGISTICA"}],
                    "journals": [{"id": 8, "name": "Compras"}],
                }

        with mock.patch.object(mcp_server, "_api", return_value=FakeApi()), mock.patch.object(
            mcp_server, "_resolve_preview_labels", return_value={}
        ), mock.patch.object(mcp_server, "_persist_preview_rows", return_value=None):
            out = mcp_server.tool_assign_comprobante_header(
                rec.preview_id,
                comprobante_idx=0,
                partner_id="BAI LOGISTICA",
                journal_id="8",
            )
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["partner_id"], "1177")
        self.assertEqual(out["journal_id"], "8")
        self.assertEqual(rows[0]["partner_id"], "1177")
        self.assertEqual(rows[1]["partner_id"], "1177")
        self.assertEqual(rows[0]["journal_id"], "8")
        self.assertEqual(rows[1]["journal_id"], "8")
        self.assertEqual(rows[2]["partner_id"], "OTRO")
        comp = out["summary"]["comprobantes"][0]
        header_gaps = " ".join(comp.get("gaps") or [])
        self.assertEqual(comp["proveedor_id"], "1177")
        self.assertEqual(comp["diario_id"], "8")
        self.assertNotIn("Sin proveedor", header_gaps)
        self.assertNotIn("Sin diario", header_gaps)

    def test_unknown_partner_writes_nothing(self):
        rows, rec = self._preview()

        class FakeApi:
            def get_options(self, **kwargs):
                return {
                    "proveedores": [{"id": 1177, "name": "BAI LOGISTICA"}],
                    "journals": [{"id": 8, "name": "Compras"}],
                }

        with mock.patch.object(mcp_server, "_api", return_value=FakeApi()), mock.patch.object(
            mcp_server, "_persist_preview_rows", return_value=None
        ):
            out = mcp_server.tool_assign_comprobante_header(
                rec.preview_id, partner_id="9999", journal_id="Compras"
            )
        self.assertFalse(out["ok"])
        self.assertEqual(rows[0]["partner_id"], "BAI Logistica S.A.")
        self.assertEqual(rows[0]["journal_id"], "")

    def test_sets_document_number_on_the_header_only(self):
        rows, rec = self._preview()
        rows[1]["l10n_latam_document_number"] = ""

        with mock.patch.object(mcp_server, "_persist_preview_rows", return_value=None):
            out = mcp_server.tool_assign_comprobante_header(
                rec.preview_id,
                comprobante_idx=0,
                document_number="99999-99999999",
            )
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["document_number"], "99999-99999999")
        self.assertEqual(rows[0]["l10n_latam_document_number"], "99999-99999999")
        self.assertEqual(rows[1]["l10n_latam_document_number"], "")
        self.assertEqual(rows[2]["l10n_latam_document_number"], "0001-00000001")
        self.assertEqual(out["summary"]["comprobantes"][0]["numero"], "99999-99999999")

    def test_rejects_a_document_number_that_is_not_afip(self):
        rows, rec = self._preview()

        with mock.patch.object(mcp_server, "_persist_preview_rows", return_value=None):
            out = mcp_server.tool_assign_comprobante_header(
                rec.preview_id, document_number="no-es-un-numero"
            )
        self.assertFalse(out["ok"])
        self.assertEqual(rows[0]["l10n_latam_document_number"], "00038-00156733")


class TestSearchCuentaFallsBackToOtros(unittest.TestCase):
    def test_zero_accounts_includes_tax_names(self):
        class FakeApi:
            def search_accounts(self, query, limit=20, empresa=None):
                return {"query": query, "count": 0, "cuentas": []}

            def get_options(self, **kwargs):
                return {
                    "otros_impuestos_options": [
                        "Percepción IIBB Chaco Sufrida",
                        "IVA 21%",
                    ]
                }

        with mock.patch(
            "facturia_matching.mcp.tools_search._odoo_company",
            return_value=("1", "default", None),
        ), mock.patch("facturia_matching.mcp.tools_search._api", return_value=FakeApi()):
            from facturia_matching.mcp.tools_search import tool_search_cuenta

            out = tool_search_cuenta("IIBB")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["count"], 0)
        self.assertEqual(out["otros_impuestos"], ["Percepción IIBB Chaco Sufrida"])
        self.assertIn("Otros impuestos", out["nota"])


class TestSearchOtrosImpuestos(unittest.TestCase):
    def test_lists_iibb_names_from_the_dropdown(self):
        class FakeApi:
            def get_options(self, **kwargs):
                return {
                    "otros_impuestos_options": [
                        "Percepción IIBB Chaco Sufrida",
                        "Percepción IIBB CABA Sufrida",
                        "Impuestos internos",
                        "IVA 21%",
                    ]
                }

        with mock.patch(
            "facturia_matching.mcp.tools_search._odoo_company",
            return_value=("1", "default", None),
        ), mock.patch("facturia_matching.mcp.tools_search._api", return_value=FakeApi()):
            from facturia_matching.mcp.tools_search import tool_search_otros_impuestos

            out = tool_search_otros_impuestos("IIBB Chaco")
            listed = tool_search_otros_impuestos("")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["nombres"], ["Percepción IIBB Chaco Sufrida"])
        self.assertEqual(out["total"], 4)
        self.assertEqual(out["coincidencias"], 1)
        self.assertEqual(listed["coincidencias"], 4)
        self.assertIn("Impuestos internos", listed["nombres"])

    def test_miss_returns_the_whole_dropdown(self):
        class FakeApi:
            def get_options(self, **kwargs):
                return {
                    "otros_impuestos_options": [
                        "Percepción IIBB Chaco Sufrida",
                        "Impuesto Interno",
                    ]
                }

        with mock.patch(
            "facturia_matching.mcp.tools_search._odoo_company",
            return_value=("1", "default", None),
        ), mock.patch("facturia_matching.mcp.tools_search._api", return_value=FakeApi()):
            from facturia_matching.mcp.tools_search import tool_search_otros_impuestos

            out = tool_search_otros_impuestos("xyz")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["coincidencias"], 0)
        self.assertEqual(
            out["nombres"],
            ["Percepción IIBB Chaco Sufrida", "Impuesto Interno"],
        )


class TestSearchDiario(unittest.TestCase):
    def test_filters_journals_by_name(self):
        class FakeApi:
            def get_options(self, **kwargs):
                return {
                    "journals": [
                        {"id": 8, "name": "Compras"},
                        {"id": 9, "name": "Banco"},
                    ]
                }

        with mock.patch(
            "facturia_matching.mcp.tools_search._odoo_company",
            return_value=("1", "default", None),
        ), mock.patch("facturia_matching.mcp.tools_search._api", return_value=FakeApi()):
            from facturia_matching.mcp.tools_search import tool_search_diario

            out = tool_search_diario("comp")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["journals"], [{"id": "8", "name": "Compras"}])


if __name__ == "__main__":
    unittest.main()
