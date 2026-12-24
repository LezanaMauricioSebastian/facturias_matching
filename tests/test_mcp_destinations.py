"""Multi-destination MCP: odoo / excel / holistor parity with matching UI."""

from __future__ import annotations

import unittest
from unittest import mock

from facturia_matching.mcp.confirm import ConfirmStore, ConfirmationError
from facturia_matching.mcp.preview import build_match_preview
from facturia_matching.mcp.preview_destinations import (
    destination_choices,
    DESTINATION_EXCEL,
    DESTINATION_HOLISTOR,
    DESTINATION_ODOO,
    next_step_after_confirm,
    normalize_destination,
    parse_destination_choice,
)
from facturia_matching.mcp.preview_table import (
    browse_process_overview,
    build_comprobantes_tabla,
    normalize_vista,
    VISTA_MES,
    VISTA_PLANO,
)
from facturia_matching.mcp import server as mcp_server
from facturia_matching.mcp import tools_export
from facturia_matching.mcp import tools_assign, tools_confirm, tools_preview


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
        self.assertIn("tabla_markdown", summary["ask_user"])
        self.assertIn("assign_comprobante_cuenta", summary["ask_user"])
        self.assertIn("armar_asiento_holistor(preview_id=", summary["ask_user"])
        self.assertIn("UNA sola llamada", summary["ask_user"])
        self.assertIn("sin year_month", summary["ask_user"])
        self.assertIn("PROHIBIDO llamar una vez por mes", summary["ask_user"])
        self.assertIn("No llames confirm_invoice_preview", summary["ask_user"])
        self.assertEqual(summary["vista"], VISTA_MES)
        self.assertIn("###", summary["tabla_markdown"])
        self.assertNotIn(
            "confirm_invoice_preview y armar_asiento_holistor",
            summary["ask_user"],
        )


class TestPreviewTablaVistas(unittest.TestCase):
    def _rows(self):
        return [
            {
                "__comprobante_idx": 0,
                "partner_id": "A SA",
                "invoice_date": "15/01/2026",
                "tipo_comprobante": "FA",
                "__fac_subtotal": "100",
                "__fac_iva_monto": "21",
                "__fac_total": "121",
                "l10n_latam_document_number": "0001-1",
            },
            {
                "__comprobante_idx": 1,
                "partner_id": "B SA",
                "invoice_date": "10/02/2026",
                "tipo_comprobante": "FB",
                "__fac_subtotal": "0",
                "__fac_iva_monto": "0",
                "__fac_total": "500",
                "l10n_latam_document_number": "0001-2",
            },
        ]

    def test_normalize_vista(self):
        self.assertEqual(normalize_vista(None), VISTA_MES)
        self.assertEqual(normalize_vista("plano"), VISTA_PLANO)
        self.assertEqual(normalize_vista("csv"), VISTA_PLANO)
        self.assertEqual(normalize_vista("por_mes"), VISTA_MES)

    def test_tabla_usa_formato_de_numeros_de_la_empresa(self):
        rows = [
            {
                "__comprobante_idx": 0,
                "partner_id": "A SA",
                "invoice_date": "2026-01-10",
                "__fac_total": "1210.5",
                "__fac_subtotal": "1000.5",
                "__fac_iva_monto": "210",
            }
        ]
        with mock.patch(
            "facturia_matching.persistence.number_format_settings.session_company_number_format",
            return_value={"decimal": ",", "thousands": "."},
        ):
            overview = browse_process_overview(rows, process_number="20")
        self.assertIn("1.000,50", overview["tabla_markdown"])
        self.assertIn("1.210,50", overview["tabla_markdown"])

    def test_tabla_por_mes_default(self):
        overview = browse_process_overview(self._rows(), process_number="20")
        self.assertEqual(overview["vista"], VISTA_MES)
        md = overview["tabla_markdown"]
        self.assertIn("### Enero 2026", md)
        self.assertIn("### Febrero 2026", md)
        self.assertIn("A SA", md)
        self.assertIn("B SA", md)
        self.assertEqual(len(overview["meses"]), 2)
        self.assertIn("conteo por mes", overview["mostrar"].lower())

    def test_tabla_plana(self):
        table = build_comprobantes_tabla(
            browse_process_overview(self._rows(), process_number="20")["comprobantes"],
            vista="plano",
        )
        self.assertEqual(table["vista"], VISTA_PLANO)
        self.assertNotIn("### Enero", table["tabla_markdown"])
        self.assertIn("A SA", table["tabla_markdown"])
        self.assertIn("B SA", table["tabla_markdown"])
        self.assertIn('vista="mes"', table["mostrar"])

    def test_empty_destination_includes_tabla(self):
        rows = self._rows()
        with mock.patch(
            "facturia_matching.mcp.tools_upload.facturia_process_view",
            return_value={"status": "success", "rows": rows, "record": {}, "records": []},
        ):
            out = tools_preview.tool_preview_invoice_match("20", destination="")
        self.assertTrue(out["ok"])
        self.assertTrue(out["needs_destination"])
        self.assertIn("tabla_markdown", out["summary"])
        self.assertIn("### Enero 2026", out["summary"]["tabla_markdown"])
        self.assertEqual(out["summary"]["vista"], VISTA_MES)

    def test_assign_comprobante_cuenta(self):
        store = ConfirmStore(secret="cuenta-secret")
        with mock.patch.object(mcp_server, "_store", store):
            rows = [
                {
                    "__comprobante_idx": 0,
                    "partner_id": "Honorarios SA",
                    "invoice_date": "2026-01-10",
                    "__fac_total": "1000",
                    "invoice_line_ids/account_id": "",
                }
            ]
            rec = store.create_preview(
                process_number="99",
                rows=rows,
                summary=build_match_preview(
                    rows, process_number="99", destination=DESTINATION_HOLISTOR
                ),
                destination=DESTINATION_HOLISTOR,
            )
            out = tools_assign.tool_assign_comprobante_cuenta(
                rec.preview_id,
                cuenta_cod="4.2.3.05.000",
                comprobante_idx=0,
                cuenta_nombre="Gastos admin",
            )
            self.assertTrue(out["ok"])
            self.assertEqual(out["comprobante_idxs"], [0])
            self.assertEqual(rec.rows[0]["cuenta_cod"], "4.2.3.05.000")
            self.assertEqual(rec.rows[0]["invoice_line_ids/account_id"], "4.2.3.05.000")
            self.assertEqual(rec.rows[0]["cuenta_nombre"], "Gastos admin")
            self.assertIn("armar_asiento_holistor", out["next_step"])


