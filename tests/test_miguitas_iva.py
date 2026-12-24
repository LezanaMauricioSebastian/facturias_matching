"""Miguitas: desglose de IVA editado en el pie (alícuota + neto; el IVA se calcula)."""

from __future__ import annotations

import unittest

from facturia_matching.miguitas import export
from test_miguitas import CATALOG, HISTORY, FakeClient, _fac, _row


def _resolve(ov, **fac):
    draft = export.drafts_from_process_row(_row(_fac(**fac)))[0]
    return export.resolve_comprobante(draft, CATALOG, client=HISTORY, overrides=ov)


def _iva(*rows):
    return {"alicuotas_iva": [{"alicuota_iva_id": i, "importe_neto": n} for i, n in rows]}


class IvaOverrideTests(unittest.TestCase):
    def test_changing_rate_recalculates_everything(self):
        out = _resolve(_iva((2, 100000)))
        p = out["payload"]
        self.assertEqual((p["importe_neto"], p["importe_iva"], p["importe_total"]), (100000, 10500, 110500))
        self.assertEqual((p["alicuota_iva_id"], p["categorias"][0]["importe"], p["centros_costo"][0]["importe"]), (2, 110500, 110500))
        self.assertEqual(out["importe_total_factura"], 121000)
        self.assertTrue(out["importable"], out["issues"])

    def test_several_rates_keep_percepciones(self):
        out = _resolve(_iva((1, 60000), (2, 30000), (4, 10000)), percepcion_iibb="500,00", total="121500,00")
        p = out["payload"]
        self.assertEqual((p["importe_iva"], p["importe_total"], p["alicuota_iva_id"]), (15750, 116250, None))
        self.assertEqual(len(p["alicuotas_iva"]), 3)
        self.assertTrue(out["importable"], out["issues"])

    def test_footer_wins_over_edited_lines(self):
        items = [{"descripcion": "Pan", "subtotal_sin_iva": 7, "iva_pct": 21}]
        self.assertEqual(_resolve({**_iva((3, 200)), "items": items})["payload"]["importe_total"], 254)

    def test_half_cent_rounds_up_like_the_screen(self):
        self.assertEqual(_resolve(_iva((2, 1)))["payload"]["importe_iva"], 0.11)

    def test_invalid_rows_block_import(self):
        for rows, text in (
            (((None, 10),), "Elegí la alícuota"),
            (((99, 10),), "Elegí la alícuota"),
            (((1, None), (2, 100)), "neto mayor que cero"),
            (((1, "abc"), (2, 100)), "neto mayor que cero"),
            (((1, float("nan")), (2, 100)), "neto mayor que cero"),
            (((1, -5), (2, 100)), "neto mayor que cero"),
            (((1, 10), (1, 20)), "repetida"),
        ):
            with self.subTest(rows=rows):
                out = _resolve(_iva(*rows))
                self.assertFalse(out["importable"])
                self.assertIn(text, " ".join(out["issues"]))

    def test_without_override_nothing_changes(self):
        base = _resolve({})
        for ov in ({"alicuotas_iva": None}, {"alicuotas_iva": []}):
            self.assertEqual(_resolve(ov), base)
        self.assertEqual(base["payload"]["alicuota_iva_id"], 1)

    def test_import_sends_the_edited_breakdown(self):
        client = FakeClient(facturas={225: []})
        res = export.import_process(_row(_fac()), confirm=True, client=client, catalog=CATALOG,
                                    overrides={0: _iva((3, 100000))})
        self.assertTrue(res["ok"], res)
        self.assertEqual(client.created[0]["alicuotas_iva"], [{"alicuota_iva_id": 3, "importe_neto": 100000.0}])
        self.assertEqual(client.created[0]["importe_total"], 127000)


if __name__ == "__main__":
    unittest.main()
