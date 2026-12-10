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
        {"id": 24, "razon_social": "Zampa Santiago Agustin", "nombre_fantasia": "",
         "cuit": "20-39313013-0", "activo": True},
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
        # Sin proveedor_id → todas (como GET /facturas en Miguitas).
        if "proveedor_id" not in filters or filters.get("proveedor_id") in (None, ""):
            out = []
            for rows in self.facturas.values():
                out.extend(rows)
            return out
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

    def test_inflated_neto_aligns_to_total_not_no_gravado(self):
        """Salta-like: subtotal FacturIA > base IVA, pero total cierra sin exento."""
        d = matching.parse_factura(
            _fac(
                subtotal="294299,87",
                iva_21="48306,17",
                percepcion_iibb="14034,61",
                otros_tributos="15964,36",
                total="308334,50",
            )
        )
        res = matching.resolve_alicuotas(d, CATALOG["alicuotas_iva"])
        self.assertEqual(len(res["alicuotas_iva"]), 1)
        self.assertEqual(res["alicuotas_iva"][0]["alicuota_iva_id"], 1)
        self.assertAlmostEqual(res["importe_neto_ajustado"], 230029.36, places=2)
        self.assertTrue(any("no cierra con el total" in w for w in res["warnings"]))
        self.assertFalse(any("No gravado" in w for w in res["warnings"]))

    def test_parse_keeps_item_dicts_for_ui(self):
        d = matching.parse_factura(
            _fac(items=[{
                "descripcion": "Coca 2L",
                "cantidad": 2,
                "precio_unitario": 100,
                "subtotal_sin_iva": 200,
                "unidad_medida": "UN",
            }])
        )
        self.assertEqual(d["items"][0]["descripcion"], "Coca 2L")
        self.assertEqual(d["items"][0]["cantidad"], 2)
        self.assertEqual(d["items"][0]["subtotal_sin_iva"], 200)
        self.assertEqual(d["items"][0]["unidad_medida"], "UN")
        # Una sola alícuota en el encabezado siembra iva_pct en líneas.
        self.assertEqual(d["items"][0]["iva_pct"], 21.0)

    def test_rebuild_taxes_from_line_iva(self):
        d = matching.parse_factura(_fac(items=[]))
        d["items"] = [
            {"descripcion": "A", "cantidad": 1, "precio_unitario": 100, "subtotal_sin_iva": 100, "iva_pct": 21},
            {"descripcion": "B", "cantidad": 1, "precio_unitario": 50, "subtotal_sin_iva": 50, "iva_pct": 10.5},
        ]
        self.assertTrue(matching.rebuild_taxes_from_line_iva(d))
        self.assertAlmostEqual(d["importe_neto"], 150.0, places=2)
        self.assertAlmostEqual(d["importe_iva"], 26.25, places=2)  # 21 + 5.25
        self.assertAlmostEqual(d["iva_por_tasa"][21.0], 21.0, places=2)
        self.assertAlmostEqual(d["iva_por_tasa"][10.5], 5.25, places=2)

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

    def test_weak_name_match_is_only_a_suggestion(self):
        """«AVILA AGUSTIN» (no existe en Miguitas) no debe asignarse a «Zampa Santiago Agustin»."""
        fac = _fac(proveedor={"razon_social": "AVILA AGUSTIN", "cuit": "20451234340"})
        c = self.resolve(fac)
        self.assertIsNone(c["proveedor"])
        self.assertEqual(c["proveedor_sugerido"]["id"], 24)
        self.assertIsNone(c["payload"]["proveedor_id"])
        self.assertFalse(c["importable"])
        self.assertTrue(any("Sin match seguro" in i for i in c["issues"]))

    def test_operator_can_confirm_suggested_proveedor(self):
        fac = _fac(proveedor={"razon_social": "AVILA AGUSTIN", "cuit": "20451234340"})
        c = self.resolve(fac, overrides={"proveedor_id": 24})
        self.assertEqual(c["payload"]["proveedor_id"], 24)
        self.assertIsNone(c["proveedor_sugerido"])
        self.assertTrue(c["importable"], c["issues"])

    def test_cuit_match_is_confident_even_with_different_name(self):
        c = self.resolve(_fac(proveedor={"razon_social": "Otra razon", "cuit": "30717003620"}))
        self.assertEqual(c["payload"]["proveedor_id"], 225)

    def test_strong_name_with_other_cuit_warns(self):
        c = self.resolve(_fac(proveedor={"razon_social": "PAN BGD S.R.L.", "cuit": "30-99999999-9"}))
        self.assertEqual(c["payload"]["proveedor_id"], 225)
        self.assertTrue(any("CUIT" in w for w in c["warnings"]))

    def test_salta_like_total_is_importable_without_cat(self):
        """Neto inflado no debe bloquear: payload usa base que cierra con el total."""
        with mock.patch(
            "facturia_matching.miguitas.category_ai.suggest_gasto_clasificacion",
            return_value={"categoria": None, "centro_costo": None},
        ):
            c = self.resolve(
                _fac(
                    proveedor={"razon_social": "PAN BGD S.R.L.", "cuit": "30-71700362-0"},
                    subtotal="294299,87",
                    iva_21="48306,17",
                    percepcion_iibb="14034,61",
                    otros_tributos="15964,36",
                    total="308334,50",
                    items=[{"descripcion": "xyz sin match"}],
                ),
                client=FakeClient(facturas={225: []}, detalles={}),
            )
        self.assertFalse(any("total no coincide" in i for i in c["issues"]), c["issues"])
        self.assertAlmostEqual(c["payload"]["importe_neto"], 230029.36, places=2)
        self.assertTrue(c["importable"], c["issues"])
        self.assertTrue(any("categoría" in w.lower() for w in c["warnings"]))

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

    def test_line_iva_override_builds_alicuotas(self):
        with mock.patch(
            "facturia_matching.miguitas.category_ai.suggest_gasto_clasificacion",
            return_value={"categoria": None, "centro_costo": None},
        ):
            c = self.resolve(
                _fac(items=[{"descripcion": "x"}]),
                client=FakeClient(facturas={225: []}, detalles={}),
                overrides={
                    "items": [
                        {
                            "descripcion": "Linea 21",
                            "cantidad": 1,
                            "precio_unitario": 1000,
                            "subtotal_sin_iva": 1000,
                            "iva_pct": 21,
                        }
                    ],
                    "importe_percepciones": 0,
                    "importe_impuestos_internos": 0,
                },
            )
        self.assertEqual(c["payload"]["alicuota_iva_id"], 1)
        self.assertAlmostEqual(c["payload"]["importe_neto"], 1000.0, places=2)
        self.assertAlmostEqual(c["payload"]["importe_iva"], 210.0, places=2)
        self.assertAlmostEqual(c["payload"]["importe_total"], 1210.0, places=2)

    def test_remove_one_line_via_items_override_rebuilds_taxes(self):
        """Simula Borrar en Acciones: override con items sin una línea → taxes más bajos."""
        with mock.patch(
            "facturia_matching.miguitas.category_ai.suggest_gasto_clasificacion",
            return_value={"categoria": None, "centro_costo": None},
        ):
            c = self.resolve(
                _fac(
                    items=[
                        {
                            "descripcion": "Coca",
                            "cantidad": 1,
                            "precio_unitario": 1000,
                            "subtotal_sin_iva": 1000,
                            "iva_pct": 21,
                        },
                        {
                            "descripcion": "Sprite",
                            "cantidad": 1,
                            "precio_unitario": 500,
                            "subtotal_sin_iva": 500,
                            "iva_pct": 21,
                        },
                    ],
                    subtotal="1500,00",
                    iva="315,00",
                    total="1815,00",
                ),
                client=FakeClient(facturas={225: []}, detalles={}),
                overrides={
                    "items": [
                        {
                            "descripcion": "Coca",
                            "cantidad": 1,
                            "precio_unitario": 1000,
                            "subtotal_sin_iva": 1000,
                            "iva_pct": 21,
                        }
                    ],
                    "importe_percepciones": 0,
                    "importe_impuestos_internos": 0,
                },
            )
        self.assertEqual(len(c["draft"]["items"]), 1)
        self.assertEqual(c["draft"]["items"][0]["descripcion"], "Coca")
        self.assertAlmostEqual(c["payload"]["importe_neto"], 1000.0, places=2)
        self.assertAlmostEqual(c["payload"]["importe_iva"], 210.0, places=2)
        self.assertAlmostEqual(c["payload"]["importe_total"], 1210.0, places=2)

    def test_fuzzy_category_fallback_without_history(self):
        empty = FakeClient()
        c = self.resolve(_fac(items=[{"descripcion": "Panificados"}]), client=empty)
        self.assertEqual(c["categoria_id"], 15)
        self.assertEqual(c["categoria_source"], "fuzzy")
        self.assertTrue(c["importable"])  # sin centro de costo es solo warning

    def test_no_history_when_disabled(self):
        with mock.patch(
            "facturia_matching.miguitas.category_ai.suggest_gasto_clasificacion",
            return_value={"categoria": None, "centro_costo": None},
        ):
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

    def test_preview_duplicate_stays_importable_and_numero_override_clears_it(self):
        client = FakeClient(
            facturas={
                225: [
                    {"id": 9, "estado": "pendiente", "punto_venta": "0005", "numero": "00001234",
                     "tipo_comprobante": "Factura A", "fecha_emision": "2026-10-01"},
                ],
            },
        )
        prev = export.preview_process(_row(_fac()), client=client, catalog=CATALOG)
        c0 = prev["comprobantes"][0]
        self.assertTrue(c0["importable"], c0["issues"])
        self.assertEqual(c0["duplicate"]["id"], 9)
        self.assertTrue(any("Ya está en Miguitas" in w for w in c0["warnings"]))

        prev2 = export.preview_process(
            _row(_fac()),
            overrides={0: {"numero": "9999"}},
            client=client,
            catalog=CATALOG,
        )
        c1 = prev2["comprobantes"][0]
        self.assertEqual(c1["payload"]["numero"], "00009999")
        self.assertIsNone(c1["duplicate"])
        self.assertTrue(c1["importable"], c1["issues"])

    def test_preview_duplicate_without_proveedor_match_still_flags_ya_en_miguitas(self):
        """Reabrir proceso: sin match de proveedor igual debe contar como ya en Miguitas."""
        client = FakeClient(
            facturas={
                999: [  # otro proveedor_id: la factura se importó con override
                    {
                        "id": 1023,
                        "estado": "pendiente",
                        "punto_venta": "0005",
                        "numero": "00001234",
                        "tipo_comprobante": "Factura A",
                        "fecha_emision": "2026-11-12",
                    },
                ],
            },
        )
        fac = _fac(proveedor={"razon_social": "Nadie SA", "cuit": "30-00000000-0"})
        prev = export.preview_process(_row(fac), client=client, catalog=CATALOG)
        c0 = prev["comprobantes"][0]
        self.assertIsNone(c0["payload"].get("proveedor_id"))
        self.assertEqual(c0["duplicate"]["id"], 1023)
        self.assertTrue(any("Ya está en Miguitas" in w for w in c0["warnings"]))
        self.assertFalse(any("proveedor" in str(i).lower() for i in c0["issues"]))
        self.assertFalse(any("sin match" in str(i).lower() for i in c0["issues"]))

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


