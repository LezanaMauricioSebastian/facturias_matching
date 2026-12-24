"""Unit tests for Excel/Sheets padron matching and CSV/XLSX parsing."""

import io
import json
import unittest
from pathlib import Path

from facturia_matching.padron.excel import match_producto, match_proveedor_excel, um_matches
from facturia_matching.padron.excel.sheet_loader import parse_file_bytes, rows_to_productos, rows_to_proveedores

FIXTURES = Path(__file__).resolve().parent / "fixtures"


class TestMatchProveedorExcel(unittest.TestCase):
    def setUp(self):
        self.padron = [
            {"razon_social": "Carrefour Argentina S.A.", "nombre_fantasia": "Carrefour", "cuit": "30-54668899-9"},
            {"razon_social": "Distribuidora Claudio", "nombre_fantasia": "Claudio", "cuit": "20123456789"},
            {"razon_social": "DPEC", "nombre_fantasia": "", "cuit": "30701234567"},
        ]

    def test_cuit_exact(self):
        hit = match_proveedor_excel("", "30546688999", self.padron)
        self.assertIsNotNone(hit)
        self.assertEqual(hit["score"], 100.0)
        self.assertEqual(hit["match"], "Carrefour Argentina S.A.")
        self.assertEqual(hit["nombre_fantasia"], "Carrefour")

    def test_fuzzy_fantasia(self):
        hit = match_proveedor_excel("carrefur", "", self.padron)
        self.assertIsNotNone(hit)
        self.assertGreaterEqual(hit["score"], 72)
        self.assertIn("Carrefour", (hit["match"], hit["nombre_fantasia"]))

    def test_no_match(self):
        hit = match_proveedor_excel("xyz-no-existe-123", "", self.padron)
        self.assertIsNone(hit)

    def test_srl_matches_short_name_not_other_cuit(self):
        padron = [
            {"razon_social": "GRAN CRIANZA S.A", "nombre_fantasia": "", "cuit": "30708790598"},
            {"razon_social": "La Alemana", "nombre_fantasia": "", "cuit": "30111111111"},
            {"razon_social": "LA ALEMANA S.R.L", "nombre_fantasia": "", "cuit": "30111111111"},
        ]
        hit = match_proveedor_excel("LA ALEMANA S.R.L.", "30708790598", padron)
        self.assertIsNotNone(hit)
        self.assertEqual(hit["match"], "La Alemana")
        plain = match_proveedor_excel("La Alemana", "30708790598", padron)
        self.assertEqual(plain["match"], "La Alemana")

    def test_cuit_de_otra_empresa_no_pisa_el_nombre(self):
        padron = [
            {"razon_social": "GRAN CRIANZA S.A", "nombre_fantasia": "", "cuit": "30708790598"},
        ]
        self.assertIsNone(match_proveedor_excel("La Alemana", "30708790598", padron))
        self.assertIsNone(match_proveedor_excel("LA ALEMANA S.R.L.", "30708790598", padron))

    def test_compartir_srl_no_acerca_dos_empresas(self):
        padron = [{"razon_social": "Cw S.R.L.", "nombre_fantasia": "", "cuit": "30712345678"}]
        for nombre in ("GW S.R.L.", "ZZ S.R.L.", "PAN S.R.L."):
            self.assertIsNone(match_proveedor_excel(nombre, "", padron), nombre)

    def test_nombre_corto_no_gana_por_estar_contenido(self):
        padron = [{"razon_social": "CW LOGISTICA S.A.", "nombre_fantasia": "", "cuit": "30712345678"}]
        self.assertIsNone(match_proveedor_excel("CW S.R.L.", "", padron))

    def test_siglas_con_puntos_siguen_siendo_la_misma(self):
        padron = [{"razon_social": "Cw S.R.L.", "nombre_fantasia": "", "cuit": "30712345678"}]
        for nombre in ("C.W. S.R.L.", "CW SRL", "Cw"):
            hit = match_proveedor_excel(nombre, "", padron)
            self.assertIsNotNone(hit, nombre)
            self.assertEqual(hit["score"], 100.0, nombre)


class TestMatchProducto(unittest.TestCase):
    def setUp(self):
        self.productos = [
            {"nombre": "Café tostado", "unidad_medida": "kg"},
            {"nombre": "Servicio de limpieza", "unidad_medida": "un"},
            {"nombre": "Agua mineral", "unidad_medida": "l"},
        ]

    def test_name_and_um(self):
        hit = match_producto("cafe tostado", "kilos", self.productos)
        self.assertIsNotNone(hit)
        self.assertEqual(hit["match"], "Café tostado")
        self.assertEqual(hit["unidad_medida"], "kg")
        self.assertTrue(hit["um_match"])

    def test_um_mismatch(self):
        hit = match_producto("cafe tostado", "litro", self.productos)
        self.assertIsNotNone(hit)
        self.assertFalse(hit["um_match"])

    def test_um_aliases(self):
        self.assertTrue(um_matches("uds", "unidad"))
        self.assertTrue(um_matches("lt", "l"))
        self.assertFalse(um_matches("kg", "l"))


