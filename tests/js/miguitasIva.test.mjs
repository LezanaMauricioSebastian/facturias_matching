import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { restoreSaved } from "../../src/facturia_matching/static/js/miguitas/draftSave.js";
import {
  applyIvaRows, ivaAmount, ivaRows, shiftNeto, totalDifference,
} from "../../src/facturia_matching/static/js/miguitas/iva.js";

const ALIC = [
  { id: 3, porcentaje: 27 }, { id: 1, porcentaje: 21 }, { id: 2, porcentaje: 10.5 },
  { id: 4, porcentaje: 0 }, { id: 5, porcentaje: 0 },
];
const row = (id, iva, neto = null) => ({ alicuota_iva_id: id, importe_neto: neto, importe_iva: iva });
const comp = (extra) => ({
  payload: {
    importe_neto: 14370.81, importe_iva: 1508.94, importe_percepciones: 0, importe_impuestos_internos: 0,
    importe_total: 15879.75, alicuotas_iva: [{ alicuota_iva_id: 2, importe_neto: 14370.81 }],
  },
  iva_rows: [row(2, 1508.94, 14370.81)],
  importe_total_factura: 15879.75, issues: [], warnings: [], importable: true, ...extra,
});
const netos = (c) => c.payload.alicuotas_iva.map((r) => r.importe_neto);

describe("IVA del pie", () => {
  it("redondea el medio centavo hacia arriba", () => {
    assert.deepEqual([ivaAmount(14370.81, 10.5), ivaAmount(1, 10.5), ivaAmount(100, 0)], [1508.94, 0.11, 0]);
  });
  it("sin desglose ofrece una fila para elegir", () => {
    assert.deepEqual(ivaRows(comp({ iva_rows: [] })), [row(null, 1508.94, 14370.81)]);
  });
  it("cambiar la alícuota calcula el monto y el total", () => {
    const c = comp({ issues: ["No existe la alícuota 5% en Miguitas.", "Falta la fecha de emisión."], warnings: ["Alícuota 21% inferida de IVA/neto.", "Sin centro de costo"] });
    applyIvaRows(c, [row(1, 1508.94, 14370.81)], ALIC);
    assert.deepEqual([c.payload.importe_neto, c.payload.importe_iva, c.payload.importe_total, totalDifference(c)], [14370.81, 3017.87, 17388.68, 1508.93]);
    assert.deepEqual([c.iva_rows, netos(c)], [[row(1, 3017.87, 14370.81)], [14370.81]]);
    assert.deepEqual([c.issues, c.warnings, c.alicuotasDirty], [["Falta la fecha de emisión."], ["Sin centro de costo"], true]);
  });
  it("Exento no lleva IVA y al volver se recalcula", () => {
    const c = comp();
    applyIvaRows(c, [row(4, 1508.94, 14370.81)], ALIC);
    assert.deepEqual([c.payload.importe_iva, c.payload.importe_total, c.issues], [0, 14370.81, []]);
    applyIvaRows(c, ivaRows(c).map((r) => ({ ...r, alicuota_iva_id: 2 })), ALIC);
    assert.deepEqual([c.payload.importe_iva, totalDifference(c)], [1508.94, 0]);
  });
  it("con varias alícuotas cada una conserva su neto", () => {
    const c = comp({ iva_rows: [row(2, 1050, 10000), row(1, 917.87, 4370.81)] });
    const rows = ivaRows(c);
    rows[0].alicuota_iva_id = 3;
    applyIvaRows(c, rows, ALIC);
    assert.deepEqual([netos(c), c.payload.importe_iva, c.issues], [[10000, 4370.81], 3617.87, []]);
  });
  it("sin alícuota elegida bloquea y se destraba al elegir", () => {
    const c = comp({ iva_rows: [] });
    applyIvaRows(c, ivaRows(c), ALIC);
    assert.deepEqual([c.issues, c.importable, c.payload.importe_iva], [["Elegí la alícuota de IVA."], false, 1508.94]);
    applyIvaRows(c, [row(2, null, 14370.81)], ALIC);
    assert.deepEqual([c.issues, c.importable, c.payload.importe_total], [[], true, 15879.75]);
  });
  it("editar una línea mueve el neto y el IVA", () => {
    const c = comp();
    assert.equal(shiftNeto(c, -4370.81, ALIC), true);
    assert.deepEqual([c.payload.importe_neto, c.payload.importe_iva, c.payload.importe_total, c.alicuotasDirty], [10000, 1050, 11050, undefined]);
    c.iva_rows = [row(2, 525, 5000), row(1, 1050, 5000)];
    assert.equal(shiftNeto(c, 5, ALIC), false);
  });
  it("al reabrir se vuelve a mandar", () => {
    const c = comp({ saved: { alicuotas_iva: [{}] } });
    restoreSaved(c);
    assert.equal(c.alicuotasDirty, true);
  });
});
