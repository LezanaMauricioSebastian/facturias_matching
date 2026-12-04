"""Miguitas Gastos: cliente (login / re-login), matching, payload, dedupe e import (HTTP mockeado)."""

from __future__ import annotations

import json
import unittest
from unittest import mock

from facturia_matching.miguitas import export, matching
from facturia_matching.miguitas.client import (
    MiguitasClient,
    MiguitasError,
    MiguitasNotConfiguredError,
)

CATALOG = {
    "proveedores": [
        {"id": 225, "razon_social": " PAN BGD S.R.L.", "nombre_fantasia": "Bragado Panificacion",
         "cuit": "30-71700362-0", "activo": True},
        {"id": 82, "razon_social": "Luca Ernesto Vicente", "nombre_fantasia": "Luca",
         "cuit": "20-22784312-9", "activo": True},
    ],
    "categorias": [
        {"id": 15, "nombre": "Panificados"},
        {"id": 19, "nombre": "Alquileres y expensas"},
    ],
    "centros_costo": [{"id": 2, "nombre": "Local Italia"}, {"id": 3, "nombre": "Local Alberdi"}],
    "tipos_comprobante": [
        {"id": 1, "nombre": "Factura A", "letra": "A", "tipo": "factura"},
        {"id": 2, "nombre": "Factura B", "letra": "B", "tipo": "factura"},
        {"id": 3, "nombre": "Factura C", "letra": "C", "tipo": "factura"},
        {"id": 4, "nombre": "Nota de Crédito A", "letra": "A", "tipo": "nota_credito"},
    ],
    "alicuotas_iva": [
        {"id": 1, "descripcion": "21%", "porcentaje": 21.0},
        {"id": 2, "descripcion": "10.5%", "porcentaje": 10.5},
        {"id": 3, "descripcion": "27%", "porcentaje": 27.0},
        {"id": 4, "descripcion": "Exento", "porcentaje": 0.0},
        {"id": 5, "descripcion": "No gravado", "porcentaje": 0.0},
    ],
}


class FakeClient:
    """Reemplaza MiguitasClient: historial por proveedor y registro de altas."""

    def __init__(self, facturas=None, detalles=None, fail_create=False):
        self.facturas = facturas or {}
        self.detalles = detalles or {}
        self.created = []
        self.fail_create = fail_create

    def list_facturas(self, **filters):
        return self.facturas.get(filters.get("proveedor_id"), [])

    def get_factura(self, factura_id):
        return self.detalles[factura_id]

    def create_factura(self, payload):
        if self.fail_create:
            raise MiguitasError("Miguitas POST /facturas → 422: boom", status=422)
        self.created.append(payload)
        return {"id": 1000 + len(self.created)}


def _fac(**kw):
    base = {
        "proveedor": {"razon_social": "PAN BGD S.R.L.", "cuit": "30-71700362-0"},
        "numero_factura": "00005-00001234",
        "fecha": "12/11/2026",
        "tipo_comprobante": "Factura A",
        "subtotal": "100000,00",
        "iva_21": "21000,00",
        "total": "121000,00",
        "items": [{"descripcion": "Pan frances"}],
    }
    base.update(kw)
    return base


def _row(*facs):
    return {"json_data": json.dumps({"facturas": [{"json": {"factura": f}} for f in facs]})}


HISTORY = FakeClient(
    facturas={225: [{"id": 7, "fecha_emision": "2026-10-01", "estado": "pendiente"}]},
    detalles={7: {"categorias": [{"categoria_id": 15}], "centros_costo": [{"centro_costo_id": 2}]}},
)


class FakeResponse:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body if body is not None else {}
        self.content = b"x"
        self.text = json.dumps(self._body)

    def json(self):
        return self._body


