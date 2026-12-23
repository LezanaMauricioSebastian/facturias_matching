"""Aprendizaje forma de pago por producto desde process_conversions (plantilla Excel)."""

from __future__ import annotations

import unittest

from facturia_matching.padron.excel.column_suggest import build_lookup_decisions
from facturia_matching.padron.excel.template_entrega import project_template
from facturia_matching.persistence.template_sheet_memory import (
    build_sheet_memory_index,
    lookup_sheet_memory,
    parse_sheet_converted_data,
)


_PROCESS_130_PAYLOAD = [
    {
        "name": "hoja1",
        "columns": [
            "Razon social",
            "Descripcion linea 1",
            "Forma de pago",
            "categoria_gastos",
        ],
        "rows": [
            ["Gran crianza s.a", "Carne picada", "Cuenta Corriente", "CMV"],
            ["La Alemana", "Panificados", "Mercado Pago", "CMV"],
            ["La Alemana", "Panificados", "Efectivo", "CMV"],
        ],
    }
]


class TestTemplateSheetMemory(unittest.TestCase):
    def test_parse_process_130_payload(self):
        rows = parse_sheet_converted_data(_PROCESS_130_PAYLOAD)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1]["concepto"], "Panificados")
        self.assertEqual(rows[1]["forma_pago"], "Mercado Pago")

    def test_first_panificados_wins_mercado_pago(self):
        rows = parse_sheet_converted_data(_PROCESS_130_PAYLOAD)
        index = build_sheet_memory_index(rows)
        hit = lookup_sheet_memory(
            index,
            field="forma_pago",
            concepto="Panificados",
            proveedor="La Alemana",
            allowed=["Efectivo", "Mercado Pago", "Cuenta Corriente"],
        )
        self.assertEqual(hit, "Mercado Pago")

    def test_entrega_reuses_forma_pago_for_panificados(self):
        template = {
            "id": 122,
            "sheets": [
                {
                    "name": "hoja1",
                    "columns": [
                        {
                            "header_label": "Descripcion linea 1",
                            "source_type": "canonical",
                            "source_value": "items[].descripcion",
                            "lookup_suggest": 0,
                            "lookup_integration_id": 8,
                            "lookup_sheet_title": "Config",
                            "lookup_match_column": "Conceptos",
                            "lookup_return_column": "",
                        },
                        {
                            "header_label": "Forma de pago",
                            "source_type": "canonical",
                            "source_value": "cabecera.forma_de_pago",
                            "lookup_suggest": 1,
                            "lookup_integration_id": 8,
                            "lookup_sheet_title": "Config",
                            "lookup_match_column": "Forma de Pago",
                            "lookup_return_column": "",
                        },
                    ],
                }
            ],
        }
        lookups = {
            (8, "config", "conceptos", "conceptos"): {
                "by_key": {"panificados": "Panificados"},
                "options": ["Panificados", "Insumos", "Otros"],
            },
            (8, "config", "forma de pago", "forma de pago"): {
                "by_key": {
                    "efectivo": "Efectivo",
                    "mercado pago": "Mercado Pago",
                },
                "options": ["Efectivo", "Mercado Pago", "Cuenta Corriente"],
            },
        }
        facturas = [
            {
                "proveedor": {"razon_social": "LA ALEMANA S.R.L."},
                "items": [{"descripcion": "Panificados"}],
            }
        ]
        memory = build_sheet_memory_index(parse_sheet_converted_data(_PROCESS_130_PAYLOAD))
        decisions = build_lookup_decisions(
            template["sheets"][0]["columns"],
            facturas,
            {0: [{"__comprobante_idx": 0, "__excel_proveedor": "La Alemana"}]},
            lookups,
            gastos_records=[],
            company_id=5,
            template_id=122,
            sheet_memory=memory,
        )
        self.assertEqual(decisions[(0, "Descripcion linea 1")], "Panificados")
        self.assertEqual(decisions[(0, "Forma de pago")], "Mercado Pago")

        rows = project_template(
            template,
            facturas,
            [{"__comprobante_idx": 0, "__excel_proveedor": "La Alemana"}],
            {},
            lookups,
            gastos_records=[],
            company_id=5,
            sheet_memory=memory,
        )[0]["rows"]
        self.assertEqual(rows[0]["Descripcion linea 1"], "Panificados")
        self.assertEqual(rows[0]["Forma de pago"], "Mercado Pago")

    def test_forma_pago_uses_unique_concept_for_proveedor(self):
        """OCR «Pan Frances» + La Alemana con un solo concepto aprendido → Mercado Pago."""
        memory = build_sheet_memory_index(parse_sheet_converted_data(_PROCESS_130_PAYLOAD))
        hit = lookup_sheet_memory(
            memory,
            field="forma_pago",
            concepto="Pan Frances por mayor",
            proveedor="La Alemana",
            descripciones=["Pan Frances por mayor"],
            allowed=["Efectivo", "Mercado Pago", "Cuenta Corriente"],
        )
        self.assertEqual(hit, "Mercado Pago")

    def test_cabecera_descripcion_linea_falls_back_to_item(self):
        """test_plantilla1: source cabecera.descripcion_linea_1 vacío → ítem OCR."""
        columns = [
            {
                "header_label": "Descripcion linea 1",
                "source_type": "canonical",
                "source_value": "cabecera.descripcion_linea_1",
                "lookup_suggest": 0,
                "lookup_integration_id": 8,
                "lookup_sheet_title": "Config",
                "lookup_match_column": "Conceptos",
                "lookup_return_column": "",
            },
            {
                "header_label": "Forma de pago",
                "source_type": "canonical",
                "source_value": "cabecera.forma_de_pago",
                "lookup_suggest": 0,
                "lookup_integration_id": 8,
                "lookup_sheet_title": "Config",
                "lookup_match_column": "Forma de Pago",
                "lookup_return_column": "",
            },
        ]
        lookups = {
            (8, "config", "conceptos", "conceptos"): {
                "by_key": {"panificados": "Panificados"},
                "options": ["Panificados", "Insumos", "Otros"],
            },
            (8, "config", "forma de pago", "forma de pago"): {
                "by_key": {
                    "efectivo": "Efectivo",
                    "mercado pago": "Mercado Pago",
                },
                "options": ["Efectivo", "Mercado Pago", "Cuenta Corriente"],
            },
        }
        facturas = [
            {
                "proveedor": {"razon_social": "LA ALEMANA S.R.L."},
                "items": [{"descripcion": "Panificados"}],
            }
        ]
        memory = build_sheet_memory_index(parse_sheet_converted_data(_PROCESS_130_PAYLOAD))
        decisions = build_lookup_decisions(
            columns,
            facturas,
            {0: [{"__comprobante_idx": 0, "__excel_proveedor": "La Alemana"}]},
            lookups,
            gastos_records=[],
            company_id=5,
            template_id=122,
            sheet_memory=memory,
        )
        self.assertEqual(decisions[(0, "Descripcion linea 1")], "Panificados")
        # Sin tilde Sugerir: Forma de pago no reusa memoria ni fuzzy.
        self.assertEqual(decisions[(0, "Forma de pago")], "")


if __name__ == "__main__":
    unittest.main()
