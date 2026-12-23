"""Route tests for the READ-ONLY POST /api/padron-excel/sheets/next-row."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from facturia_matching.api.route_padron_sheets import router
from facturia_matching.padron.excel import google_sheets as gs

_SID = "1klqwF-8c-xnXvHB1GJ2f8x9vOoJi4-PB-HavIh1wULA"
_GID = "541219037"
_CFG = {"company_id": 0, "spreadsheet_id": _SID, "gastos_sheet_gid": _GID}
_META = {
    "spreadsheet_id": _SID,
    "title": "Libro",
    "sheets": [{"title": "Gastos 2026", "sheet_id": int(_GID), "gid": _GID, "index": 0}],
}
_HEADER = [
    "Mes", "Sucursal", "Proveedor", "Concepto", "Fecha", "Monto",
    "Fecha de pago", "Mes de pago", "Forma de pago", "Categoría gasto",
    "Observaciones", "Estado de Deuda",
]  # fmt: skip


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def _banner_raw(real_rows: int = 5, filler: int = 800):
    raw = [
        ["", "", "JLGN S.R.L.", "Libro de gastos 2026"],
        ["", "", "30-71756972-1"],
        list(_HEADER),
    ]
    for k in range(real_rows):
        raw.append(
            ["agosto", "San Juan", f"Prov{k}", "Insumos", "24/08/2026", "$1,00"]
            + ["", "", "", "Varios", "", "Pagado"]
        )
    raw.extend([[""] * 11 + ["Debe"] for _ in range(filler)])
    return raw


def _patches(raw):
    return [
        patch(
            "facturia_matching.api.route_padron_sheets.service_account_configured",
            return_value=True,
        ),
        patch(
            "facturia_matching.api.route_padron_sheets.cfg_store.get_config",
            return_value=_CFG,
        ),
        patch.object(gs, "list_spreadsheet_sheets", return_value=_META),
        patch(
            "facturia_matching.padron.excel.sheet_loader.fetch_sheet_raw_rows",
            return_value=raw,
        ),
    ]


class TestSheetsNextRow(unittest.TestCase):
    def _post(self, raw, body, extra_patches=()):
        client = _client()
        ps = _patches(raw) + list(extra_patches)
        for p in ps:
            p.start()
        try:
            return client.post("/api/padron-excel/sheets/next-row", json=body)
        finally:
            for p in reversed(ps):
                p.stop()

    def test_banner_header_row3_and_filler_returns_row_after_real_data(self):
        res = self._post(
            _banner_raw(),
            {"spreadsheet_id": _SID, "sheet_gid": _GID, "sheet_title": "Gastos 2026"},
        )
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.assertEqual(data["header_row"], 3)
        self.assertEqual(data["last_data_row"], 8)
        self.assertEqual(data["next_row"], 9)
        self.assertEqual(data["n_cols"], 12)
        self.assertEqual(data["reference_columns"], {"proveedor": "C", "concepto": "D"})
        self.assertEqual(data["spreadsheet_id"], _SID)
        self.assertEqual(data["sheet_title"], "Gastos 2026")
        self.assertEqual(data["sheet_gid"], _GID)
        self.assertEqual(data["source"], "google")

    def test_resolves_tab_from_gid_only_and_config_spreadsheet(self):
        res = self._post(_banner_raw(), {"sheet_gid": _GID})
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.assertEqual(data["spreadsheet_id"], _SID)
        self.assertEqual(data["sheet_title"], "Gastos 2026")
        self.assertEqual(data["next_row"], 9)

    def test_no_header_detected_falls_back(self):
        raw = [["a", "b"], ["x", ""], ["", ""], ["y", ""]]
        res = self._post(raw, {"spreadsheet_id": _SID, "sheet_gid": _GID})
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.assertIsNone(data["header_row"])
        self.assertEqual(data["reference_columns"], {})
        self.assertEqual(data["next_row"], 5)

    def test_id_template_sets_n_cols(self):
        template = {
            "id": 9,
            "sheets": [
                {"name": "Gastos", "columns": [{"header_label": h} for h in _HEADER[:7]]}
            ],
        }
        res = self._post(
            _banner_raw(),
            {"sheet_gid": _GID, "id_template": 9, "template_sheet": "Gastos"},
            extra_patches=[
                patch(
                    "facturia_matching.persistence.export_template_store.load_export_template",
                    return_value=template,
                )
            ],
        )
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["n_cols"], 7)
        self.assertEqual(res.json()["next_row"], 9)

    def test_missing_tab_400_and_sa_missing_400(self):
        res = self._post(_banner_raw(), {"spreadsheet_id": _SID})
        self.assertEqual(res.status_code, 400)
        self.assertIn("sheet_title", res.json()["detail"])
        with patch(
            "facturia_matching.api.route_padron_sheets.service_account_configured",
            return_value=False,
        ):
            res = _client().post(
                "/api/padron-excel/sheets/next-row",
                json={"spreadsheet_id": _SID, "sheet_gid": _GID},
            )
        self.assertEqual(res.status_code, 400)
        self.assertIn("GOOGLE_SERVICE_ACCOUNT_JSON", res.json()["detail"])

    def test_fetch_error_is_502(self):
        client = _client()
        with patch(
            "facturia_matching.api.route_padron_sheets.service_account_configured",
            return_value=True,
        ), patch(
            "facturia_matching.api.route_padron_sheets.cfg_store.get_config",
            return_value=_CFG,
        ), patch.object(gs, "list_spreadsheet_sheets", return_value=_META), patch(
            "facturia_matching.padron.excel.sheet_loader.fetch_sheet_raw_rows",
            side_effect=RuntimeError("boom"),
        ):
            res = client.post(
                "/api/padron-excel/sheets/next-row",
                json={"spreadsheet_id": _SID, "sheet_gid": _GID},
            )
        self.assertEqual(res.status_code, 502)

    def test_does_not_write_nor_save_nor_invalidate(self):
        targets = [
            "facturia_matching.padron.excel.google_sheets.update_rows",
            "facturia_matching.padron.excel.google_sheets.append_rows",
            "facturia_matching.padron.excel.google_sheets._sheets_api_request",
            "facturia_matching.padron.excel.google_sheets._office_write_rows",
            "facturia_matching.padron.excel.sheet_client._drive_upload_media",
            "facturia_matching.padron.excel.padron_config_store.save_config",
            "facturia_matching.api.route_padron_sheets.cfg_store.save_config",
            "facturia_matching.api.route_padron_sheets.append_gastos_rows",
            "facturia_matching.api.route_padron_sheets.reset_cache",
            "facturia_matching.api.route_padron_sheets.clear_gastos_history_cache",
            "facturia_matching.api.route_padron_sheets.invalidate_data_cache",
        ]
        mocks = [patch(t) for t in targets]
        started = [m.start() for m in mocks]
        try:
            res = self._post(
                _banner_raw(),
                {"spreadsheet_id": _SID, "sheet_gid": _GID, "sheet_title": "Gastos 2026"},
            )
        finally:
            for m in reversed(mocks):
                m.stop()
        self.assertEqual(res.status_code, 200, res.text)
        for target, mock in zip(targets, started):
            mock.assert_not_called()

    def test_next_row_matches_what_append_would_write(self):
        raw = _banner_raw()
        res = self._post(
            raw, {"spreadsheet_id": _SID, "sheet_gid": _GID, "sheet_title": "Gastos 2026"}
        )
        self.assertEqual(res.status_code, 200, res.text)
        captured = {}

        def fake_update(sid, title, start_row, rows, timeout=30):
            captured["start_row"] = start_row
            return {"appended": len(rows), "start_row": start_row}

        row = ["agosto", "San Juan", "Uber", "Otros", "28/08/2026", "$2,00"] + [""] * 5 + ["Pagado"]
        with patch.object(gs, "service_account_configured", return_value=True), patch.object(
            gs, "list_spreadsheet_sheets", return_value=_META
        ), patch(
            "facturia_matching.padron.excel.sheet_loader.fetch_sheet_raw_rows",
            return_value=raw,
        ), patch.object(gs, "update_rows", side_effect=fake_update):
            gs.append_gastos_rows(_SID, [row], sheet_gid=_GID, n_cols=12)
        self.assertEqual(captured["start_row"], res.json()["next_row"])


if __name__ == "__main__":
    unittest.main()
