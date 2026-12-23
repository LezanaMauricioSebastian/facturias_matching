import assert from "node:assert/strict";
import { test } from "node:test";

import {
  formatMoney,
  formatNumberEsAR,
  formatNumericForDisplay,
  setNumberFormat,
  toNumberLoose,
} from "../../src/facturia_matching/static/js/utils/numbers.js";

test("sin bootstrap sigue el formato es-AR", () => {
  setNumberFormat(null);
  assert.equal(toNumberLoose("15.175"), 15175);
  assert.equal(formatNumberEsAR(26463.98, 2, 2), "26.463,98");
  assert.equal(formatMoney(126018.98), "$ 126.018,98");
});

test("punto decimal y miles con espacio", () => {
  setNumberFormat({ decimal: ".", thousands: " " });
  assert.equal(toNumberLoose("26 463.98"), 26463.98);
  assert.equal(toNumberLoose("26.463,98"), 26463.98);
  assert.equal(toNumberLoose("15.175"), 15.175);
  assert.equal(formatNumberEsAR(26463.98, 2, 2), "26 463.98");
  assert.equal(formatMoney(126018.98), "$ 126 018.98");
  assert.equal(formatNumericForDisplay("26.463,98", "iva_monto"), "26 463.98");
  setNumberFormat(null);
});

test("coma decimal y punto de miles", () => {
  setNumberFormat({ decimal: ",", thousands: "." });
  assert.equal(toNumberLoose("1.234,56"), 1234.56);
  assert.equal(formatMoney(152482.96), "$ 152.482,96");
  setNumberFormat(null);
});