class EmpresaGuardTests(unittest.TestCase):
    ROW = {"company_id": 7, "json_data": "{}"}

    def test_unset_allows_everything(self):
        from facturia_matching.miguitas import access

        with mock.patch.dict("os.environ", {"MIGUITAS_EMPRESAS": ""}):
            self.assertIsNone(access.allowed_empresas())
            self.assertTrue(access.empresa_allowed(self.ROW))

    def test_allow_list_uses_process_company_not_request_param(self):
        from facturia_matching.miguitas import access

        with mock.patch.dict("os.environ", {"MIGUITAS_EMPRESAS": "7, 12"}):
            self.assertEqual(access.allowed_empresas(), {7, 12})
            self.assertTrue(access.empresa_allowed(self.ROW, empresa="99"))  # manda la del proceso
            self.assertFalse(access.empresa_allowed({"company_id": 3}, empresa="7"))
            self.assertFalse(access.empresa_allowed({}, empresa=None))
            self.assertTrue(access.empresa_allowed({}, empresa="12"))  # respaldo si el proceso no trae

    def test_route_blocks_other_company(self):
        from fastapi import HTTPException

        from facturia_matching.api import route_miguitas as routes

        row = {"company_id": 3, "json_data": "{}"}
        with mock.patch.dict("os.environ", {"MIGUITAS_EMPRESAS": "7"}), mock.patch(
            "facturia_matching.persistence.back_check.get_process", return_value=row
        ):
            with self.assertRaises(HTTPException) as ctx:
                routes.miguitas_proceso(1, empresa="7")
        self.assertEqual(ctx.exception.status_code, 403)

    def test_catalog_requires_allowed_empresa_when_restricted(self):
        from fastapi import HTTPException

        from facturia_matching.api import route_miguitas as routes

        with mock.patch.dict("os.environ", {"MIGUITAS_EMPRESAS": "7"}):
            for empresa in (None, "3"):
                with self.assertRaises(HTTPException) as ctx:
                    routes.miguitas_catalog(force=False, empresa=empresa)
                self.assertEqual(ctx.exception.status_code, 403)


