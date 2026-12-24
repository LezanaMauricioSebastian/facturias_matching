"""Unit tests: montos IVA y percepciones a nivel comprobante (muestra proceso 216)."""
import unittest

from facturia_matching.domain.amounts import (
    apply_fac_percepciones_to_row,
    fac_iva_monto_str,
    format_amount_for_odoo_csv,
    parse_amount,
    resolve_fac_item_qty_price,
    rows_prepared_for_odoo_csv,
)
from facturia_matching.padron.fiscal.taxes import build_csv_tax_ids_dot_id


FAC_216 = {
    "subtotal": 272644.68,
    "iva_21": 57255.38,
    "percepcion_iibb": 3344.38,
    "total": 333444.44,
}


class TestFacAmounts(unittest.TestCase):
    def test_parse_amount(self):
        self.assertAlmostEqual(parse_amount("3344,38"), 3344.38)
        self.assertAlmostEqual(parse_amount(57255.38), 57255.38)

    def test_parse_amount_loose_hybrid_dot_comma(self):
        from facturia_matching.domain.amounts import parse_amount_loose

        self.assertAlmostEqual(parse_amount_loose("350.0,00"), 350.0)
        self.assertAlmostEqual(parse_amount_loose("350,00"), 350.0)
        self.assertAlmostEqual(parse_amount_loose("350.00"), 350.0)

    def test_parse_amount_loose_us_decimal_vs_thousands(self):
        from facturia_matching.domain.amounts import parse_amount_loose

        # Decimal US con parte entera >3 dígitos (FacturIA): no colapsar como miles.
        self.assertAlmostEqual(parse_amount_loose("1457.256"), 1457.256)
        # Miles es-AR siguen colapsando.
        self.assertAlmostEqual(parse_amount_loose("45.000"), 45000.0)
        self.assertAlmostEqual(parse_amount_loose("1.657.755"), 1657755.0)
        self.assertAlmostEqual(parse_amount_loose("1.234"), 1234.0)
        # Con coma decimal (UI / ingest FacturIA) no hay ambigüedad.
        self.assertAlmostEqual(parse_amount_loose("15,175"), 15.175)
        self.assertAlmostEqual(parse_amount_loose("1457,256"), 1457.256)
        # Miles con espacio (Ajustes → Formato de números).
        self.assertAlmostEqual(parse_amount_loose("1 234 567.89"), 1234567.89)
        self.assertAlmostEqual(parse_amount_loose("$ 126 018.98"), 126018.98)

    def test_format_fac_amount_for_ui_uses_comma_decimal(self):
        from facturia_matching.domain.amounts import format_fac_amount_for_ui

        self.assertEqual(format_fac_amount_for_ui(15.175), "15,175")
        self.assertEqual(format_fac_amount_for_ui(1457.256), "1457,256")
        self.assertEqual(format_fac_amount_for_ui(-0.19), "-0,19")
        self.assertEqual(format_fac_amount_for_ui("15,175"), "15,175")

    def test_format_fac_amount_collapses_es_ar_thousands(self):
        """CT 121: conversión guardó ``1.550``; no debe reparsearse como 1,55."""
        from facturia_matching.domain.amounts import (
            canonicalize_row_amounts,
            format_fac_amount_for_ui,
            parse_amount_loose,
        )

        self.assertEqual(format_fac_amount_for_ui("1.550"), "1550")
        self.assertEqual(format_fac_amount_for_ui("12.257,92"), "12257,92")
        self.assertAlmostEqual(parse_amount_loose(format_fac_amount_for_ui("1.550")), 1550.0)
        rows = [
            {
                "invoice_line_ids/quantity": "5,095",
                "invoice_line_ids/price_unit": "1.550",
            }
        ]
        self.assertGreaterEqual(canonicalize_row_amounts(rows), 1)
        self.assertEqual(rows[0]["invoice_line_ids/price_unit"], "1550")

    def test_resolve_fac_item_formats_for_ui(self):
        qty, price = resolve_fac_item_qty_price(
            {"cantidad": 15.175, "precio_unitario": 1457.256, "subtotal_sin_iva": 22113.86}
        )
        self.assertEqual(qty, "15,175")
        self.assertEqual(price, "1457,256")
        self.assertAlmostEqual(parse_amount(price.replace(",", ".")), 1457.256)

    def test_resolve_fac_item_fixes_qty_one_vs_line_net(self):
        """CT 121 PICADA: OCR cantidad=1 con subtotal ≫ precio unitario."""
        qty, price = resolve_fac_item_qty_price(
            {
                "cantidad": 1,
                "precio_unitario": 12257.92,
                "subtotal_sin_iva": 161559.37,
            }
        )
        self.assertEqual(price, "12257,92")
        from facturia_matching.domain.amounts import parse_amount_loose

        q = parse_amount_loose(qty)
        self.assertIsNotNone(q)
        self.assertAlmostEqual(q, 161559.37 / 12257.92, places=2)
        self.assertGreater(q, 1.5)

    def test_fac_iva_monto_str_sums_rates(self):
        self.assertEqual(fac_iva_monto_str(FAC_216), "57255.38")

    def test_apply_fac_percepciones_monto_only(self):
        row: dict = {"otros_impuestos": "", "otros_impuestos_monto": ""}
        apply_fac_percepciones_to_row(FAC_216, row)
        self.assertEqual(row["otros_impuestos_monto"], "3344.38")
        self.assertEqual(row["otros_impuestos"], "")
        self.assertEqual(len(row["__fac_percepciones"]), 1)

    def test_amount_key_for_odoo_label(self):
        from facturia_matching.domain.amounts import amount_key_for_odoo_label

        self.assertEqual(
            amount_key_for_odoo_label("Percepción IIBB Chaco Sufrida"), "percepcion_iibb"
        )
        self.assertEqual(amount_key_for_odoo_label("Percepción IVA Sufrida"), "percepcion_iva")
        self.assertEqual(amount_key_for_odoo_label("Perc IVA"), "percepcion_iva")
        self.assertEqual(amount_key_for_odoo_label("Impuesto Interno"), "otros_tributos")
        self.assertIsNone(amount_key_for_odoo_label(""))

    def test_build_csv_tax_ids_iva_only(self):
        row = {"iva_pct": "21"}
        self.assertEqual(build_csv_tax_ids_dot_id(row), "63")

    def test_format_amount_for_odoo_csv_es_ar(self):
        self.assertEqual(format_amount_for_odoo_csv("1.000,50", money=True), "1000.50")
        self.assertEqual(format_amount_for_odoo_csv("1.657.755"), "1657755")
        self.assertEqual(format_amount_for_odoo_csv("45.000"), "45000")
        self.assertEqual(format_amount_for_odoo_csv("82.000,52", money=True), "82000.52")

    def test_resolve_fac_item_from_subtotal_sin_iva(self):
        item = {
            "cantidad": 2,
            "precio_unitario": None,
            "subtotal_sin_iva": 20660.31,
        }
        qty, price = resolve_fac_item_qty_price(item)
        self.assertEqual(qty, "2")
        self.assertAlmostEqual(parse_amount(price), 10330.16, places=2)

    def test_resolve_fac_item_when_qty_missing(self):
        item = {"cantidad": None, "precio_unitario": None, "subtotal_sin_iva": 81630.95}
        qty, price = resolve_fac_item_qty_price(item)
        self.assertEqual(qty, "1")
        self.assertAlmostEqual(parse_amount(price), 81630.95)

    def test_rows_prepared_propagate_partner(self):
        rows = [
            {"__comprobante_idx": 1, "partner_id": "99", "l10n_latam_document_number": "00001-1"},
            {"__comprobante_idx": 1, "partner_id": "", "l10n_latam_document_number": ""},
        ]
        out = rows_prepared_for_odoo_csv(rows)
        self.assertEqual(out[1]["partner_id"], "99")

    def test_rows_prepared_propagate_account(self):
        rows = [
            {
                "__comprobante_idx": 0,
                "l10n_latam_document_number": "00011-00036204",
                "invoice_line_ids/account_id": "147",
            },
            {
                "__comprobante_idx": 0,
                "l10n_latam_document_number": "",
                "invoice_line_ids/account_id": "",
            },
            {
                "__comprobante_idx": 0,
                "l10n_latam_document_number": "",
                "invoice_line_ids/account_id": "",
            },
        ]
        out = rows_prepared_for_odoo_csv(rows)
        self.assertEqual(out[1]["invoice_line_ids/account_id"], "147")
        self.assertEqual(out[2]["invoice_line_ids/account_id"], "147")

    def test_build_csv_tax_ids_iva_and_percepcion(self):
        row = {
            "iva_pct": "21",
            "otros_impuestos": "Percepción IIBB CABA Sufrida",
        }
        cell = build_csv_tax_ids_dot_id(row)
        self.assertIn("63", cell.split(","))
        if cell.count(",") >= 1:
            parts = cell.split(",")
            self.assertTrue(any(p == "1" for p in parts), cell)


if __name__ == "__main__":
    unittest.main()
