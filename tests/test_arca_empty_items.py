"""ARCA / FacturIA sin ítems: una línea con monto de encabezado."""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from facturia_matching.domain.amounts import (
    fac_empty_items_qty_price,
    fac_items_need_header_amount_fallback,
    parse_amount_loose,
)
from facturia_matching.domain.comprobante_tax import line_base
from facturia_matching.core.process import (
    backfill_empty_header_line_amounts_from_process,
    parse_process_json,
)


def _factura_wrap(fac: dict) -> dict:
    return {"json": {"factura": fac}}


def _process_row(*facturas: dict) -> dict:
    return {
        "id": 716,
        "company_id": 37,
        "json_data": json.dumps({"facturas": [_factura_wrap(f) for f in facturas]}),
    }


FACTURA_A = {
    "tipo_comprobante": "A",
    "numero_factura": "0078-00519186",
    "fecha": "06/01/2026",
    "subtotal": 126018.98,
    "iva_total": 26463.98,
    "iva_21": 26463.98,
    "total": 152482.96,
    "items": [],
    "proveedor": {"razon_social": "MERCADOLIBRE S.R.L.", "cuit": "30703088534"},
}

FACTURA_B = {
    "tipo_comprobante": "B",
    "numero_factura": "0003-00018945",
    "fecha": "12/01/2026",
    "subtotal": 0.0,
    "iva_total": 0.0,
    "iva_21": 0.0,
    "total": 132015.59,
    "items": [],
    "proveedor": {"razon_social": "CHJ SA", "cuit": "30717025055"},
}

TIQUE_109 = {
    "tipo_comprobante": "109",
    "numero_factura": "0002-00000198",
    "fecha": "24/03/2026",
    "subtotal": 0.0,
    "iva_total": 0.0,
    "iva_21": 0.0,
    "total": 150000.0,
    "items": [],
    "proveedor": {"razon_social": "MEDINA ABEL ANTONIO", "cuit": "20111111112"},
}

FACTURA_C = {
    "tipo_comprobante": "C",
    "numero_factura": "0001-00000011",
    "fecha": "01/02/2026",
    "subtotal": 58612.5,
    "iva_total": None,
    "total": 58612.5,
    "items": [],
    "proveedor": {"razon_social": "MONOTRIBUTO SA", "cuit": "20123456789"},
}

FACTURA_CON_ITEMS = {
    "tipo_comprobante": "A",
    "numero_factura": "0001-00000001",
    "fecha": "01/01/2026",
    "subtotal": 1000.0,
    "iva_total": 210.0,
    "iva_21": 210.0,
    "total": 1210.0,
    "items": [
        {
            "descripcion": "Servicio",
            "cantidad": 2,
            "precio_unitario": 500.0,
            "subtotal_sin_iva": 1000.0,
        }
    ],
    "proveedor": {"razon_social": "ACME", "cuit": "30111111111"},
}


