"""Miguitas: autosave de ediciones (rutas + MCP). MySQL y Miguitas mockeados."""

from __future__ import annotations

import json
import unittest
from unittest import mock

from facturia_matching.api import route_miguitas as routes
from facturia_matching.mcp import tools_miguitas
from facturia_matching.miguitas import drafts
from test_miguitas import CATALOG, FakeClient, _fac, _row


class _Conn:
    """Una sola fila en memoria: alcanza para INSERT … ON DUPLICATE / SELECT."""

    store: dict = {}

    def cursor(self, dictionary=False):
        return self

    def execute(self, sql, params=()):
        if "INSERT" in sql:
            self.store[params[0]] = params[2]
        elif "SELECT" in sql:
            self.found = self.store.get(params[0])

    def fetchone(self):
        return {"data": self.found} if self.found else None

    def commit(self):
        pass

    close = commit


class DraftTests(unittest.TestCase):
    def setUp(self):
        self.row = {**_row(_fac(), _fac(numero_factura="00005-00009999")), "id": 77, "company_id": 7}
        self.client = FakeClient(facturas={225: []})
        _Conn.store = {}
        for target, kw in (
            ("facturia_matching.miguitas.drafts.get_mysql_connection", {"side_effect": _Conn}),
            ("facturia_matching.persistence.back_check.get_process", {"side_effect": lambda *a, **k: self.row}),
            ("facturia_matching.miguitas.export.get_client", {"return_value": self.client}),
            ("facturia_matching.miguitas.export.load_catalog", {"return_value": CATALOG}),
            ("facturia_matching.miguitas.memory.lookup_gasto_memory",
             {"return_value": {"categoria_id": 15, "centro_costo_id": 2}}),
            ("facturia_matching.miguitas.memory.upsert_gasto_memory", {}),
        ):
            p = mock.patch(target, **kw)
            p.start()
            self.addCleanup(p.stop)
        env = mock.patch.dict("os.environ", {"MIGUITAS_EMPRESAS": "7"})
        env.start()
        self.addCleanup(env.stop)

    def _save(self, *comps):
        body = routes.DraftRequest(comprobantes=[routes.DraftComprobante(**c) for c in comps])
        return routes.miguitas_save_draft(1, body)

    def test_reopen_restores_only_what_was_edited(self):
        self._save({"index": 0, "punto_venta": "9142", "numero": "50743"})
        comps = routes.miguitas_proceso(1, empresa=None)["comprobantes"]
        self.assertEqual(comps[0]["payload"]["punto_venta"], "9142")
        self.assertEqual(comps[0]["payload"]["numero"], "00050743")
        self.assertEqual(comps[0]["saved"], {"index": 0, "punto_venta": "9142", "numero": "50743"})
        self.assertIsNone(comps[1]["saved"])
        self.assertEqual(self.client.created, [])

    def test_regenerate_ignores_saved(self):
        self._save({"index": 0, "punto_venta": "9142"})
        comps = routes.miguitas_proceso(1, empresa=None, regenerate=True)["comprobantes"]
        self.assertEqual(comps[0]["payload"]["punto_venta"], "0005")

    def test_reprocessed_comprobante_does_not_get_foreign_edits(self):
        self._save({"index": 0, "punto_venta": "9142"}, {"index": 1, "numero": "3"})
        facs = json.loads(self.row["json_data"])
        facs["facturas"][0]["json"]["factura"]["numero_factura"] = "00008-00000008"
        self.row = {**self.row, "json_data": json.dumps(facs)}
        self.assertEqual(list(drafts.load_draft(self.row)), [1])

    def test_unreadable_draft_does_not_break_preview(self):
        with mock.patch.object(drafts, "load_draft", side_effect=RuntimeError("db")):
            out = routes.miguitas_proceso(1, empresa=None)
        self.assertTrue(out["draft_error"])
        self.assertEqual(len(out["comprobantes"]), 2)

    def test_save_respects_empresa_guard(self):
        from fastapi import HTTPException

        self.row = {**self.row, "company_id": 3}
        with self.assertRaises(HTTPException) as ctx:
            self._save({"index": 0, "punto_venta": "1"})
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertEqual(_Conn.store, {})

    def test_mcp_imports_what_the_preview_showed(self):
        self._save({"index": 0, "punto_venta": "9142"}, {"index": 1, "excluded": True})
        prev = tools_miguitas.tool_preview_miguitas("1")
        self.assertEqual(prev["ready_to_import"], 1)
        res = tools_miguitas.tool_import_miguitas("1", confirm=True, overrides=[{"index": 0, "numero": "77"}])
        self.assertEqual([c["index"] for c in res["created"]], [0])
        self.assertEqual(self.client.created[0]["punto_venta"], "9142")
        self.assertEqual(self.client.created[0]["numero"], "00000077")

    def test_mcp_without_draft_is_unchanged(self):
        res = tools_miguitas.tool_import_miguitas("1", confirm=True)
        self.assertEqual(len(res["created"]), 2)


if __name__ == "__main__":
    unittest.main()