class ClientTests(unittest.TestCase):
    def test_not_configured(self):
        c = MiguitasClient("https://x.test", "", "", session=mock.Mock())
        with self.assertRaises(MiguitasNotConfiguredError):
            c.login()

    def test_base_gets_api_suffix(self):
        self.assertEqual(MiguitasClient("https://x.test/", "a", "b").base, "https://x.test/api")
        self.assertEqual(MiguitasClient("https://x.test/api", "a", "b").base, "https://x.test/api")

    def test_relogin_on_401(self):
        s = mock.Mock()
        s.post.side_effect = [
            FakeResponse(200, {"access_token": "t1", "usuario": {"rol": "Operador"}}),
            FakeResponse(200, {"access_token": "t2", "usuario": {"rol": "Operador"}}),
        ]
        s.request.side_effect = [FakeResponse(401, {"detail": "expired"}), FakeResponse(200, [{"id": 1}])]
        c = MiguitasClient("https://x.test", "a@b.c", "pw", session=s)
        self.assertEqual(c.list_facturas(), [{"id": 1}])
        self.assertEqual(s.post.call_count, 2)
        auth = [call.kwargs["headers"]["Authorization"] for call in s.request.call_args_list]
        self.assertEqual(auth, ["Bearer t1", "Bearer t2"])

    def test_403_mentions_operator_role(self):
        s = mock.Mock()
        s.post.return_value = FakeResponse(200, {"access_token": "t"})
        s.request.return_value = FakeResponse(403, {"detail": "No tenés permisos"})
        c = MiguitasClient("https://x.test", "a@b.c", "pw", session=s)
        with self.assertRaises(MiguitasError) as ctx:
            c.list_proveedores()
        self.assertEqual(ctx.exception.status, 403)
        self.assertIn("Operador", str(ctx.exception))

    def test_login_rejected(self):
        s = mock.Mock()
        s.post.return_value = FakeResponse(401, {"detail": "bad"})
        c = MiguitasClient("https://x.test", "a@b.c", "pw", session=s)
        with self.assertRaises(MiguitasError) as ctx:
            c.login()
        self.assertEqual(ctx.exception.status, 401)


class MatchingTests(unittest.TestCase):
    def test_split_numero(self):
        self.assertEqual(matching.split_numero("00005-00001234"), ("0005", "00001234"))
        self.assertEqual(matching.split_numero("1-2"), ("0001", "00000002"))
        self.assertEqual(matching.split_numero("000100001234"), ("0001", "00001234"))
        self.assertEqual(matching.split_numero("1234"), ("", ""))

    def test_tipo_comprobante(self):
        t = CATALOG["tipos_comprobante"]
        self.assertEqual(matching.match_tipo_comprobante("Factura A", t)["id"], 1)
        self.assertEqual(matching.match_tipo_comprobante("FACTURA B", t)["id"], 2)
        self.assertEqual(matching.match_tipo_comprobante("Factura M", t)["id"], 1)
        self.assertEqual(matching.match_tipo_comprobante("Nota de Crédito A", t)["id"], 4)
        self.assertIsNone(matching.match_tipo_comprobante("Ticket", t))

    def test_proveedor_by_cuit_returns_id(self):
        hit = matching.match_proveedor("", "30-71700362-0", CATALOG["proveedores"])
        self.assertEqual(hit["id"], 225)
        hit = matching.match_proveedor("Pan BGD SRL", "", CATALOG["proveedores"])
        self.assertEqual(hit["id"], 225)
        self.assertIsNone(matching.match_proveedor("Nadie SA", "30-00000000-0", CATALOG["proveedores"]))

    def test_alicuotas_single_rate(self):
        d = matching.parse_factura(_fac())
        res = matching.resolve_alicuotas(d, CATALOG["alicuotas_iva"])
        self.assertEqual(res["alicuotas_iva"], [{"alicuota_iva_id": 1, "importe_neto": 100000.0}])
        self.assertFalse(res["issues"])

    def test_alicuotas_zero_iva_is_no_gravado(self):
        d = matching.parse_factura(_fac(iva_21="", subtotal="500", total="500"))
        res = matching.resolve_alicuotas(d, CATALOG["alicuotas_iva"])
        self.assertEqual(res["alicuotas_iva"], [{"alicuota_iva_id": 5, "importe_neto": 500.0}])

    def test_alicuotas_two_rates_residual_goes_to_largest(self):
        d = matching.parse_factura(
            _fac(subtotal="200000,01", iva_21="21000,00", iva_10_5="10500,00", total="231500,01")
        )
        res = matching.resolve_alicuotas(d, CATALOG["alicuotas_iva"])
        self.assertEqual(len(res["alicuotas_iva"]), 2)
        self.assertAlmostEqual(sum(a["importe_neto"] for a in res["alicuotas_iva"]), 200000.01, places=2)

    def test_alicuotas_exempt_remainder(self):
        d = matching.parse_factura(_fac(subtotal="150000,00", total="171000,00"))
        res = matching.resolve_alicuotas(d, CATALOG["alicuotas_iva"])
        ids = {a["alicuota_iva_id"]: a["importe_neto"] for a in res["alicuotas_iva"]}
        self.assertEqual(ids, {1: 100000.0, 5: 50000.0})
        self.assertTrue(res["warnings"])

    def test_alicuotas_infer_rate_without_breakdown(self):
        d = matching.parse_factura(_fac(iva_21="", iva_monto="10500", subtotal="100000", total="110500"))
        res = matching.resolve_alicuotas(d, CATALOG["alicuotas_iva"])
        self.assertEqual(res["alicuotas_iva"][0]["alicuota_iva_id"], 2)

    def test_history_suggestion(self):
        s = matching.suggest_from_history(HISTORY, 225)
        self.assertEqual(s, {"categoria_id": 15, "centro_costo_id": 2})