class TestArcaEmptyItemHelpers(unittest.TestCase):
    def test_empty_list_and_placeholder_need_fallback(self):
        self.assertTrue(fac_items_need_header_amount_fallback([]))
        self.assertTrue(fac_items_need_header_amount_fallback(None))
        self.assertTrue(
            fac_items_need_header_amount_fallback(
                [{"descripcion": "", "cantidad": "", "precio_unitario": ""}]
            )
        )
        self.assertTrue(fac_items_need_header_amount_fallback([{}]))

    def test_usable_or_multi_empty_items_skip_fallback(self):
        self.assertFalse(
            fac_items_need_header_amount_fallback(FACTURA_CON_ITEMS["items"])
        )
        self.assertFalse(fac_items_need_header_amount_fallback([{}, {}]))
        self.assertFalse(
            fac_items_need_header_amount_fallback(
                [{"descripcion": "Sin precio", "cantidad": "", "precio_unitario": ""}]
            )
        )

    def test_factura_a_price_is_subtotal_not_total(self):
        qty, price = fac_empty_items_qty_price(FACTURA_A)
        self.assertEqual(qty, "1")
        self.assertAlmostEqual(parse_amount_loose(price), 126018.98, places=2)
        self.assertNotAlmostEqual(parse_amount_loose(price), 152482.96, places=2)

    def test_factura_b_and_tique_price_is_total(self):
        qty_b, price_b = fac_empty_items_qty_price(FACTURA_B)
        self.assertEqual(qty_b, "1")
        self.assertAlmostEqual(parse_amount_loose(price_b), 132015.59, places=2)
        qty_t, price_t = fac_empty_items_qty_price(TIQUE_109)
        self.assertEqual(qty_t, "1")
        self.assertAlmostEqual(parse_amount_loose(price_t), 150000.0, places=2)

    def test_factura_c_uses_subtotal_equal_to_total(self):
        qty, price = fac_empty_items_qty_price(FACTURA_C)
        self.assertEqual(qty, "1")
        self.assertAlmostEqual(parse_amount_loose(price), 58612.5, places=2)


class TestParseProcessJsonArcaEmptyItems(unittest.TestCase):
    def _parse(self, *facturas: dict):
        with patch(
            "facturia_matching.core.process.get_catalog", return_value=({}, False)
        ), patch(
            "facturia_matching.core.process.get_process",
            return_value=_process_row(*facturas),
        ), patch(
            "facturia_matching.core.process.match_proveedor",
            return_value=("", "", "", "", 0.0),
        ), patch(
            "facturia_matching.padron.fiscal.taxes.match_padron_taxes",
            return_value=([], 0.0),
        ):
            rows, _, _ = parse_process_json("23", empresa="37", apply_purchase=False)
        return rows

    def test_parse_factura_a_empty_items_uses_subtotal_keeps_iva(self):
        rows = self._parse(FACTURA_A)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["invoice_line_ids/quantity"], "1")
        self.assertAlmostEqual(
            parse_amount_loose(row["invoice_line_ids/price_unit"]), 126018.98, places=2
        )
        self.assertAlmostEqual(parse_amount_loose(row["__fac_subtotal"]), 126018.98, places=2)
        self.assertAlmostEqual(parse_amount_loose(row["__fac_iva_monto"]), 26463.98, places=2)
        self.assertAlmostEqual(parse_amount_loose(row["__fac_total"]), 152482.96, places=2)
        ui_total = line_base(row) + (parse_amount_loose(row["__fac_iva_monto"]) or 0.0)
        self.assertAlmostEqual(ui_total, 152482.96, places=2)

    def test_parse_factura_b_empty_items_uses_total_iva_zero(self):
        rows = self._parse(FACTURA_B)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["invoice_line_ids/quantity"], "1")
        self.assertAlmostEqual(
            parse_amount_loose(row["invoice_line_ids/price_unit"]), 132015.59, places=2
        )
        iva = parse_amount_loose(row["__fac_iva_monto"]) or 0.0
        self.assertAlmostEqual(iva, 0.0, places=2)
        self.assertAlmostEqual(line_base(row), 132015.59, places=2)

    def test_parse_tique_109_like_factura_b(self):
        rows = self._parse(TIQUE_109)
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(
            parse_amount_loose(rows[0]["invoice_line_ids/price_unit"]), 150000.0, places=2
        )
        self.assertAlmostEqual(
            parse_amount_loose(rows[0]["__fac_iva_monto"]) or 0.0, 0.0, places=2
        )

    def test_parse_factura_c_empty_items_iva_no_corresponde(self):
        rows = self._parse(FACTURA_C)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertAlmostEqual(
            parse_amount_loose(row["invoice_line_ids/price_unit"]), 58612.5, places=2
        )
        self.assertEqual(row["iva_pct"], "IVA No Corresponde")
        self.assertAlmostEqual(line_base(row), 58612.5, places=2)

    def test_parse_invoice_with_items_keeps_item_prices(self):
        rows = self._parse(FACTURA_CON_ITEMS)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertAlmostEqual(
            parse_amount_loose(row["invoice_line_ids/quantity"]), 2.0, places=2
        )
        self.assertAlmostEqual(
            parse_amount_loose(row["invoice_line_ids/price_unit"]), 500.0, places=2
        )
        self.assertEqual(row["invoice_line_ids/name"], "Servicio")

    def test_parse_item_without_price_does_not_copy_header_onto_line(self):
        fac = dict(FACTURA_CON_ITEMS)
        fac["items"] = [
            {"descripcion": "Linea sin precio", "cantidad": 1, "precio_unitario": ""},
            {
                "descripcion": "Otra",
                "cantidad": 1,
                "precio_unitario": 100.0,
            },
        ]
        rows = self._parse(fac)
        self.assertEqual(len(rows), 2)
        self.assertEqual(str(rows[0]["invoice_line_ids/price_unit"] or "").strip(), "")
        self.assertAlmostEqual(
            parse_amount_loose(rows[1]["invoice_line_ids/price_unit"]), 100.0, places=2
        )

    def test_placeholder_single_empty_item_gets_header_amount(self):
        fac = dict(FACTURA_A)
        fac["items"] = [{"descripcion": "", "cantidad": "", "precio_unitario": ""}]
        rows = self._parse(fac)
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(
            parse_amount_loose(rows[0]["invoice_line_ids/price_unit"]), 126018.98, places=2
        )


