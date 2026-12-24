"""Paridad de montos, otros impuestos y total de fila entre Python y JS.

Solo casos en los que las dos implementaciones ya coinciden. El string vacío
no se compara: ``parse_amount_loose`` devuelve None y ``toNumberLoose`` devuelve 0.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path

from facturia_matching.domain.amounts import (
    missing_fac_otros_assignments,
    parse_amount_loose,
)
from facturia_matching.domain.comprobante_tax import line_base, line_iva_suggested

ROOT = Path(__file__).resolve().parent.parent

PARSE_CASES = ("350.0,00", "15.175", "1.234,56", "10.5")

OTROS_ROWS = [
    {
        "__fac_percepciones": [
            {
                "amount_key": "percepcion_iibb",
                "monto": "10.00",
                "ui_monto_key": "otros_impuestos_monto",
            }
        ],
        "otros_impuestos": "Percepción IIBB CABA Sufrida",
        "otros_impuestos_monto": "10.00",
    }
]

HEADER_ROW = {
    "invoice_line_ids/quantity": "2",
    "invoice_line_ids/price_unit": "10.5",
}

JS = r"""
import { missingFacOtrosAssignments } from "./src/facturia_matching/static/js/comprobanteTax/otrosBreakdown.js";
import { computeRowTotal } from "./src/facturia_matching/static/js/rows/totals.js";
import { toNumberLoose } from "./src/facturia_matching/static/js/utils/numbers.js";

const parseCases = %s;
const otrosRows = %s;
const headerRow = %s;
const lineRow = {
  "invoice_line_ids/quantity": "2",
  "invoice_line_ids/price_unit": "100",
  iva_pct: "21",
};
console.log(JSON.stringify({
  parse: parseCases.map((raw) => toNumberLoose(raw)),
  otros: missingFacOtrosAssignments(otrosRows),
  headerTotal: computeRowTotal(headerRow, "header"),
  lineTotal: computeRowTotal(lineRow, "line"),
}));
"""


class TestAmountsJsParity(unittest.TestCase):
    def test_parse_otros_and_row_total_match(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node no está en PATH")
        script = JS % (
            json.dumps(list(PARSE_CASES)),
            json.dumps(OTROS_ROWS),
            json.dumps(HEADER_ROW),
        )
        proc = subprocess.run(
            [node, "--input-type=module", "-e", script],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        js = json.loads(proc.stdout)

        py_parse = [parse_amount_loose(raw) for raw in PARSE_CASES]
        self.assertEqual(js["parse"], py_parse)
        self.assertEqual(py_parse, [350.0, 15175.0, 1234.56, 10.5])

        self.assertEqual(missing_fac_otros_assignments(OTROS_ROWS), [])
        self.assertEqual(js["otros"], [])

        self.assertEqual(line_base(HEADER_ROW), 21.0)
        self.assertEqual(js["headerTotal"], 21)

        line_row = {
            "invoice_line_ids/quantity": "2",
            "invoice_line_ids/price_unit": "100",
            "iva_pct": "21",
        }
        self.assertEqual(line_base(line_row) + line_iva_suggested(line_row), 242.0)
        self.assertEqual(js["lineTotal"], 242)


if __name__ == "__main__":
    unittest.main()