class PayloadTests(unittest.TestCase):
    def resolve(self, fac, client=HISTORY, **kw):
        return export.resolve_comprobante(matching.parse_factura(fac), CATALOG, client=client, **kw)

    def test_full_payload_valid(self):
        c = self.resolve(_fac())
        self.assertTrue(c["importable"], c["issues"])
        p = c["payload"]
        self.assertEqual(p["proveedor_id"], 225)
        self.assertEqual(p["tipo_comprobante_id"], 1)
        self.assertEqual((p["punto_venta"], p["numero"]), ("0005", "00001234"))
        self.assertEqual(p["fecha_emision"], "2026-11-12")
        self.assertEqual(p["alicuota_iva_id"], 1)
        self.assertEqual(p["categorias"], [{"categoria_id": 15, "importe": 121000.0}])
        self.assertEqual(p["centros_costo"], [{"centro_costo_id": 2, "importe": 121000.0}])
        self.assertEqual(c["categoria_source"], "historial")

    def test_missing_proveedor_blocks(self):
        c = self.resolve(_fac(proveedor={"razon_social": "Nadie SA", "cuit": "30-00000000-0"}))
        self.assertFalse(c["importable"])
        self.assertTrue(any("proveedor" in i.lower() for i in c["issues"]))

    def test_total_mismatch_blocks(self):
        c = self.resolve(_fac(total="130000,00"))
        self.assertFalse(c["importable"])
        self.assertTrue(any("total no coincide" in i for i in c["issues"]))

    def test_unknown_tipo_blocks_and_override_fixes(self):
        fac = _fac(tipo_comprobante="Ticket")
        self.assertFalse(self.resolve(fac)["importable"])
        fixed = self.resolve(fac, overrides={"tipo_comprobante_id": 2})
        self.assertTrue(fixed["importable"], fixed["issues"])

    def test_overrides_categoria_and_numero(self):
        c = self.resolve(_fac(), overrides={"categoria_id": 19, "centro_costo_id": 3, "numero": "77"})
        p = c["payload"]
        self.assertEqual(p["categorias"][0]["categoria_id"], 19)
        self.assertEqual(p["centros_costo"][0]["centro_costo_id"], 3)
        self.assertEqual(p["numero"], "00000077")
        self.assertEqual(c["categoria_source"], "override")

    def test_fuzzy_category_fallback_without_history(self):
        empty = FakeClient()
        c = self.resolve(_fac(items=[{"descripcion": "Panificados"}]), client=empty)
        self.assertEqual(c["categoria_id"], 15)
        self.assertEqual(c["categoria_source"], "descripción")
        self.assertTrue(c["importable"])  # sin centro de costo es solo warning

    def test_no_history_when_disabled(self):
        c = self.resolve(_fac(items=[{"descripcion": "xyz"}]), client=HISTORY, use_history=False)
        self.assertIsNone(c["categoria_id"])
        self.assertTrue(c["warnings"])

    def test_validate_split_must_match_total(self):
        p = self.resolve(_fac())["payload"]
        p["categorias"] = [{"categoria_id": 15, "importe": 1.0}]
        self.assertTrue(any("categorías" in i for i in export.validate_payload(p)))