class FacturiaCallbackTests(unittest.TestCase):
    def _body(self, **kw):
        from facturia_matching.api import route_miguitas as routes

        return routes.ImportRequest(process_number=1, confirm=True, **kw)

    def test_no_callback_without_import_id_and_token(self):
        from facturia_matching.api import route_miguitas as routes

        result = {"ok": True, "created": [{"index": 0, "factura_id": 5}], "errors": []}
        with mock.patch("requests.post") as post:
            out = routes._notify_facturia(self._body(), result)
        post.assert_not_called()
        self.assertEqual(out, result)

    def test_callback_completed_with_count(self):
        from facturia_matching.api import route_miguitas as routes

        result = {"ok": True, "created": [{"index": 0, "factura_id": 5}, {"index": 1, "factura_id": 6}], "errors": []}
        resp = mock.Mock(status_code=200, text="{}")
        resp.json.return_value = {"status": True}
        with mock.patch("requests.post", return_value=resp) as post:
            out = routes._notify_facturia(self._body(import_id=12, token="tok"), result)
        sent = post.call_args.kwargs["json"]
        self.assertEqual(sent, {"import_id": 12, "token": "tok", "status": "completed", "comprobantes_importados": 2})
        self.assertTrue(out["facturia_webhook"]["ok"])
        self.assertEqual(out["created"], result["created"])

    def test_callback_failed_when_nothing_created(self):
        from facturia_matching.api import route_miguitas as routes

        result = {"ok": False, "created": [], "errors": [{"index": 0, "error": "x"}]}
        resp = mock.Mock(status_code=200, text="{}")
        resp.json.return_value = {}
        with mock.patch("requests.post", return_value=resp) as post:
            routes._notify_facturia(self._body(import_id=12, token="tok"), result)
        self.assertEqual(post.call_args.kwargs["json"]["status"], "failed")

    def test_webhook_failure_does_not_break_import(self):
        from facturia_matching.api import route_miguitas as routes

        result = {"ok": True, "created": [{"index": 0, "factura_id": 5}], "errors": []}
        with mock.patch("requests.post", side_effect=RuntimeError("down")):
            out = routes._notify_facturia(self._body(import_id=12, token="tok"), result)
        self.assertEqual(out["created"], result["created"])
        self.assertFalse(out["facturia_webhook"]["ok"])