class TestConfirmNextStep(unittest.TestCase):
    def test_empty_destination_asks(self):
        row = {
            "__comprobante_idx": 0,
            "partner_id": "ACME SA",
            "l10n_latam_document_number": "0001-00000001",
            "invoice_date": "01/10/2026",
            "__fac_total": "100",
            "cuit_proveedor": "30717025055",
        }
        with mock.patch(
            "facturia_matching.mcp.tools_upload.facturia_process_view",
            return_value={"status": "success", "rows": [row], "record": {}, "records": []},
        ):
            out = tools_preview.tool_preview_invoice_match("10", destination="")
        self.assertTrue(out["ok"])
        self.assertTrue(out["needs_destination"])
        labels = [item["label"] for item in out["options"]]
        self.assertEqual(labels, ["Borrador en Odoo", "CSV", "Planilla", "Holistor"])
        self.assertNotIn("preview_id", out)
        self.assertEqual(out["process_number"], "10")
        self.assertEqual(out["summary"]["comprobante_count"], 1)
        self.assertEqual(out["summary"]["comprobantes"][0]["proveedor"], "ACME SA")
        self.assertIn("preguntá el destino", out["next_step"].lower())
        self.assertIn("destination=", out["next_step"])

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
        hol = next_step_after_confirm("holistor")
        self.assertIn("armar_asiento_holistor(preview_id=", hol)
        self.assertIn("No uses confirm_invoice_preview", hol)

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
            out = tools_confirm.tool_confirm_invoice_preview(rec.preview_id)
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
            out = tools_confirm.tool_import_odoo_draft(token)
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
        # El plan se resuelve antes de la API falsa. Sin Drive, usa el CSV local.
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

        with mock.patch.dict("os.environ", {"HOLISTOR_PLAN_SKIP_DRIVE": "1"}), mock.patch.object(
            mcp_server, "_store", store
        ), mock.patch.object(mcp_server, "_client", FakeApi()):
            rows = [_excel_row(**{"invoice_line_ids/account_id": "4.1.01"})]
            rec = store.create_preview(
                process_number="15",
                rows=rows,
                summary={},
                destination=DESTINATION_HOLISTOR,
            )
            token = store.confirm(rec.preview_id)
            out = tools_export.tool_download_holistor_asientos(token, empresa="tambo")
            self.assertTrue(out["ok"], out)
            self.assertTrue(out["xlsx_base64"])
            self.assertIn("/api/holistor/asientos/d/", out["download_url"])
            self.assertEqual(out["destination"], DESTINATION_HOLISTOR)

    def test_download_holistor_by_preview_id_no_confirm(self):
        store = ConfirmStore(secret="hol-preview-id")

        class FakeApi:
            def holistor_asientos(self, rows, **kwargs):
                fmt = kwargs.get("fmt") or "xlsx"
                if fmt == "json":
                    return {
                        "ok": True,
                        "balanced": True,
                        "lines": [{"Cuenta Cód.": "1.1.5.01.000", "Debe": "1", "Haber": ""}],
                    }, None, "application/json"
                return None, b"PK\x03\x04fake", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

            @staticmethod
            def bytes_as_base64(raw: bytes) -> str:
                import base64

                return base64.b64encode(raw).decode("ascii")

        with mock.patch.dict("os.environ", {"HOLISTOR_PLAN_SKIP_DRIVE": "1"}), mock.patch.object(
            mcp_server, "_store", store
        ), mock.patch.object(mcp_server, "_client", FakeApi()):
            rows = [_excel_row(**{"invoice_line_ids/account_id": "4.1.01"})]
            rec = store.create_preview(
                process_number="16",
                rows=rows,
                summary={},
                destination=DESTINATION_HOLISTOR,
            )
            out = tools_export.tool_download_holistor_asientos(
                preview_id=rec.preview_id, empresa="tambo"
            )
            self.assertTrue(out["ok"], out)
            self.assertIn("está armado", out["decir"])
            # preview_id no se consume: year_month opcional para un mes explícito
            out2 = tools_export.tool_download_holistor_asientos(
                preview_id=rec.preview_id, year_month="2026-03", empresa="tambo"
            )
            self.assertTrue(out2["ok"], out2)
            self.assertIn("marzo 2026", out2["decir"])

    def test_confirm_holistor_skips_and_points_to_download(self):
        store = ConfirmStore(secret="hol-skip-confirm")
        with mock.patch.object(mcp_server, "_store", store):
            rows = [_excel_row()]
            rec = store.create_preview(
                process_number="17",
                rows=rows,
                summary={},
                destination=DESTINATION_HOLISTOR,
            )
            out = tools_confirm.tool_confirm_invoice_preview(rec.preview_id)
            self.assertTrue(out["ok"], out)
            self.assertTrue(out.get("skipped_confirm"))
            self.assertNotIn("confirmation_token", out)
            self.assertIn("armar_asiento_holistor(preview_id=", out["next_step"])
            self.assertIn("UNA sola llamada", out["next_step"])
            self.assertIn("sin year_month", out["next_step"])
            self.assertIn("PROHIBIDO llamar una vez por mes", out["next_step"])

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


