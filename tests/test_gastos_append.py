"""Route tests for POST /api/padron-excel/sheets/append (+ /gastos/append alias)."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from facturia_matching.api.route_padron_sheets import router


def _app_client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


_CFG = {
    "company_id": 0,
    "spreadsheet_id": "1klqwF-8c-xnXvHB1GJ2f8x9vOoJi4-PB-HavIh1wULA",
    "gastos_sheet_gid": "541219037",
}

_ROW = [
    "agosto",
    "San Juan",
    "Verdulero",
    "Insumos",
    "24/08/2026",
    "$62.000,00",
    "",
    "",
    "Efectivo",
    "CMV",
    "",
    "Pagado",
]


class TestSheetsAppendRoute(unittest.TestCase):
    def test_empty_rows_400(self):
        client = _app_client()
        with patch(
            "facturia_matching.api.route_padron_sheets.service_account_configured",
            return_value=True,
        ):
            res = client.post(
                "/api/padron-excel/sheets/append",
                json={"company_id": 0, "rows": [], "sheet_gid": "541219037"},
            )
        self.assertEqual(res.status_code, 400)
        self.assertIn("rows vacío", res.json()["detail"])

    def test_missing_tab_400(self):
        client = _app_client()
        with patch(
            "facturia_matching.api.route_padron_sheets.service_account_configured",
            return_value=True,
        ), patch(
            "facturia_matching.api.route_padron_sheets.cfg_store.get_config",
            return_value=_CFG,
        ):
            res = client.post(
                "/api/padron-excel/sheets/append",
                json={"company_id": 0, "rows": [_ROW]},
            )
        self.assertEqual(res.status_code, 400)
        self.assertIn("sheet_title", res.json()["detail"])

    def test_sa_missing_400(self):
        client = _app_client()
        with patch(
            "facturia_matching.api.route_padron_sheets.service_account_configured",
            return_value=False,
        ):
            res = client.post(
                "/api/padron-excel/sheets/append",
                json={
                    "company_id": 0,
                    "rows": [_ROW],
                    "sheet_gid": "541219037",
                },
            )
        self.assertEqual(res.status_code, 400)
        self.assertIn("GOOGLE_SERVICE_ACCOUNT_JSON", res.json()["detail"])

    def test_happy_path_with_tab(self):
        client = _app_client()
        with patch(
            "facturia_matching.api.route_padron_sheets.service_account_configured",
            return_value=True,
        ), patch(
            "facturia_matching.api.route_padron_sheets.cfg_store.get_config",
            return_value=_CFG,
        ), patch(
            "facturia_matching.api.route_padron_sheets.append_gastos_rows",
            return_value={
                "spreadsheet_id": _CFG["spreadsheet_id"],
                "sheet_title": "Gastos 2026",
                "appended": 1,
                "updated_range": "'Gastos 2026'!A2442:L2442",
                "start_row": 2442,
            },
        ) as append_mock, patch(
            "facturia_matching.api.route_padron_sheets.reset_cache"
        ), patch(
            "facturia_matching.api.route_padron_sheets.clear_gastos_history_cache"
        ), patch(
            "facturia_matching.api.route_padron_sheets.invalidate_data_cache"
        ):
            res = client.post(
                "/api/padron-excel/sheets/append",
                json={
                    "company_id": 0,
                    "rows": [_ROW],
                    "sheet_gid": "541219037",
                    "sheet_title": "Gastos 2026",
                },
            )
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["appended"], 1)
        self.assertEqual(data["sheet_title"], "Gastos 2026")
        self.assertEqual(data["sheet_gid"], "541219037")
        append_mock.assert_called_once()
        _args, kwargs = append_mock.call_args
        self.assertEqual(kwargs.get("sheet_gid"), "541219037")
        self.assertEqual(kwargs.get("sheet_title"), "Gastos 2026")
        self.assertEqual(kwargs.get("n_cols"), 12)

    def test_id_template_pads_n_cols(self):
        client = _app_client()
        template = {
            "id": 9,
            "sheets": [
                {
                    "name": "Gastos",
                    "columns": [
                        {"header_label": "Mes"},
                        {"header_label": "Proveedor"},
                        {"header_label": "Monto"},
                    ],
                }
            ],
        }
        with patch(
            "facturia_matching.api.route_padron_sheets.service_account_configured",
            return_value=True,
        ), patch(
            "facturia_matching.api.route_padron_sheets.cfg_store.get_config",
            return_value=_CFG,
        ), patch(
            "facturia_matching.persistence.export_template_store.load_export_template",
            return_value=template,
        ), patch(
            "facturia_matching.api.route_padron_sheets.append_gastos_rows",
            return_value={
                "spreadsheet_id": _CFG["spreadsheet_id"],
                "sheet_title": "Gastos 2026",
                "appended": 1,
                "updated_range": "A10:C10",
                "start_row": 10,
            },
        ) as append_mock, patch(
            "facturia_matching.api.route_padron_sheets.reset_cache"
        ), patch(
            "facturia_matching.api.route_padron_sheets.clear_gastos_history_cache"
        ), patch(
            "facturia_matching.api.route_padron_sheets.invalidate_data_cache"
        ):
            res = client.post(
                "/api/padron-excel/sheets/append",
                json={
                    "company_id": 0,
                    "sheet_gid": "541219037",
                    "id_template": 9,
                    "template_sheet": "Gastos",
                    "rows": [["agosto", "Verdulero"]],
                },
            )
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.assertEqual(data["columns"], ["Mes", "Proveedor", "Monto"])
        self.assertEqual(append_mock.call_args.kwargs.get("n_cols"), 3)

    def test_gastos_alias_falls_back_to_config_gid(self):
        client = _app_client()
        with patch(
            "facturia_matching.api.route_padron_sheets.service_account_configured",
            return_value=True,
        ), patch(
            "facturia_matching.api.route_padron_sheets.cfg_store.get_config",
            return_value=_CFG,
        ), patch(
            "facturia_matching.api.route_padron_sheets.append_gastos_rows",
            return_value={
                "spreadsheet_id": _CFG["spreadsheet_id"],
                "sheet_title": "Gastos",
                "appended": 1,
                "updated_range": "Gastos!A2442:L2442",
            },
        ) as append_mock, patch(
            "facturia_matching.api.route_padron_sheets.reset_cache"
        ), patch(
            "facturia_matching.api.route_padron_sheets.clear_gastos_history_cache"
        ), patch(
            "facturia_matching.api.route_padron_sheets.invalidate_data_cache"
        ):
            res = client.post(
                "/api/padron-excel/gastos/append",
                json={"company_id": 0, "rows": [_ROW]},
            )
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(append_mock.call_args.kwargs.get("sheet_gid"), "541219037")


if __name__ == "__main__":
    unittest.main()
