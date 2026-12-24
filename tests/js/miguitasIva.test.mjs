import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { restoreSaved } from "../../src/facturia_matching/static/js/miguitas/draftSave.js";
import {
  applyIvaRows, ivaAmount, ivaRows, parseImporte, shiftNeto, totalDifference,
} from "../../src/facturia_matching/static/js/miguitas/iva.js";

const ALIC = [
  { id: 3, porcentaje: 27 }, { id: 1, porcentaje: 21 }, { id: 2, porcentaje: 10.5 },
  { id: 4, porcentaje: 0 }, { id: 5, porcentaje: 0 },
];
const comp = (extra) => ({
  payload: {
    importe_neto: 14370.81, importe_iva: 1508.94, importe_percepciones: 0, importe_impuestos_internos: 0,
    importe_total: 15879.75, alicuotas_iva: [{ alicuota_iva_id: 2, importe_neto: 14370.81 }],
  },
  importe_total_factura: 15879.75, issues: [], warnings: [], importable: true, ...extra,
});

describe("IVA del pie", () => {
  it("lee importes con formato argentino o con punto", () => {
    assert.deepEqual(["14.370,81", "14370.81", "14.370", "1.5", "$ 10,5", "0"].map(parseImporte), [14370.81, 14370.81, 14370, 1.5, 10.5, 0]);
    assert.deepEqual(["", "abc", "-5", "1,2,3", null].map(parseImporte), [null, null, null, null, null]);
  });
  it("redondea el medio centavo hacia arriba", () => {
    assert.deepEqual([ivaAmount(14370.81, 10.5), ivaAmount(1, 10.5), ivaAmount(100, 0)], [1508.94, 0.11, 0]);
  });
  it("muestra la alícuota detectada con el IVA de la factura", () => {
    const c = comp();
    c.payload.importe_iva = 1508.9;
    assert.deepEqual(ivaRows(c, ALIC), [{ alicuota_iva_id: 2, importe_neto: 14370.81, importe_iva: 1508.9 }]);
  });
  it("sin desglose ofrece una fila para elegir", () => {
    const c = comp();
    c.payload.alicuotas_iva = [];
    assert.deepEqual(ivaRows(c, ALIC), [{ alicuota_iva_id: null, importe_neto: 14370.81, importe_iva: 1508.94 }]);
  });
  it("cambiar la alícuota recalcula y avisa la diferencia con la factura", () => {
    const c = comp({ issues: ["No existe la alícuota 5% en Miguitas.", "Falta la fecha de emisión."], warnings: ["Alícuota 21% inferida de IVA/neto.", "Sin centro de costo"] });
    applyIvaRows(c, [{ alicuota_iva_id: 1, importe_neto: 14370.81 }], ALIC);
    assert.deepEqual([c.payload.importe_iva, c.payload.importe_total, totalDifference(c)], [3017.87, 17388.68, 1508.93]);
    assert.deepEqual([c.issues, c.warnings, c.importable, c.alicuotasDirty], [["Falta la fecha de emisión."], ["Sin centro de costo"], false, true]);
  });
  it("bloquea filas incompletas o repetidas y se destraba al corregir", () => {
    const c = comp();
    for (const rows of [
      [{ alicuota_iva_id: null, importe_neto: 5 }],
      [{ alicuota_iva_id: 1, importe_neto: null }],
      [{ alicuota_iva_id: 1, importe_neto: 5 }, { alicuota_iva_id: 1, importe_neto: 6 }],
    ]) {
      applyIvaRows(c, rows, ALIC);
      assert.deepEqual([c.issues.length, c.importable], [1, false]);
    }
    applyIvaRows(c, [{ alicuota_iva_id: 2, importe_neto: 14370.81 }], ALIC);
    assert.deepEqual([c.issues, c.importable, totalDifference(c)], [[], true, 0]);
  });
  it("editar una línea mueve el neto solo si hay una alícuota", () => {
    const c = comp();
    assert.equal(shiftNeto(c, -4370.81, ALIC), true);
    assert.deepEqual([c.payload.importe_neto, c.payload.importe_iva, c.alicuotasDirty], [10000, 1050, undefined]);
    applyIvaRows(c, [{ alicuota_iva_id: 1, importe_neto: 10 }, { alicuota_iva_id: 2, importe_neto: 20 }], ALIC);
    assert.equal(shiftNeto(c, 5, ALIC), false);
    assert.equal(c.payload.importe_neto, 30);
  });
  it("al reabrir, el desglose guardado se vuelve a mandar", () => {
    const c = { saved: { alicuotas_iva: [{ alicuota_iva_id: 1, importe_neto: 5 }] } };
    restoreSaved(c);
    assert.equal(c.alicuotasDirty, true);
  });
});
