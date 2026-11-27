import assert from "node:assert/strict";
import { test } from "node:test";

import { missingFacOtrosAssignments } from "../../src/facturia_matching/static/js/comprobanteTax/otrosBreakdown.js";
import { computeRowTotal } from "../../src/facturia_matching/static/js/rows/totals.js";
import { toNumberLoose } from "../../src/facturia_matching/static/js/utils/numbers.js";

/** Casos en los que toNumberLoose y parse_amount_loose coinciden. Vacío no entra: JS devuelve 0 y Python None. */
const PARSE_CASES = [
  ["350.0,00", 350],
  ["15.175", 15175],
  ["1.234,56", 1234.56],
  ["10.5", 10.5],
];

for (const [raw, expected] of PARSE_CASES) {
  test(`toNumberLoose ${raw}`, () => {
    assert.equal(toNumberLoose(raw), expected);
  });
}

test("missingFacOtrosAssignments vacío cuando el slot IIBB ya tiene label", () => {
  const rows = [
    {
      __fac_percepciones: [
        {
          amount_key: "percepcion_iibb",
          monto: "10.00",
          ui_monto_key: "otros_impuestos_monto",
        },
      ],
      otros_impuestos: "Percepción IIBB CABA Sufrida",
      otros_impuestos_monto: "10.00",
    },
  ];
  assert.deepEqual(missingFacOtrosAssignments(rows), []);
});

test("computeRowTotal en header es la base de la línea", () => {
  const row = {
    "invoice_line_ids/quantity": "2",
    "invoice_line_ids/price_unit": "10.5",
  };
  assert.equal(computeRowTotal(row, "header"), 21);
});

test("computeRowTotal en line suma el IVA sugerido", () => {
  const row = {
    "invoice_line_ids/quantity": "2",
    "invoice_line_ids/price_unit": "100",
    iva_pct: "21",
  };
  assert.equal(computeRowTotal(row, "line"), 242);
});