class TestHolistorPlanSelectionMcp(unittest.TestCase):
    def setUp(self):
        from facturia_matching.mcp.session_company import clear_active_holistor_plans

        clear_active_holistor_plans()

    def tearDown(self):
        from facturia_matching.mcp.session_company import clear_active_holistor_plans

        clear_active_holistor_plans()

    def test_list_select_and_switch_wrong_plan_in_mcp(self):
        import tempfile
        from pathlib import Path

        from facturia_matching.mcp import tools_holistor
        from facturia_matching.mcp.api_client import MatchingApiClient
        from facturia_matching.padron.holistor import plan_integrations, plan_source

        fake_integrations = [
            {
                "id": 13,
                "company_id": 37,
                "name": "plan_cuentas_tambo",
                "spreadsheet_id": "SID_T1",
                "sheet_title": "Tambo Comercial",
                "sheet_gid": "10",
                "selected_columns": '["codigo","descripcion","nivel","imputable","alias","capitulo"]',
                "is_active": 1,
                "deleted_at": None,
            },
            {
                "id": 20,
                "company_id": 37,
                "name": "plan_cuentas_tambo_inversiones",
                "spreadsheet_id": "SID_T2",
                "sheet_title": "Tambo Inversiones",
                "sheet_gid": "20",
                "selected_columns": '["codigo","descripcion","nivel","imputable","alias","capitulo"]',
                "is_active": 1,
                "deleted_at": None,
            },
        ]
        sheet_rows = {
            "SID_T1": [
                {"codigo": "1.1.4.02.001", "descripcion": "IVA Crédito Fiscal", "nivel": "5", "imputable": "1", "alias": "", "capitulo": "Activo"},
                {"codigo": "1.1.5.01.000", "descripcion": "Mercaderías", "nivel": "4", "imputable": "1", "alias": "MERC", "capitulo": "Activo"},
                {"codigo": "2.1.1.01.001", "descripcion": "Proveedor 1", "nivel": "5", "imputable": "1", "alias": "", "capitulo": "Pasivo"},
            ],
            "SID_T2": [
                {"codigo": "5.1.4.02.001", "descripcion": "IVA Crédito Fiscal", "nivel": "5", "imputable": "1", "alias": "", "capitulo": "Activo"},
                {"codigo": "5.1.5.01.000", "descripcion": "Inversiones", "nivel": "4", "imputable": "1", "alias": "MERC", "capitulo": "Activo"},
                {"codigo": "5.2.1.01.001", "descripcion": "Proveedor 1", "nivel": "5", "imputable": "1", "alias": "", "capitulo": "Pasivo"},
            ],
        }

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(
                "os.environ",
                {"HOLISTOR_PLAN_SKIP_DRIVE": "", "HOLISTOR_PLAN_SKIP_SHEETS": ""},
                clear=False,
            ), mock.patch.object(
                plan_integrations, "_CACHE_DIR", Path(tmp) / "cache"
            ), mock.patch.object(
                plan_source, "_CACHE_DIR", Path(tmp) / "cache"
            ), mock.patch.object(
                plan_integrations, "_load_facturia_sheet_integrations", lambda company_id=None: list(fake_integrations)
            ), mock.patch.object(
                plan_source, "_fetch_sheet_rows", lambda sid, gid=None, sheet_title=None, force=False: sheet_rows[sid]
            ), mock.patch(
                "facturia_matching.mcp.session_company.session_company_id", return_value="37"
            ), mock.patch.object(
                mcp_server, "_client", MatchingApiClient("http://127.0.0.1:8080")
            ):
                # 1) Listar planes disponibles para tambo
                listed = tools_holistor.tool_list_holistor_planes(empresa="tambo")
                self.assertTrue(listed["ok"], listed)
                self.assertEqual(listed["count"], 2)
                self.assertTrue(all(not p["activo"] for p in listed["planes"]))

                # 2) Sin seleccionar plan, empresa="tambo" es ambiguo → needs_plan
                rows = [{"fecha": "05/01/2026", "neto": "100", "iva": "21", "total": "121"}]
                amb = tools_holistor.tool_export_holistor_asientos(
                    rows=rows, year_month="2026-01", empresa="tambo", include_xlsx=False
                )
                self.assertFalse(amb["ok"])
                self.assertTrue(amb.get("needs_plan"))
                self.assertEqual(len(amb["planes"]), 2)

                # 3) Usuario elige plan de inversiones primero (plan "incorrecto")
                sel1 = tools_holistor.tool_select_holistor_plan(
                    empresa="tambo", plan="plan_cuentas_tambo_inversiones"
                )
                self.assertTrue(sel1["ok"], sel1)
                self.assertEqual(sel1["plan"], "plan_cuentas_tambo_inversiones")

                exp1 = tools_holistor.tool_export_holistor_asientos(
                    rows=rows, year_month="2026-01", empresa="tambo", include_xlsx=False
                )
                self.assertTrue(exp1["ok"], exp1)
                self.assertEqual(exp1["plan"], "plan_cuentas_tambo_inversiones")
                codes1 = {ln["Cuenta Cód."] for ln in exp1["lines"]}
                self.assertIn("5.1.5.01.000", codes1)

                # 4) Usuario dice que ese plan es incorrecto → lista planes y ve activo
                listed2 = tools_holistor.tool_list_holistor_planes(empresa="tambo")
                by_name = {p["name"]: p for p in listed2["planes"]}
                self.assertTrue(by_name["plan_cuentas_tambo_inversiones"]["activo"])
                self.assertFalse(by_name["plan_cuentas_tambo"]["activo"])

                # 5) Cambia al plan comercial → siguientes llamadas usan el nuevo plan
                sel2 = tools_holistor.tool_select_holistor_plan(
                    empresa="tambo", plan="plan_cuentas_tambo"
                )
                self.assertTrue(sel2["ok"], sel2)

                exp2 = tools_holistor.tool_export_holistor_asientos(
                    rows=rows, year_month="2026-01", empresa="tambo", include_xlsx=False
                )
                self.assertTrue(exp2["ok"], exp2)
                self.assertEqual(exp2["plan"], "plan_cuentas_tambo")
                codes2 = {ln["Cuenta Cód."] for ln in exp2["lines"]}
                self.assertIn("1.1.5.01.000", codes2)

                # 6) Parámetro plan=... explícito toma precedencia sobre el activo
                found = tools_export.tool_search_holistor_cuenta(
                    query="Inversiones",
                    empresa="tambo",
                    plan="plan_cuentas_tambo_inversiones",
                )
                self.assertTrue(found["ok"], found)
                self.assertEqual(found["plan"], "plan_cuentas_tambo_inversiones")
                self.assertEqual(found["accounts"][0]["codigo"], "5.1.5.01.000")

                # 7) Nueva integración agregada en FacturIA aparece sin tocar código
                fake_integrations.append(
                    {
                        "id": 25,
                        "company_id": 37,
                        "name": "plan_cuentas_nuevo_cliente",
                        "spreadsheet_id": "SID_NEW",
                        "sheet_title": "Nuevo",
                        "sheet_gid": "30",
                        "selected_columns": '["codigo","descripcion","nivel","imputable"]',
                        "is_active": 1,
                        "deleted_at": None,
                    }
                )
                sheet_rows["SID_NEW"] = [
                    {"codigo": "7.1.5.01.000", "descripcion": "Mercaderías", "nivel": "4", "imputable": "1", "alias": "MERC", "capitulo": "Activo"},
                ]
                listed3 = tools_holistor.tool_list_holistor_planes()
                self.assertIn(
                    "plan_cuentas_nuevo_cliente",
                    {p["name"] for p in listed3["planes"]},
                )

    def test_mcp_server_registers_new_holistor_tools(self):
        registered = []

        class _FakeMcp:
            def tool(self, name=None, description=None):
                def _decorator(fn):
                    registered.append(name or getattr(fn, "__name__", ""))
                    return fn

                return _decorator

        with mock.patch.object(mcp_server, "_make_mcp_server", return_value=_FakeMcp()):
            mcp_server.create_mcp_server()
        self.assertIn("list_holistor_planes", registered)
        self.assertIn("select_holistor_plan", registered)
        self.assertIn("armar_asiento_holistor", registered)
        self.assertIn("search_holistor_cuenta", registered)
        self.assertNotIn("tool_download_holistor_asientos", registered)
        self.assertNotIn("download_holistor_asientos", registered)

    def test_iva_search_multi_query_active_plan_and_cache_invalidation(self):
        import tempfile
        from pathlib import Path

        from facturia_matching.mcp import tools_holistor
        from facturia_matching.mcp.api_client import MatchingApiClient
        from facturia_matching.padron.holistor import plan_integrations, plan_source

        plan_source.clear_plan_cache()
        fetch_calls = {"count": 0}
        fake_integrations = [
            {
                "id": 18,
                "company_id": 37,
                "name": "plan_cuentas_gruca",
                "spreadsheet_id": "SID_GRUCA_MCP",
                "sheet_title": "plan_cuentas_gruca",
                "sheet_gid": "844083751",
                "selected_columns": '["codigo","descripcion","nivel","imputable","alias","capitulo"]',
                "is_active": 1,
                "deleted_at": None,
            }
        ]
        gruca_rows = [
            {"codigo": "1.1.1.01.000", "descripcion": "Caja", "nivel": "4", "imputable": "1", "alias": "CAJA", "capitulo": "Activo"},
            {"codigo": "1.1.1.02.001", "descripcion": "Banco Nación Cta Cte", "nivel": "5", "imputable": "1", "alias": "", "capitulo": "Activo"},
            {"codigo": "1.1.4.02.001", "descripcion": "IVA Crédito Fiscal", "nivel": "5", "imputable": "1", "alias": "", "capitulo": "Activo"},
            {"codigo": "1.1.5.01.000", "descripcion": "Mercaderías", "nivel": "4", "imputable": "1", "alias": "MERC", "capitulo": "Activo"},
            {"codigo": "2.1.1.01.001", "descripcion": "Proveedor 1", "nivel": "5", "imputable": "1", "alias": "", "capitulo": "Pasivo"},
        ]

        def _fake_fetch(sid, gid=None, sheet_title=None, force=False):
            fetch_calls["count"] += 1
            return list(gruca_rows)

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(
                "os.environ",
                {"HOLISTOR_PLAN_SKIP_DRIVE": "", "HOLISTOR_PLAN_SKIP_SHEETS": "", "HOLISTOR_PLAN_CACHE_TTL": "300"},
                clear=False,
            ), mock.patch.object(
                plan_integrations, "_CACHE_DIR", Path(tmp) / "cache"
            ), mock.patch.object(
                plan_source, "_CACHE_DIR", Path(tmp) / "cache"
            ), mock.patch.object(
                plan_integrations, "_load_facturia_sheet_integrations", lambda company_id=None, force=False: list(fake_integrations)
            ), mock.patch.object(
                plan_source, "_fetch_sheet_rows", _fake_fetch
            ), mock.patch(
                "facturia_matching.mcp.session_company.session_company_id", return_value="37"
            ), mock.patch.object(
                mcp_server, "_client", MatchingApiClient("http://127.0.0.1:8080")
            ):
                # Sin plan ni empresa → needs_empresa
                no_plan = tools_export.tool_search_holistor_cuenta(query="IVA")
                self.assertFalse(no_plan["ok"])
                self.assertTrue(no_plan.get("needs_empresa"))

                # select_holistor_plan devuelve cuentas de sistema detalladas, frecuentes y capítulos
                sel = tools_holistor.tool_select_holistor_plan(empresa="gruca", plan="plan_cuentas_gruca")
                self.assertTrue(sel["ok"], sel)
                self.assertEqual(sel["cuentas_sistema_detalle"]["iva"]["codigo"], "1.1.4.02.001")
                self.assertEqual(sel["cuentas_sistema_detalle"]["mercaderia"]["codigo"], "1.1.5.01.000")
                self.assertEqual(sel["cuentas_sistema_detalle"]["proveedores"]["codigo"], "2.1.1.01.001")
                self.assertTrue(sel["cuentas_frecuentes"])
                self.assertTrue(sel["capitulos"])
                self.assertEqual(fetch_calls["count"], 1)

                # Buscar IVA sin repetir empresa usa el plan activo en sesión y NO re-lee Sheets
                iva_res = tools_export.tool_search_holistor_cuenta(query="IVA")
                self.assertTrue(iva_res["ok"], iva_res)
                self.assertEqual(iva_res["accounts"][0]["codigo"], "1.1.4.02.001")
                self.assertEqual(fetch_calls["count"], 1)

                # Multi-query en UNA sola llamada (sin re-leer Sheets)
                multi = tools_export.tool_search_holistor_cuenta(
                    queries=["caja", "banco", "IVA", "mercader"],
                    empresa="gruca",
                )
                self.assertTrue(multi["ok"], multi)
                self.assertEqual(set(multi["results"].keys()), {"caja", "banco", "IVA", "mercader"})
                self.assertEqual(multi["results"]["IVA"][0]["codigo"], "1.1.4.02.001")
                self.assertEqual(multi["results"]["caja"][0]["codigo"], "1.1.1.01.000")
                self.assertEqual(fetch_calls["count"], 1)

                # Volver a seleccionar plan invalida el cache y refresca
                tools_holistor.tool_select_holistor_plan(empresa="gruca", plan="plan_cuentas_gruca")
                self.assertEqual(fetch_calls["count"], 2)

                # Sin query ni queries devuelve error accionable con next_step
                bad = tools_export.tool_search_holistor_cuenta(empresa="gruca")
                self.assertFalse(bad["ok"])
                self.assertIn("next_step", bad)
        plan_source.clear_plan_cache()

    def test_excludes_plan_cuentas_imputables_and_env_exclude_and_cleans_session(self):
        import tempfile
        from pathlib import Path

        from facturia_matching.mcp import tools_holistor
        from facturia_matching.mcp.api_client import MatchingApiClient
        from facturia_matching.mcp.session_company import (
            get_active_holistor_plan,
            set_active_holistor_plan,
        )
        from facturia_matching.padron.holistor import plan_integrations, plan_source

        plan_source.clear_plan_cache()
        fake_integrations = [
            {
                "id": 13,
                "company_id": 37,
                "name": "plan_cuentas_tambo",
                "spreadsheet_id": "SID_T",
                "sheet_title": "Tambo",
                "sheet_gid": "1",
                "selected_columns": '["codigo","descripcion","nivel","imputable","alias","capitulo"]',
                "is_active": 1,
                "deleted_at": None,
            },
            {
                "id": 18,
                "company_id": 37,
                "name": "plan_cuentas_gruca",
                "spreadsheet_id": "SID_G",
                "sheet_title": "GRUCA",
                "sheet_gid": "2",
                "selected_columns": '["codigo","descripcion","nivel","imputable","alias","capitulo"]',
                "is_active": 1,
                "deleted_at": None,
            },
            {
                "id": 15,
                "company_id": 37,
                "name": "Plan_Cluentas_imputables",
                "spreadsheet_id": "SID_IMP",
                "sheet_title": "Imputables",
                "sheet_gid": "3",
                "selected_columns": '["Cuenta contable","Descripción","Nivel","Imputabilidad","Alias","Capítulo"]',
                "is_active": 1,
                "deleted_at": None,
            },
            {
                "id": 16,
                "company_id": 37,
                "name": "plan_cuentas_imputables",
                "spreadsheet_id": "SID_IMP2",
                "sheet_title": "Imputables2",
                "sheet_gid": "4",
                "selected_columns": '["codigo","descripcion","nivel","imputable"]',
                "is_active": 1,
                "deleted_at": None,
            },
        ]
        sample_rows = [
            {"codigo": "1.1.4.02.001", "descripcion": "IVA Crédito Fiscal", "nivel": "5", "imputable": "1", "alias": "", "capitulo": "Activo"},
            {"codigo": "1.1.5.01.000", "descripcion": "Mercaderías", "nivel": "4", "imputable": "1", "alias": "MERC", "capitulo": "Activo"},
            {"codigo": "2.1.1.01.001", "descripcion": "Proveedor 1", "nivel": "5", "imputable": "1", "alias": "", "capitulo": "Pasivo"},
        ]

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(
                "os.environ",
                {"HOLISTOR_PLAN_SKIP_DRIVE": "", "HOLISTOR_PLAN_SKIP_SHEETS": "", "HOLISTOR_PLAN_EXCLUDE": ""},
                clear=False,
            ), mock.patch.object(
                plan_integrations, "_CACHE_DIR", Path(tmp) / "cache"
            ), mock.patch.object(
                plan_source, "_CACHE_DIR", Path(tmp) / "cache"
            ), mock.patch.object(
                plan_integrations, "_load_facturia_sheet_integrations", lambda company_id=None, force=False: list(fake_integrations)
            ), mock.patch.object(
                plan_source, "_fetch_sheet_rows", lambda sid, gid=None, sheet_title=None, force=False: list(sample_rows)
            ), mock.patch(
                "facturia_matching.mcp.session_company.session_company_id", return_value="37"
            ), mock.patch.object(
                mcp_server, "_client", MatchingApiClient("http://127.0.0.1:8080")
            ):
                # 1) Solo aparecen gruca y tambo (NO Plan_Cluentas_imputables ni plan_cuentas_imputables)
                listed = tools_holistor.tool_list_holistor_planes()
                self.assertTrue(listed["ok"], listed)
                slugs = {p["slug"] for p in listed["planes"]}
                self.assertEqual(slugs, {"gruca", "tambo"})

                # 2) Si el usuario tenía seleccionado ese plan excluido en sesión, se ignora y limpia
                set_active_holistor_plan("imputables", "Plan_Cluentas_imputables", company_id="37")
                set_active_holistor_plan("tambo", "plan_cuentas_imputables", company_id="37")
                self.assertIsNone(get_active_holistor_plan("imputables", company_id="37"))
                self.assertIsNone(get_active_holistor_plan("tambo", company_id="37"))

                # 3) Nueva integración plan_cuentas_acme aparece sin tocar código
                fake_integrations.append(
                    {
                        "id": 99,
                        "company_id": 37,
                        "name": "plan_cuentas_acme",
                        "spreadsheet_id": "SID_ACME",
                        "sheet_title": "ACME",
                        "sheet_gid": "9",
                        "selected_columns": '["codigo","descripcion","nivel","imputable"]',
                        "is_active": 1,
                        "deleted_at": None,
                    }
                )
                listed2 = tools_holistor.tool_list_holistor_planes()
                self.assertEqual({p["slug"] for p in listed2["planes"]}, {"gruca", "tambo", "acme"})

                # 4) Exclusión configurable por env HOLISTOR_PLAN_EXCLUDE
                with mock.patch.dict("os.environ", {"HOLISTOR_PLAN_EXCLUDE": "plan_cuentas_acme, gruca"}):
                    listed3 = tools_holistor.tool_list_holistor_planes()
                    self.assertEqual({p["slug"] for p in listed3["planes"]}, {"tambo"})
        plan_source.clear_plan_cache()

    def test_configure_url_for_unknown_empresa_and_empty_list(self):
        import tempfile
        from pathlib import Path

        from facturia_matching.mcp import tools_holistor
        from facturia_matching.mcp.api_client import MatchingApiClient
        from facturia_matching.mcp.session_company import get_active_holistor_plan
        from facturia_matching.padron.holistor import plan_integrations, plan_selection, plan_source

        plan_source.clear_plan_cache()
        fake_integrations = [
            {
                "id": 13,
                "company_id": 37,
                "name": "plan_cuentas_tambo",
                "spreadsheet_id": "SID_T",
                "sheet_title": "Tambo",
                "sheet_gid": "1",
                "selected_columns": '["codigo","descripcion","nivel","imputable"]',
                "is_active": 1,
                "deleted_at": None,
            },
            {
                "id": 18,
                "company_id": 37,
                "name": "plan_cuentas_gruca",
                "spreadsheet_id": "SID_G",
                "sheet_title": "GRUCA",
                "sheet_gid": "2",
                "selected_columns": '["codigo","descripcion","nivel","imputable"]',
                "is_active": 1,
                "deleted_at": None,
            },
        ]
        sample_rows = [
            {"codigo": "1.1.4.02.001", "descripcion": "IVA Crédito Fiscal", "nivel": "5", "imputable": "1", "alias": "", "capitulo": "Activo"},
        ]

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(
                "os.environ",
                {
                    "HOLISTOR_PLAN_SKIP_DRIVE": "",
                    "HOLISTOR_PLAN_SKIP_SHEETS": "",
                    "FACTURIA_BASE_URL": "https://mi-facturia.sudata.co",
                },
                clear=False,
            ), mock.patch.object(
                plan_integrations, "_CACHE_DIR", Path(tmp) / "cache"
            ), mock.patch.object(
                plan_source, "_CACHE_DIR", Path(tmp) / "cache"
            ), mock.patch.object(
                plan_integrations, "_load_facturia_sheet_integrations", lambda company_id=None, force=False: list(fake_integrations)
            ), mock.patch.object(
                plan_source, "_fetch_sheet_rows", lambda sid, gid=None, sheet_title=None, force=False: list(sample_rows)
            ), mock.patch(
                "facturia_matching.mcp.session_company.session_company_id", return_value="37"
            ), mock.patch.object(
                mcp_server, "_client", MatchingApiClient("http://127.0.0.1:8080")
            ):
                # Empresa existente (gruca) NO pide configurar
                existing = tools_holistor.tool_list_holistor_planes(empresa="gruca")
                self.assertTrue(existing["ok"])
                self.assertEqual(existing["count"], 1)
                self.assertNotIn("configure_url", existing)

                # Empresa desconocida en list_holistor_planes devuelve configure_url y no crea plan
                unknown = tools_holistor.tool_list_holistor_planes(empresa="La Alemana")
                self.assertTrue(unknown["ok"])
                self.assertEqual(unknown["count"], 0)
                self.assertEqual(
                    unknown["configure_url"],
                    "https://mi-facturia.sudata.co/client/facturias/integrations",
                )
                self.assertEqual(unknown["expected_name"], "plan_cuentas_la_alemana")
                self.assertIn("plan_cuentas_la_alemana", unknown["next_step"])
                self.assertIn("list_holistor_planes", unknown["next_step"])

                # Empresa desconocida en select_holistor_plan devuelve configure_url y no guarda selección
                sel_unknown = tools_holistor.tool_select_holistor_plan(
                    empresa="La Alemana", plan="plan_cuentas_la_alemana"
                )
                self.assertFalse(sel_unknown["ok"])
                self.assertEqual(
                    sel_unknown["configure_url"],
                    "https://mi-facturia.sudata.co/client/facturias/integrations",
                )
                self.assertEqual(sel_unknown["expected_name"], "plan_cuentas_la_alemana")
                self.assertIsNone(get_active_holistor_plan("La Alemana", company_id="37"))

                # Lista completamente vacía (sin planes configurados) también devuelve configure_url
                with mock.patch.object(plan_integrations, "list_planes", return_value=[]), mock.patch.object(
                    plan_selection, "list_planes", return_value=[]
                ):
                    empty_list = tools_holistor.tool_list_holistor_planes()
                    self.assertEqual(empty_list["count"], 0)
                    self.assertEqual(
                        empty_list["configure_url"],
                        "https://mi-facturia.sudata.co/client/facturias/integrations",
                    )
                    self.assertEqual(empty_list["expected_name"], "plan_cuentas_{empresa}")

                    needs = plan_selection.needs_empresa_payload()
                    self.assertTrue(needs["needs_empresa"])
                    self.assertEqual(
                        needs["configure_url"],
                        "https://mi-facturia.sudata.co/client/facturias/integrations",
                    )

        # Fallback por defecto si no hay FACTURIA_BASE_URL ni PROCESS_SCHEMA staging
        with mock.patch.dict(
            "os.environ",
            {"FACTURIA_BASE_URL": "", "FACTURIA_ERP_WEBHOOK_URL": "", "PROCESS_SCHEMA": ""},
            clear=False,
        ):
            self.assertEqual(
                plan_selection.facturia_integrations_url(),
                "https://facturia.sudata.co/client/facturias/integrations",
            )
        plan_source.clear_plan_cache()


if __name__ == "__main__":
    unittest.main()