class ImportTests(unittest.TestCase):
    def test_requires_confirm(self):
        with self.assertRaises(ValueError):
            export.import_process(_row(_fac()), confirm=False, client=FakeClient(), catalog=CATALOG)

    def test_creates_and_skips_duplicates(self):
        client = FakeClient(
            facturas={
                225: [
                    {"id": 9, "estado": "pendiente", "punto_venta": "0005", "numero": "00001234",
                     "tipo_comprobante": "Factura A", "fecha_emision": "2026-10-01"},
                ],
                82: [],
            },
        )
        dup = _fac()  # mismo pv/numero/tipo que la existente
        new = _fac(numero_factura="00005-00009999")
        res = export.import_process(_row(dup, new), confirm=True, client=client, catalog=CATALOG)
        self.assertEqual(len(client.created), 1)
        self.assertEqual(client.created[0]["numero"], "00009999")
        self.assertEqual(res["skipped_duplicates"][0]["factura_id"], 9)
        self.assertEqual([c["index"] for c in res["created"]], [1])
        self.assertTrue(res["ok"])

    def test_annulled_duplicate_does_not_block(self):
        client = FakeClient(
            facturas={225: [{"id": 9, "estado": "anulada", "punto_venta": "0005", "numero": "00001234",
                             "tipo_comprobante": "Factura A", "fecha_emision": "2026-10-01"}]}
        )
        export.import_process(_row(_fac()), confirm=True, client=client, catalog=CATALOG)
        self.assertEqual(len(client.created), 1)

    def test_invalid_goes_to_errors_and_does_not_stop_others(self):
        bad = _fac(proveedor={"razon_social": "Nadie SA", "cuit": "30-00000000-0"})
        client = FakeClient()
        res = export.import_process(_row(bad, _fac()), confirm=True, client=client, catalog=CATALOG)
        self.assertEqual(len(client.created), 1)
        self.assertEqual(res["errors"][0]["stage"], "validation")
        self.assertFalse(res["ok"])

    def test_api_error_is_reported(self):
        client = FakeClient(fail_create=True)
        res = export.import_process(_row(_fac()), confirm=True, client=client, catalog=CATALOG)
        self.assertEqual(res["errors"][0]["status"], 422)
        self.assertEqual(res["errors"][0]["stage"], "api")
        self.assertFalse(res["ok"])

    def test_only_filters_comprobantes(self):
        client = FakeClient()
        res = export.import_process(
            _row(_fac(), _fac(numero_factura="00005-00009999")),
            confirm=True, only=[1], client=client, catalog=CATALOG,
        )
        self.assertEqual([c["index"] for c in res["created"]], [1])


class RouteTests(unittest.TestCase):
    def test_import_without_confirm_is_400(self):
        from fastapi import HTTPException

        from facturia_matching.api import route_miguitas as routes

        with self.assertRaises(HTTPException) as ctx:
            routes.miguitas_import(routes.ImportRequest(process_number=1, confirm=False))
        self.assertEqual(ctx.exception.status_code, 400)

    def test_overrides_exclude_unset(self):
        from facturia_matching.api import route_miguitas as routes

        o = routes._overrides_by_index([routes.ComprobanteOverride(index=2, categoria_id=19)])
        self.assertEqual(o, {2: {"categoria_id": 19}})

    def test_mcp_import_requires_confirm(self):
        from facturia_matching.mcp.tools_miguitas import tool_import_miguitas

        res = tool_import_miguitas("1", confirm=False)
        self.assertFalse(res["ok"])

    def test_mcp_preview_summary(self):
        from facturia_matching.mcp import tools_miguitas

        prev = export.preview_process(
            _row(_fac()), client=HISTORY, catalog=CATALOG, check_duplicates=False
        )
        prev["process_number"] = 1
        out = tools_miguitas._summarize(prev)
        self.assertEqual(out["ready_to_import"], 1)
        self.assertEqual(out["comprobantes"][0]["proveedor_miguitas"], "PAN BGD S.R.L.")

    def test_router_is_registered(self):
        from fastapi.testclient import TestClient

        from facturia_matching.main import app

        client = TestClient(app)
        # Sin confirm responde 400 (la ruta existe y no toca MySQL ni Miguitas).
        self.assertEqual(client.post("/api/miguitas/import", json={"process_number": 1}).status_code, 400)
        self.assertEqual(client.get("/static/miguitas.html").status_code, 200)


if __name__ == "__main__":
    unittest.main()