class TestParsePadronFiles(unittest.TestCase):
    def test_csv_proveedores_fixture(self):
        data = (FIXTURES / "padron_proveedores.csv").read_bytes()
        rows = parse_file_bytes(data, "padron_proveedores.csv")
        prov = rows_to_proveedores(rows, "razon_social", "nombre_fantasia", "cuit")
        self.assertEqual(len(prov), 3)
        self.assertEqual(prov[0]["razon_social"], "Carrefour Argentina S.A.")

    def test_csv_productos_fixture(self):
        data = (FIXTURES / "padron_productos.csv").read_bytes()
        rows = parse_file_bytes(data, "padron_productos.csv")
        prods = rows_to_productos(rows, "nombre", "unidad_medida")
        self.assertEqual(len(prods), 3)
        self.assertEqual(prods[0]["unidad_medida"], "kg")

    def test_xlsx_roundtrip(self):
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.append(["nombre", "unidad_medida"])
        ws.append(["Pan", "kg"])
        buf = io.BytesIO()
        wb.save(buf)
        rows = parse_file_bytes(buf.getvalue(), "prod.xlsx")
        prods = rows_to_productos(rows, "nombre", "unidad_medida")
        self.assertEqual(prods, [{"nombre": "Pan", "unidad_medida": "kg"}])