class GastoAiTests(unittest.TestCase):
    def test_ai_fills_categoria_and_centro(self):
        with mock.patch(
            "facturia_matching.miguitas.memory.lookup_gasto_memory",
            return_value={"categoria_id": None, "centro_costo_id": None},
        ):
            with mock.patch(
                "facturia_matching.miguitas.category_ai.suggest_gasto_clasificacion",
                return_value={"categoria": "Panificados", "centro_costo": "Local Italia"},
            ):
                c = export.resolve_comprobante(
                    matching.parse_factura(_fac(items=[{"descripcion": "xyz raro"}])),
                    CATALOG,
                    client=FakeClient(facturas={225: []}, detalles={}),
                    company_id=7,
                    use_history=True,
                )
        self.assertEqual(c["categoria_id"], 15)
        self.assertEqual(c["centro_costo_id"], 2)
        self.assertEqual(c["categoria_source"], "ai")
        self.assertEqual(c["centro_source"], "ai")

    def test_hint_categoria_when_model_empty(self):
        from facturia_matching.miguitas import category_ai

        category_ai.clear_miguitas_category_ai_cache()
        with mock.patch.dict("os.environ", {"DEEPSEEK_API_KEY": "x", "MIGUITAS_CATEGORY_AI_ENABLED": "1"}):
            with mock.patch(
                "facturia_matching.miguitas.category_ai._call_deepseek",
                return_value="",
            ):
                hit = category_ai.suggest_gasto_clasificacion(
                    proveedor="SALTA REFRESCOS S.A.",
                    item_descs=["COCA-COLA 600*12 PET", "SPRITE FX"],
                    categorias=["Almacén", "Bebidas", "Gaseosas", "Carnes"],
                    centros_costo=["Administracion", "Deposito"],
                )
        self.assertEqual(hit["categoria"], "Gaseosas")
        self.assertEqual(hit["centro_costo"], "Administracion")

    def test_parses_json_from_reasoning_content(self):
        from facturia_matching.miguitas import category_ai

        category_ai.clear_miguitas_category_ai_cache()
        with mock.patch.dict("os.environ", {"DEEPSEEK_API_KEY": "x", "MIGUITAS_CATEGORY_AI_ENABLED": "1"}):
            with mock.patch(
                "facturia_matching.miguitas.category_ai._call_deepseek",
                return_value='pensando... {"categoria":"Panificados","centro_costo":"Local Italia"} listo',
            ):
                hit = category_ai.suggest_gasto_clasificacion(
                    proveedor="Pan BGD",
                    item_descs=["Facturas surtidas"],
                    categorias=["Panificados", "Carnes"],
                    centros_costo=["Local Italia", "Deposito"],
                )
        self.assertEqual(hit["categoria"], "Panificados")
        self.assertEqual(hit["centro_costo"], "Local Italia")