class TestSavedConversionEmptyArcaBackfill(unittest.TestCase):
    @patch("facturia_matching.core.process.get_process")
    def test_backfill_fills_empty_saved_arca_line(self, mock_get):
        mock_get.return_value = _process_row(FACTURA_A, FACTURA_B)
        rows = [
            {
                "__comprobante_idx": 0,
                "invoice_line_ids/quantity": "",
                "invoice_line_ids/price_unit": "",
                "__fac_subtotal": "126018.98",
                "__fac_iva_monto": "26463.98",
            },
            {
                "__comprobante_idx": 1,
                "invoice_line_ids/quantity": "",
                "invoice_line_ids/price_unit": "",
                "__fac_subtotal": "0.0",
                "__fac_iva_monto": "0.0",
            },
        ]
        out = backfill_empty_header_line_amounts_from_process(rows, "23", empresa="37")
        self.assertEqual(out[0]["invoice_line_ids/quantity"], "1")
        self.assertAlmostEqual(
            parse_amount_loose(out[0]["invoice_line_ids/price_unit"]), 126018.98, places=2
        )
        self.assertAlmostEqual(
            parse_amount_loose(out[1]["invoice_line_ids/price_unit"]), 132015.59, places=2
        )

    @patch("facturia_matching.core.process.get_process")
    def test_backfill_does_not_overwrite_user_price(self, mock_get):
        mock_get.return_value = _process_row(FACTURA_A)
        rows = [
            {
                "__comprobante_idx": 0,
                "invoice_line_ids/quantity": "1",
                "invoice_line_ids/price_unit": "999,00",
            }
        ]
        out = backfill_empty_header_line_amounts_from_process(rows, "23", empresa="37")
        self.assertEqual(out[0]["invoice_line_ids/price_unit"], "999,00")

    @patch("facturia_matching.core.process.get_process")
    def test_backfill_skips_when_json_has_usable_items(self, mock_get):
        mock_get.return_value = _process_row(FACTURA_CON_ITEMS)
        rows = [
            {
                "__comprobante_idx": 0,
                "invoice_line_ids/quantity": "",
                "invoice_line_ids/price_unit": "",
            }
        ]
        out = backfill_empty_header_line_amounts_from_process(rows, "23", empresa="37")
        self.assertEqual(out[0]["invoice_line_ids/price_unit"], "")


if __name__ == "__main__":
    unittest.main()