class TestGoogleSheetsHelpers(unittest.TestCase):
    def test_extract_spreadsheet_id_from_edit_url(self):
        from facturia_matching.padron.excel.google_sheets import extract_gid, extract_spreadsheet_id

        url = "https://docs.google.com/spreadsheets/d/1klqwF-8c-xnXvHB1GJ2f8x9vOoJi4-PB-HavIh1wULA/edit?gid=1583130206#gid=1583130206"
        self.assertEqual(
            extract_spreadsheet_id(url),
            "1klqwF-8c-xnXvHB1GJ2f8x9vOoJi4-PB-HavIh1wULA",
        )
        self.assertEqual(extract_gid(url), "1583130206")

    def test_publish_url_has_no_spreadsheet_id(self):
        from facturia_matching.padron.excel.google_sheets import extract_spreadsheet_id

        pub = (
            "https://docs.google.com/spreadsheets/d/e/"
            "2PACX-1vSJSetlpFQzy56oT9Ek3lecPKvnGKcgLLAsLwKGNUHQWEaPt5K6Qs78lFb4f5Nm0d5-vqHDnACOsUXm"
            "/pub?output=csv"
        )
        self.assertIsNone(extract_spreadsheet_id(pub))

    def test_friendly_sheet_access_error_403(self):
        from unittest.mock import patch

        from facturia_matching.padron.excel.google_sheets import friendly_sheet_access_error

        with patch(
            "facturia_matching.padron.excel.sheet_client.service_account_email",
            return_value="facturia-padron@fudo-481618.iam.gserviceaccount.com",
        ):
            msg = friendly_sheet_access_error(
                RuntimeError("Google Sheets export HTTP 403 para abc: Forbidden"),
                spreadsheet_id="abc123",
            )
        self.assertIn("no está compartido", msg)
        self.assertIn("facturia-padron@fudo-481618.iam.gserviceaccount.com", msg)
        self.assertIn("Lector", msg)

    def test_friendly_sheet_access_error_403_for_write(self):
        from unittest.mock import patch

        from facturia_matching.padron.excel.google_sheets import friendly_sheet_access_error

        with patch(
            "facturia_matching.padron.excel.sheet_client.service_account_email",
            return_value="facturia-padron@fudo-481618.iam.gserviceaccount.com",
        ):
            msg = friendly_sheet_access_error(
                RuntimeError("Sheets API HTTP 403: Forbidden"),
                spreadsheet_id="abc123",
                for_write=True,
            )
        self.assertIn("Editor", msg)
        self.assertIn("facturia-padron@fudo-481618.iam.gserviceaccount.com", msg)
        self.assertNotIn("Lector", msg)

    def test_friendly_sheet_access_error_429(self):
        from facturia_matching.padron.excel.google_sheets import friendly_sheet_access_error

        msg = friendly_sheet_access_error(
            RuntimeError("Google Sheets export HTTP 429 para abc: Too Many"),
            spreadsheet_id="abc123",
        )
        self.assertIn("429", msg)
        self.assertIn("limitó", msg)

    def test_sheet_cache_stale_on_fetch_error(self):
        from unittest.mock import patch

        from facturia_matching.padron.excel import sheet_loader as sl

        sl.reset_cache()
        key = sl._cache_key_private("sid-test", None)
        sl._store_csv_text(key, "Proveedores\nAcme SA\n")
        with patch(
            "facturia_matching.padron.excel.google_sheets.service_account_configured",
            return_value=True,
        ), patch(
            "facturia_matching.padron.excel.google_sheets.fetch_spreadsheet_csv_text",
            side_effect=RuntimeError("Google Sheets export HTTP 429"),
        ):
            rows = sl.fetch_sheet(spreadsheet_id="sid-test", force=True, ttl=1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].get("Proveedores"), "Acme SA")
        sl.reset_cache()

    def test_a1_sheet_range_quotes_spaces(self):
        from facturia_matching.padron.excel.google_sheets import _a1_sheet_range

        self.assertEqual(_a1_sheet_range("Proveedores"), "Proveedores!1:1")
        self.assertEqual(_a1_sheet_range("Forma de pago"), "'Forma de pago'!1:1")
        self.assertEqual(_a1_sheet_range("O'Brien"), "'O''Brien'!1:1")

    def test_list_spreadsheet_sheets_parses_api(self):
        from unittest.mock import patch

        from facturia_matching.padron.excel import google_sheets as gs

        fake = {
            "properties": {"title": "Padron"},
            "sheets": [
                {"properties": {"sheetId": 10, "title": "B", "index": 1}},
                {"properties": {"sheetId": 5, "title": "A", "index": 0}},
            ],
        }
        with patch.object(gs, "service_account_configured", return_value=True), patch.object(
            gs, "_sheets_api_get", return_value=fake
        ):
            out = gs.list_spreadsheet_sheets("abc123sidxxxxxxxx")
        self.assertEqual(out["title"], "Padron")
        self.assertEqual([s["title"] for s in out["sheets"]], ["A", "B"])
        self.assertEqual(out["sheets"][0]["gid"], "5")

    def test_fetch_first_row_by_gid(self):
        from unittest.mock import patch

        from facturia_matching.padron.excel import google_sheets as gs

        meta = {
            "spreadsheet_id": "sid",
            "title": "Padron",
            "sheets": [
                {"title": "Proveedores", "sheet_id": 99, "gid": "99", "index": 0},
            ],
        }
        values_resp = {"values": [["Mes", "Sucursal", "Proveedores", "", "CUIT"]]}
        with patch.object(gs, "service_account_configured", return_value=True), patch.object(
            gs, "list_spreadsheet_sheets", return_value=meta
        ), patch.object(gs, "_sheets_api_get", return_value=values_resp):
            out = gs.fetch_first_row("sid", sheet_gid="99")
        self.assertEqual(out["sheet_title"], "Proveedores")
        self.assertEqual(out["values"], ["Mes", "Sucursal", "Proveedores", "CUIT"])
        self.assertEqual(out["count"], 4)
        self.assertEqual(out["header_row"], 1)

    def test_fetch_first_row_banner_uses_real_headers(self):
        """Row 1 is a title band; row 2 is the header, including a repeated name."""
        from unittest.mock import patch

        from facturia_matching.padron.excel import google_sheets as gs

        meta = {
            "spreadsheet_id": "sid-banner",
            "title": "Libro de gastos 2026",
            "sheets": [
                {"title": "Gastos", "sheet_id": 99, "gid": "99", "index": 0},
            ],
        }
        values_resp = {
            "values": [
                ["", "JLGN S.R.L.", "Libro de gastos 2026"],
                [
                    "Mes",
                    "Sucursal",
                    "Proveedor",
                    "Concepto",
                    "Fecha de pago",
                    "Monto",
                    "Fecha de pago",
                    "Mes de pago",
                    "Forma de pago",
                    "Categoría gasto",
                    "Observaciones",
                ],
                [
                    "enero",
                    "Ambas",
                    "AADI CAPIF",
                    "Servicios",
                    "2/01/2026",
                    "$99.000,00",
                    "15/01/2026",
                    "enero",
                    "Santander",
                    "Gastos Fijos",
                    "",
                ],
            ]
        }
        captured = {}

        def fake_get(path, timeout=30):
            captured["path"] = path
            return values_resp

        gs.clear_spreadsheet_kind_cache()
        with patch.object(gs, "service_account_configured", return_value=True), patch.object(
            gs, "list_spreadsheet_sheets", return_value=meta
        ), patch.object(gs, "_sheets_api_get", side_effect=fake_get):
            out = gs.fetch_first_row("sid-banner", sheet_gid="99")
        self.assertIn("1%3A15", captured["path"])
        self.assertEqual(out["header_row"], 2)
        self.assertEqual(
            out["values"],
            [
                "Mes",
                "Sucursal",
                "Proveedor",
                "Concepto",
                "Fecha de pago",
                "Monto",
                "Fecha de pago (2)",
                "Mes de pago",
                "Forma de pago",
                "Categoría gasto",
                "Observaciones",
            ],
        )
        self.assertEqual(out["count"], 11)

    def test_office_first_row_banner_keeps_duplicate_headers(self):
        import io
        from unittest.mock import patch

        from openpyxl import Workbook

        from facturia_matching.padron.excel import google_sheets as gs
        from facturia_matching.padron.excel import sheet_client as sc

        gs.clear_spreadsheet_kind_cache()
        wb = Workbook()
        ws = wb.active
        ws.title = "Gastos"
        ws.append(["", "JLGN S.R.L.", "Libro de gastos 2026"])
        ws.append(
            [
                "Mes",
                "Sucursal",
                "Proveedor",
                "Concepto",
                "Fecha de pago",
                "Monto",
                "Fecha de pago",
                "Mes de pago",
                "Forma de pago",
                "Categoría gasto",
                "Observaciones",
            ]
        )
        ws.append(
            [
                "enero",
                "Ambas",
                "AADI CAPIF",
                "Servicios",
                "2/01/2026",
                "$99.000,00",
                "15/01/2026",
                "enero",
                "Santander",
                "Gastos Fijos",
                "",
            ]
        )
        buf = io.BytesIO()
        wb.save(buf)
        sid = "banner-xlsx-sid"
        meta = {
            "name": "gastos.xlsx",
            "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        }
        try:
            with patch.object(gs, "service_account_configured", return_value=True), patch.object(
                sc, "_drive_file_meta", return_value=meta
            ), patch.object(sc, "_drive_download_bytes", return_value=buf.getvalue()):
                gs._spreadsheet_kind[sid] = "xlsx"
                out = gs.fetch_first_row(sid, sheet_title="Gastos")
        finally:
            gs.clear_spreadsheet_kind_cache()
        self.assertEqual(out["source"], "xlsx")
        self.assertEqual(out["header_row"], 2)
        self.assertEqual(out["values"][4], "Fecha de pago")
        self.assertEqual(out["values"][6], "Fecha de pago (2)")
        self.assertEqual(out["values"][-1], "Observaciones")

    def test_normalize_gastos_rows_pad_trim(self):
        from facturia_matching.padron.excel.google_sheets import normalize_gastos_rows

        rows = normalize_gastos_rows(
            [["a", "b"], ["", "", "", "", "", "", "", "", "", "", "", ""], list("x" * 14)],
            n_cols=12,
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(len(rows[0]), 12)
        self.assertEqual(rows[0][0], "a")
        self.assertEqual(rows[0][1], "b")
        self.assertEqual(rows[0][2], "")
        self.assertEqual(len(rows[1]), 12)
        self.assertEqual(rows[1][0], "x")

    def test_find_next_gastos_row_skips_stray_below_gap(self):
        from facturia_matching.padron.excel.google_sheets import find_next_gastos_row_1based

        header = [
            "Mes",
            "Sucursal",
            "Proveedor",
            "Concepto",
            "Fecha",
            "Monto",
            "Fecha de pago",
            "Mes de pago",
            "Forma de pago",
            "Categoría gasto",
            "Observación",
            "Estado de Deuda",
        ]
        # title rows + header at index 2; data at 3–4; gap; stray far below
        raw = [
            ["Libro de gastos"],
            [],
            header,
            ["agosto", "San Juan", "Verdulero", "Insumos", "24/08/2026", "$62.000,00"]
            + [""] * 6,
            ["agosto", "San Juan", "Uber", "Otros", "28/08/2026", "$2.000,00"] + [""] * 6,
        ]
        raw.extend([[]] * 30)
        raw.append(["x"])
        # last real data is 0-based index 4 → next 1-based row = 6
        self.assertEqual(find_next_gastos_row_1based(raw), 6)

    _GASTOS_HEADER_12 = [
        "Mes",
        "Sucursal",
        "Proveedor",
        "Concepto",
        "Fecha",
        "Monto",
        "Fecha de pago",
        "Mes de pago",
        "Forma de pago",
        "Categoría gasto",
        "Observaciones",
        "Estado de Deuda",
    ]

    def test_find_next_gastos_row_ignores_prefilled_default_column(self):
        from facturia_matching.padron.excel.google_sheets import find_next_gastos_row_1based

        raw = [
            ["", "", "JLGN S.R.L.", "Libro de gastos 2026"],
            ["", "", "30-71756972-1"],
            list(self._GASTOS_HEADER_12),
        ]
        # 5 real data rows → sheet rows 4..8
        for k in range(5):
            raw.append(
                ["agosto", "San Juan", f"Prov{k}", "Insumos", "24/08/2026", "$1,00"]
                + ["", "", "", "Varios", "", "Pagado"]
            )
        # 800 filler rows: only «Estado de Deuda» (col L) prefilled with «Debe»
        for _ in range(800):
            raw.append([""] * 11 + ["Debe"])
        self.assertEqual(find_next_gastos_row_1based(raw, n_cols=12), 9)
        # a narrower n_cols must not change the result (detection uses the header)
        self.assertEqual(find_next_gastos_row_1based(raw, n_cols=11), 9)
        # old behavior (no header → any cell) would have run through the filler
        no_header = [r for r in raw[3:]]
        self.assertGreater(find_next_gastos_row_1based(no_header, n_cols=12), 9)

    def test_find_next_gastos_row_header_on_row_1(self):
        from facturia_matching.padron.excel.google_sheets import find_next_gastos_row_1based

        raw = [
            list(self._GASTOS_HEADER_12),
            ["agosto", "San Juan", "Uber", "Otros", "28/08/2026", "$2.000,00"] + [""] * 6,
            ["agosto", "San Juan", "Verdulero", "Insumos", "24/08/2026", "$1,00"] + [""] * 6,
        ]
        self.assertEqual(find_next_gastos_row_1based(raw), 4)
        # header only → row right under it
        self.assertEqual(find_next_gastos_row_1based(raw[:1]), 2)

    def test_find_next_gastos_row_fallback_without_header(self):
        from facturia_matching.padron.excel.google_sheets import find_next_gastos_row_1based

        raw = [
            ["a", "b", "c"],
            ["", "", "x"],
            ["", "", ""],
            ["", "", "", "", "", "", "", "", "", "", "", "ignored"],  # beyond n_cols=3
            ["y", "", ""],
        ]
        # no Proveedor/Concepto header → any cell in first n_cols counts
        self.assertEqual(find_next_gastos_row_1based(raw, n_cols=3), 6)
        # cell beyond n_cols is not considered in fallback
        self.assertEqual(find_next_gastos_row_1based(raw[:4], n_cols=3), 3)
        self.assertEqual(find_next_gastos_row_1based([], n_cols=3), 2)

    def test_append_gastos_rows_writes_12_cols_after_banner_and_filler(self):
        from unittest.mock import patch

        from facturia_matching.padron.excel import google_sheets as gs

        meta = {
            "spreadsheet_id": "sid",
            "title": "Gastos 2026",
            "sheets": [
                {"title": "Gastos 2026", "sheet_id": 541219037, "gid": "541219037", "index": 0},
            ],
        }
        raw = [
            ["", "", "JLGN S.R.L.", "Libro de gastos 2026"],
            ["", "", "30-71756972-1"],
            list(self._GASTOS_HEADER_12),
        ]
        for k in range(5):
            raw.append(
                ["agosto", "San Juan", f"Prov{k}", "Insumos", "24/08/2026", "$1,00"]
                + [""] * 6
            )
        raw.extend([[""] * 11 + ["Debe"] for _ in range(800)])
        captured = {}

        def fake_request(path, method="GET", body=None, timeout=30):
            captured["path"] = path
            captured["body"] = body
            return {"updatedRange": "'Gastos 2026'!A9:L9", "updatedRows": 1}

        row = ["agosto", "San Juan", "Uber", "Otros", "28/08/2026", "$2.000,00"] + [
            "", "", "", "", "", "Pagado"
        ]
        with patch.object(gs, "service_account_configured", return_value=True), patch.object(
            gs, "list_spreadsheet_sheets", return_value=meta
        ), patch(
            "facturia_matching.padron.excel.sheet_loader.fetch_sheet_raw_rows",
            return_value=raw,
        ), patch.object(gs, "_sheets_api_request", side_effect=fake_request):
            out = gs.append_gastos_rows("sid", [row], sheet_gid="541219037", n_cols=12)
        self.assertEqual(out["start_row"], 9)
        self.assertTrue(
            "A9%3AL9" in captured["path"] or "A9:L9" in captured["path"],
            captured["path"],
        )
        self.assertEqual(len(captured["body"]["values"][0]), 12)
        self.assertEqual(captured["body"]["values"][0][11], "Pagado")

    def test_append_gastos_rows_updates_under_last(self):
        from unittest.mock import patch

        from facturia_matching.padron.excel import google_sheets as gs

        meta = {
            "spreadsheet_id": "sid",
            "title": "Gastos 2026",
            "sheets": [
                {"title": "Gastos 2026", "sheet_id": 541219037, "gid": "541219037", "index": 0},
            ],
        }
        header = [
            "Mes",
            "Sucursal",
            "Proveedor",
            "Concepto",
            "Fecha",
            "Monto",
            "Fecha de pago",
            "Mes de pago",
            "Forma de pago",
            "Categoría gasto",
            "Observación",
            "Estado de Deuda",
        ]
        raw = [
            header,
            ["agosto", "San Juan", "Verdulero", "Insumos", "24/08/2026", "$1,00"] + [""] * 6,
        ]
        api_resp = {
            "updatedRange": "'Gastos 2026'!A3:L3",
            "updatedRows": 1,
        }
        captured = {}

        def fake_request(path, method="GET", body=None, timeout=30):
            captured["path"] = path
            captured["method"] = method
            captured["body"] = body
            return api_resp

        row = ["agosto", "San Juan", "Uber", "Otros", "28/08/2026", "$2.000,00"] + [""] * 6
        with patch.object(gs, "service_account_configured", return_value=True), patch.object(
            gs, "list_spreadsheet_sheets", return_value=meta
        ), patch.object(
            gs, "fetch_sheet_raw_rows", create=True
        ), patch(
            "facturia_matching.padron.excel.sheet_loader.fetch_sheet_raw_rows",
            return_value=raw,
        ), patch.object(gs, "_sheets_api_request", side_effect=fake_request):
            out = gs.append_gastos_rows("sid", [row], sheet_gid="541219037")
        self.assertEqual(out["appended"], 1)
        self.assertEqual(out["sheet_title"], "Gastos 2026")
        self.assertEqual(out["start_row"], 3)
        self.assertEqual(captured["method"], "PUT")
        self.assertTrue(
            "A3%3AL3" in captured["path"] or "A3:L3" in captured["path"],
            captured["path"],
        )
        self.assertNotIn(":append", captured["path"])
        self.assertIn("valueInputOption=USER_ENTERED", captured["path"])
        self.assertEqual(captured["body"]["values"][0][2], "Uber")

    def test_list_sheets_reads_drive_xlsx_when_sheets_api_rejects_office_file(self):
        import io
        from unittest.mock import patch

        from openpyxl import Workbook

        from facturia_matching.padron.excel import google_sheets as gs
        from facturia_matching.padron.excel import sheet_client as sc

        gs.clear_spreadsheet_kind_cache()
        wb = Workbook()
        ws = wb.active
        ws.title = "Plan de cuentas"
        ws.append(["Cuenta contable", "Descripción", "Nivel"])
        ws.append(["1.0.0.00.000", "ACTIVO", 1])
        wb.create_sheet("Imputables").append(["Cuenta contable", "1.1.1.01.000"])
        buf = io.BytesIO()
        wb.save(buf)
        blob = buf.getvalue()
        sid = "1bCncEo4Emjmi5PUP2hvSkDQmR7F4t0Mw"
        office = RuntimeError(
            "Sheets API HTTP 400: This operation is not supported for this document. "
            "The document must not be an Office file. Please use the Drive API to access this file. "
            "FAILED_PRECONDITION"
        )
        meta = {
            "id": sid,
            "name": "plan_cuentas_tambo.xlsx",
            "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        }
        try:
            with patch.object(gs, "service_account_configured", return_value=True), patch.object(
                gs, "_sheets_api_get", side_effect=office
            ), patch.object(sc, "_drive_file_meta", return_value=meta), patch.object(
                sc, "_drive_download_bytes", return_value=blob
            ):
                out = gs.list_spreadsheet_sheets(sid)
                first = gs.fetch_first_row(sid, sheet_title="Plan de cuentas")
                second = gs.fetch_spreadsheet_csv_text(sid, gid="1")
        finally:
            gs.clear_spreadsheet_kind_cache()
        self.assertEqual(out["source"], "xlsx")
        self.assertEqual(out["title"], "plan_cuentas_tambo.xlsx")
        self.assertEqual([s["title"] for s in out["sheets"]], ["Plan de cuentas", "Imputables"])
        self.assertEqual([s["gid"] for s in out["sheets"]], ["0", "1"])
        self.assertEqual(first["values"], ["Cuenta contable", "Descripción", "Nivel"])
        self.assertEqual(first["sheet_gid"], "0")
        self.assertIn("1.1.1.01.000", second)

    def test_fetch_sheet_parses_drive_xlsx_tab(self):
        import io
        from unittest.mock import patch

        from openpyxl import Workbook

        from facturia_matching.padron.excel import google_sheets as gs
        from facturia_matching.padron.excel import sheet_client as sc
        from facturia_matching.padron.excel import sheet_loader as sl

        gs.clear_spreadsheet_kind_cache()
        sl.reset_cache()
        wb = Workbook()
        ws = wb.active
        ws.title = "Plan de cuentas"
        ws.append(["Cuenta contable", "Descripción"])
        ws.append(["1.1.1.01.000", "Caja"])
        buf = io.BytesIO()
        wb.save(buf)
        sid = "1bCncEo4Emjmi5PUP2hvSkDQmR7F4t0Mw"
        meta = {
            "name": "plan.xlsx",
            "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        }
        try:
            with patch.object(gs, "service_account_configured", return_value=True), patch.object(
                sc, "_drive_file_meta", return_value=meta
            ), patch.object(sc, "_drive_download_bytes", return_value=buf.getvalue()):
                gs._spreadsheet_kind[sid] = "xlsx"
                rows = sl.fetch_sheet(spreadsheet_id=sid, gid="0", force=True)
        finally:
            gs.clear_spreadsheet_kind_cache()
            sl.reset_cache()
        self.assertEqual(rows, [{"Cuenta contable": "1.1.1.01.000", "Descripción": "Caja"}])

    def test_update_rows_writes_drive_xlsx_in_place(self):
        import io
        from datetime import datetime
        from unittest.mock import patch

        from openpyxl import Workbook, load_workbook

        from facturia_matching.padron.excel import google_sheets as gs
        from facturia_matching.padron.excel import sheet_client as sc

        gs.clear_spreadsheet_kind_cache()
        wb = Workbook()
        ws = wb.active
        ws.title = "Plan de cuentas"
        ws.append(["Cuenta contable", "Descripción"])
        ws.append(["1.1.1.01.000", "Caja"])
        ws["C2"] = "=A2"
        other = wb.create_sheet("Imputables")
        other["A1"] = "no tocar"
        other.merge_cells("A1:B1")
        other["A2"] = datetime(2026, 8, 24)
        buf = io.BytesIO()
        wb.save(buf)
        blob = buf.getvalue()
        sid = "1bCncEo4Emjmi5PUP2hvSkDQmR7F4t0Mw"
        meta = {
            "id": sid,
            "name": "plan_cuentas_tambo.xlsx",
            "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        }
        uploaded = {}

        def fake_upload(file_id, data, mime, timeout=60):
            uploaded["id"] = file_id
            uploaded["data"] = data
            uploaded["mime"] = mime
            return {"id": file_id}

        try:
            gs._spreadsheet_kind[sid] = "xlsx"
            with patch.object(gs, "service_account_configured", return_value=True), patch.object(
                sc, "_drive_file_meta", return_value=meta
            ), patch.object(sc, "_drive_download_bytes", return_value=blob), patch.object(
                sc, "_drive_upload_media", side_effect=fake_upload
            ):
                out = gs.update_rows(
                    sid, "Plan de cuentas", 3, [["1.1.1.02.000", "Banco"]]
                )
                cached = gs._office_bytes_cache[sid][2]
        finally:
            gs.clear_spreadsheet_kind_cache()

        self.assertEqual(out["source"], "xlsx")
        self.assertEqual(out["spreadsheet_id"], sid)
        self.assertEqual(out["sheet_title"], "Plan de cuentas")
        self.assertEqual(out["sheet_gid"], "0")
        self.assertEqual(out["start_row"], 3)
        self.assertEqual(out["appended"], 1)
        self.assertEqual(uploaded["id"], sid)
        self.assertEqual(
            uploaded["mime"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        self.assertEqual(cached, uploaded["data"])
        saved = load_workbook(io.BytesIO(uploaded["data"]))
        try:
            plan = saved["Plan de cuentas"]
            self.assertEqual(plan["A2"].value, "1.1.1.01.000")
            self.assertEqual(plan["C2"].value, "=A2")
            self.assertEqual(plan["A3"].value, "1.1.1.02.000")
            self.assertEqual(plan["B3"].value, "Banco")
            self.assertIsNone(plan["C3"].value)
            imputables = saved["Imputables"]
            self.assertEqual(imputables["A1"].value, "no tocar")
            self.assertIn("A1:B1", {str(r) for r in imputables.merged_cells.ranges})
            self.assertEqual(imputables["A2"].value, datetime(2026, 8, 24))
        finally:
            saved.close()

    def test_update_rows_falls_back_to_xlsx_when_sheets_api_rejects_office_file(self):
        import io
        from unittest.mock import patch

        from openpyxl import Workbook, load_workbook

        from facturia_matching.padron.excel import google_sheets as gs
        from facturia_matching.padron.excel import sheet_client as sc

        gs.clear_spreadsheet_kind_cache()
        wb = Workbook()
        wb.active.title = "Gastos"
        wb.active.append(["Mes", "Proveedor"])
        buf = io.BytesIO()
        wb.save(buf)
        sid = "1bCncEo4Emjmi5PUP2hvSkDQmR7F4t0Mw"
        meta = {
            "name": "gastos.xlsx",
            "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        }
        office = RuntimeError(
            "Sheets API HTTP 400: The document must not be an Office file."
        )
        uploaded = {}

        def fake_upload(file_id, data, mime, timeout=60):
            uploaded["data"] = data
            uploaded["id"] = file_id
            return {"id": file_id}

        try:
            with patch.object(gs, "service_account_configured", return_value=True), patch.object(
                gs, "_sheets_api_request", side_effect=office
            ), patch.object(sc, "_drive_file_meta", return_value=meta), patch.object(
                sc, "_drive_download_bytes", return_value=buf.getvalue()
            ), patch.object(sc, "_drive_upload_media", side_effect=fake_upload):
                out = gs.update_rows(sid, "Gastos", 2, [["agosto", "Uber"]])
        finally:
            gs.clear_spreadsheet_kind_cache()
        self.assertEqual(out["source"], "xlsx")
        self.assertEqual(uploaded["id"], sid)
        saved = load_workbook(io.BytesIO(uploaded["data"]))
        try:
            self.assertEqual(saved["Gastos"]["A2"].value, "agosto")
            self.assertEqual(saved["Gastos"]["B2"].value, "Uber")
        finally:
            saved.close()

    def test_append_gastos_rows_writes_under_last_row_of_drive_xlsx(self):
        import io
        from unittest.mock import patch

        from openpyxl import Workbook, load_workbook

        from facturia_matching.padron.excel import google_sheets as gs
        from facturia_matching.padron.excel import sheet_client as sc
        from facturia_matching.padron.excel import sheet_loader as sl

        gs.clear_spreadsheet_kind_cache()
        sl.reset_cache()
        header = [
            "Mes",
            "Sucursal",
            "Proveedor",
            "Concepto",
            "Fecha",
            "Monto",
            "Fecha de pago",
            "Mes de pago",
            "Forma de pago",
            "Categoría gasto",
            "Observación",
            "Estado de Deuda",
        ]
        wb = Workbook()
        ws = wb.active
        ws.title = "Gastos"
        ws.append(header)
        ws.append(
            ["agosto", "San Juan", "Verdulero", "Insumos", "24/08/2026", "$1,00"]
            + [""] * 6
        )
        ws["C2"] = "Verdulero"
        config = wb.create_sheet("Config")
        config["A1"] = "Proveedores"
        config["A2"] = "Verdulero"
        buf = io.BytesIO()
        wb.save(buf)
        blob = buf.getvalue()
        sid = "1bCncEo4Emjmi5PUP2hvSkDQmR7F4t0Mw"
        meta = {
            "name": "gastos.xlsx",
            "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        }
        uploaded = {}
        downloads = {"n": 0}

        def fake_download(file_id, timeout=30):
            downloads["n"] += 1
            return blob

        def fake_upload(file_id, data, mime, timeout=60):
            uploaded["id"] = file_id
            uploaded["data"] = data
            return {"id": file_id}

        row = ["agosto", "San Juan", "Uber", "Otros", "28/08/2026", "$2.000,00"] + [""] * 6
        try:
            gs._spreadsheet_kind[sid] = "xlsx"
            with patch.object(gs, "service_account_configured", return_value=True), patch.object(
                sc, "_drive_file_meta", return_value=meta
            ), patch.object(sc, "_drive_download_bytes", side_effect=fake_download), patch.object(
                sc, "_drive_upload_media", side_effect=fake_upload
            ):
                out = gs.append_gastos_rows(sid, [row], sheet_gid="0")
        finally:
            gs.clear_spreadsheet_kind_cache()
            sl.reset_cache()
        self.assertEqual(out["start_row"], 3)
        self.assertEqual(out["sheet_title"], "Gastos")
        self.assertEqual(out["appended"], 1)
        self.assertEqual(uploaded["id"], sid)
        self.assertEqual(downloads["n"], 1)
        saved = load_workbook(io.BytesIO(uploaded["data"]))
        try:
            self.assertEqual(saved["Gastos"]["C2"].value, "Verdulero")
            self.assertEqual(saved["Gastos"]["C3"].value, "Uber")
            self.assertEqual(saved["Gastos"]["F3"].value, "$2.000,00")
            self.assertEqual(saved["Config"]["A1"].value, "Proveedores")
            self.assertEqual(saved["Config"]["A2"].value, "Verdulero")
        finally:
            saved.close()

    def test_map_factura(self):
        from facturia_matching.padron.excel.process_to_invoice import (
            factura_to_invoice_input,
            invoices_from_process_row,
        )

        fac = {
            "proveedor": {"razon_social": "Carrefour", "cuit": "30-54668899-9"},
            "forma_de_pago": "Efectivo",
            "tipo_comprobante": "FACTURA A",
            "items": [
                {"descripcion": "Café", "unidad_medida": "kg"},
                {"descripcion": "Leche", "unidad_medida": "l"},
            ],
        }
        inv = factura_to_invoice_input(fac, company_id=7)
        self.assertEqual(inv["proveedor"], "Carrefour")
        self.assertEqual(inv["cuit"], "30-54668899-9")
        self.assertEqual(inv["lineas"], ["Café", "Leche"])
        self.assertEqual(inv["unidades_medida"], ["kg", "l"])
        self.assertEqual(inv["forma_pago"], "Efectivo")
        self.assertEqual(inv["company_id"], 7)

        row = {
            "company_id": 3,
            "json_data": json.dumps(
                {"facturas": [{"json": {"factura": fac}}]},
                ensure_ascii=False,
            ),
        }
        drafts = invoices_from_process_row(row)
        self.assertEqual(len(drafts), 1)
        self.assertEqual(drafts[0]["company_id"], 3)
        self.assertEqual(drafts[0]["lineas"], ["Café", "Leche"])


if __name__ == "__main__":
    unittest.main()
