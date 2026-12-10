import { describe, it } from "node:test";
import assert from "node:assert/strict";
import {
  claimedIvaPcts,
  filterOtrosImpuestoOptions,
  otrosLabelMatchesIvaPct,
  stripDuplicatedIvaFromOtros,
} from "../../src/facturia_matching/static/js/rows/ivaOtrosExclusion.js";

const CATALOG = [
  "IVA 21%",
  "VAT 21%",
  "IVA 10,5%",
  "IVA 10.5%",
  "VAT 10.5%",
  "IVA 27%",
  "IVA Adicional 20%",
  "IVA Adicional 21%",
  "Percepción IVA Sufrida",
  "Perc IVA",
  "P. IIBB CABA",
  "IVA Exento",
  "0% EXEMPT",
];

describe("otrosLabelMatchesIvaPct", () => {
  it("IVA 21% and VAT 21% match pct 21", () => {
    assert.equal(otrosLabelMatchesIvaPct("IVA 21%", "21"), true);
    assert.equal(otrosLabelMatchesIvaPct("VAT 21%", "21"), true);
    assert.equal(otrosLabelMatchesIvaPct("IVA  21 %", "21"), true);
    assert.equal(otrosLabelMatchesIvaPct("IVA 10,5%", "21"), false);
    assert.equal(otrosLabelMatchesIvaPct("IVA Adicional 20%", "21"), false);
    assert.equal(otrosLabelMatchesIvaPct("IVA Adicional 21%", "21"), false);
    assert.equal(otrosLabelMatchesIvaPct("Percepción IVA Sufrida", "21"), false);
    assert.equal(otrosLabelMatchesIvaPct("Perc IVA", "21"), false);
  });

  it("10,5 and 10.5 match the same rate either way", () => {
    for (const pct of ["10,5", "10.5"]) {
      assert.equal(otrosLabelMatchesIvaPct("IVA 10,5%", pct), true);
      assert.equal(otrosLabelMatchesIvaPct("IVA 10.5%", pct), true);
      assert.equal(otrosLabelMatchesIvaPct("VAT 10.5%", pct), true);
      assert.equal(otrosLabelMatchesIvaPct("IVA 21%", pct), false);
    }
  });

  it("hides a special only when that label is the chosen IVA", () => {
    assert.equal(otrosLabelMatchesIvaPct("IVA Exento", "IVA Exento"), true);
    assert.equal(otrosLabelMatchesIvaPct("0% EXEMPT", "IVA Exento"), true);
    assert.equal(otrosLabelMatchesIvaPct("IVA 21%", "IVA Exento"), false);
    assert.equal(otrosLabelMatchesIvaPct("IVA Exento", "21"), false);
  });

  it("pct 0 claims nothing", () => {
    assert.equal(otrosLabelMatchesIvaPct("IVA 21%", "0"), false);
    assert.equal(otrosLabelMatchesIvaPct("IVA 0%", "0"), false);
  });
});

describe("filterOtrosImpuestoOptions", () => {
  it("drops only the rate chosen on that comprobante", () => {
    const rows = [
      { __comprobante_idx: 1, iva_pct: "21" },
      { __comprobante_idx: 1, iva_pct: "21" },
      { __comprobante_idx: 2, iva_pct: "10,5" },
    ];
    const on21 = filterOtrosImpuestoOptions(CATALOG, rows, 0).map(String);
    assert.equal(on21.includes("IVA 21%"), false);
    assert.equal(on21.includes("VAT 21%"), false);
    assert.equal(on21.includes("IVA 10,5%"), true);
    assert.equal(on21.includes("IVA Adicional 21%"), true);
    assert.equal(on21.includes("Percepción IVA Sufrida"), true);
    assert.equal(on21.includes("P. IIBB CABA"), true);

    const on105 = filterOtrosImpuestoOptions(CATALOG, rows, 2).map(String);
    assert.equal(on105.includes("IVA 10,5%"), false);
    assert.equal(on105.includes("VAT 10.5%"), false);
    assert.equal(on105.includes("IVA 21%"), true);
  });

  it("hides every rate present on the comprobante and nothing else", () => {
    const rows = [
      { __comprobante_idx: 1, iva_pct: "21" },
      { __comprobante_idx: 1, iva_pct: "10,5" },
    ];
    const opts = filterOtrosImpuestoOptions(CATALOG, rows, 1).map(String);
    assert.equal(opts.includes("IVA 21%"), false);
    assert.equal(opts.includes("IVA 10,5%"), false);
    assert.equal(opts.includes("IVA 27%"), true);
    assert.equal(opts.includes("IVA Adicional 20%"), true);
  });
});

describe("stripDuplicatedIvaFromOtros", () => {
  it("clears the chosen rate on every line and keeps FacturIA amounts", () => {
    const rows = [
      {
        __comprobante_idx: 1,
        iva_pct: "21",
        otros_impuestos: "IVA 21%",
        otros_impuestos_monto: "143488.27",
        otros_impuestos_2: "Percepción IVA Sufrida",
        otros_impuestos_2_monto: "20406.47",
        __fac_percepciones: [{ ui_monto_key: "otros_impuestos_monto", amount_key: "percepcion_iibb", monto: "19944.19" }],
      },
      {
        __comprobante_idx: 1,
        iva_pct: "21",
        otros_impuestos: "IVA 21%",
        otros_impuestos_monto: "10",
        otros_impuestos_3: "IVA 21%",
        otros_impuestos_3_monto: "50",
      },
      {
        __comprobante_idx: 2,
        iva_pct: "10,5",
        otros_impuestos: "IVA 21%",
        otros_impuestos_monto: "80",
      },
    ];

    assert.equal(stripDuplicatedIvaFromOtros(rows), true);

    assert.equal(rows[0].otros_impuestos, "");
    assert.equal(rows[0].otros_impuestos_monto, "143488.27");
    assert.equal(rows[0].otros_impuestos_2, "Percepción IVA Sufrida");
    assert.equal(rows[0].otros_impuestos_2_monto, "20406.47");

    assert.equal(rows[1].otros_impuestos, "");
    assert.equal(rows[1].otros_impuestos_monto, "10");
    assert.equal(rows[1].otros_impuestos_3, "");
    assert.equal(rows[1].otros_impuestos_3_monto, "");

    assert.equal(rows[2].otros_impuestos, "IVA 21%");
    assert.equal(rows[2].otros_impuestos_monto, "80");
    assert.deepEqual(claimedIvaPcts([rows[2]]), ["10,5"]);
  });

  it("does not clear when the chosen IVA is 0", () => {
    const rows = [
      {
        __comprobante_idx: 1,
        iva_pct: "0",
        otros_impuestos: "IVA 21%",
        otros_impuestos_monto: "12",
      },
    ];
    assert.equal(stripDuplicatedIvaFromOtros(rows), false);
    assert.equal(rows[0].otros_impuestos, "IVA 21%");
    assert.equal(rows[0].otros_impuestos_monto, "12");
  });
});