class GastoMemoryTests(unittest.TestCase):
    def test_resolve_uses_memory_before_history(self):
        with mock.patch(
            "facturia_matching.miguitas.memory.lookup_gasto_memory",
            return_value={"categoria_id": 15, "centro_costo_id": 2},
        ):
            with mock.patch("facturia_matching.miguitas.matching.suggest_from_history") as hist:
                c = export.resolve_comprobante(
                    matching.parse_factura(_fac()),
                    CATALOG,
                    client=FakeClient(facturas={225: []}, detalles={}),
                    company_id=7,
                )
                hist.assert_not_called()
        self.assertEqual(c["categoria_id"], 15)
        self.assertEqual(c["centro_costo_id"], 2)
        self.assertEqual(c["categoria_source"], "memoria")
        self.assertEqual(c["centro_source"], "memoria")

    def test_import_upserts_memory(self):
        class Cli(FakeClient):
            def create_factura(self, payload):
                return {"id": 99}

        cli = Cli(
            facturas={225: [{"id": 7, "fecha_emision": "2026-10-01", "estado": "pendiente"}]},
            detalles={7: {"categorias": [{"categoria_id": 15}], "centros_costo": [{"centro_costo_id": 2}]}},
        )
        with mock.patch(
            "facturia_matching.miguitas.memory.lookup_gasto_memory",
            return_value={"categoria_id": None, "centro_costo_id": None},
        ):
            with mock.patch("facturia_matching.miguitas.memory.upsert_gasto_memory") as up:
                res = export.import_process(
                    {"company_id": 7, "json_data": _row(_fac())["json_data"]},
                    confirm=True,
                    client=cli,
                    catalog=CATALOG,
                )
        self.assertTrue(res["created"])
        up.assert_called()
        kw = up.call_args.kwargs
        self.assertEqual(kw["company_id"], 7)
        self.assertEqual(kw["categoria_id"], 15)
        self.assertEqual(kw["centro_costo_id"], 2)


if __name__ == "__main__":
    unittest.main()
