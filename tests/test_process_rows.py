"""core/process_rows.py: armado de filas con fakes simples, sin patch ni I/O."""

import unittest

from facturia_matching.core.process_rows import ExcelSources, ProcessSources, build_process_rows


def _factura(*items, **extra):
    return {
        "json": {
            "factura": {
                "numero_factura": "0001-00000042",
                "fecha": "2026-12-01",
                "tipo_comprobante": "FACTURA A",
                "proveedor": {"razon_social": "ACME SA", "cuit": "30111111118"},
                "items": list(items),
                **extra,
            }
        }
    }


ITEM = {"descripcion": "Harina", "cantidad": 2, "precio_unitario": 50, "alicuota_iva": 21}


class BuildProcessRowsTests(unittest.TestCase):
    def test_without_sources(self):
        rows, labels = build_process_rows([_factura(ITEM)], ProcessSources(), process_number="1")
        self.assertEqual(labels, ["Harina"])
        self.assertEqual(rows[0]["Nombre de Proveedor"], "ACME SA")
        self.assertEqual(rows[0]["partner_id"], "")

    def test_odoo_ids_only_on_first_line_except_journal(self):
        sources = ProcessSources(
            odoo_ok=True,
            catalog={
                "proveedores": [{"id": 10, "name": "ACME SA", "vat": "30111111118"}],
                "journals": [{"id": 5, "name": "Compras"}],
                "partner_cuit_to_id": {"30111111118": "10"},
            },
            match_proveedor=lambda nombre, cuit: ("ACME SA", "", "Compras", "", 100.0),
        )
        rows, _ = build_process_rows([_factura(ITEM, ITEM)], sources, process_number="1")
        self.assertEqual([r["partner_id"] for r in rows], ["10", ""])
        self.assertEqual([r["journal_id"] for r in rows], ["5", "5"])

    def test_skips_wraps_without_json_and_numbers_the_rest(self):
        rows, _ = build_process_rows(
            [{}, _factura(ITEM), "x", _factura(ITEM)], ProcessSources(), process_number="1"
        )
        self.assertEqual([r["__comprobante_idx"] for r in rows], [0, 1])

    def test_excel_uses_the_sheet_and_not_odoo_taxes(self):
        def no_taxes(*args, **kwargs):
            raise AssertionError("Excel no aplica impuestos del padrón")

        excel = ExcelSources(
            company_id=7,
            padron={"proveedores": [{"nombre": "ACME SA", "cuit": "30111111118"}]},
            resolve_concepts=lambda items, **kw: [{"concepto": "Insumos", "score": 90} for _ in items],
        )
        rows, _ = build_process_rows(
            [_factura(ITEM)],
            ProcessSources(excel=excel, apply_taxes=no_taxes),
            process_number="1",
        )
        self.assertEqual(rows[0]["__excel_concepto"], "Insumos")


if __name__ == "__main__":
    unittest.main()
