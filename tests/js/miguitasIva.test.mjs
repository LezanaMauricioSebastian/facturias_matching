import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { restoreSaved } from "../../src/facturia_matching/static/js/miguitas/draftSave.js";
import {
  applyIvaRows, expectedIva, ivaAmount, ivaRows, parseImporte, refreshIvaIssues, shiftNeto, totalDifference,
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
  it("lee importes con formato argentino o con punto", () => {
    assert.deepEqual(["14.370,81", "14370.81", "14.370", "1.5", "$ 10,5", "0"].map(parseImporte), [14370.81, 14370.81, 14370, 1.5, 10.5, 0]);
    assert.deepEqual(["", "abc", "-5", "1,2,3", null].map(parseImporte), [null, null, null, null, null]);
  });
  it("redondea el medio centavo hacia arriba", () => {
    assert.deepEqual([ivaAmount(14370.81, 10.5), ivaAmount(1, 10.5), ivaAmount(100, 0)], [1508.94, 0.11, 0]);
  });
  it("sin desglose ofrece una fila para elegir", () => {
    assert.deepEqual(ivaRows(comp({ iva_rows: [] })), [row(null, 1508.94, 14370.81)]);
  });
  it("cambiar la alícuota no toca el monto; lo escribe el operador", () => {
    const c = comp({ issues: ["No existe la alícuota 5% en Miguitas.", "Falta la fecha de emisión."], warnings: ["Alícuota 21% inferida de IVA/neto.", "Sin centro de costo"] });
    applyIvaRows(c, [row(1, 1508.94)], ALIC);
    assert.deepEqual([c.payload.importe_iva, c.payload.importe_total, expectedIva(c, ALIC)], [1508.94, 15879.75, 3017.87]);
    assert.deepEqual([c.issues, c.warnings, c.alicuotasDirty], [["Falta la fecha de emisión."], ["Sin centro de costo"], true]);
    applyIvaRows(c, [row(1, 3017.8)], ALIC);
    assert.deepEqual([c.payload.importe_neto, c.payload.importe_total, expectedIva(c, ALIC), totalDifference(c)], [14370.81, 17388.61, null, 1508.86]);
  });
  it("Exento no lleva IVA", () => {
    const c = comp();
    applyIvaRows(c, [row(4, 1508.94)], ALIC);
    assert.deepEqual([c.payload.importe_iva, c.payload.importe_total, c.issues], [0, 14370.81, []]);
  });
  it("con varias alícuotas deduce el neto de cada una", () => {
    const c = comp();
    applyIvaRows(c, [row(2, 1050), row(1, 917.87)], ALIC);
    assert.deepEqual([netos(c), c.payload.importe_total, c.issues], [[10000, 4370.81], 16338.68, []]);
    applyIvaRows(c, [row(2, 1050), row(5, 0)], ALIC);
    assert.deepEqual([netos(c), c.issues], [[10000, 4370.81], []]);
  });
  it("bloquea lo incompleto o que no cierra, y se destraba al corregir", () => {
    const c = comp();
    for (const [rows, text] of [
      [[row(null, 5)], /Elegí/], [[row(1, null)], /Escribí/], [[row(1, 0)], /Escribí/],
      [[row(2, 1050), row(1, 100)], /falta asignar/], [[row(2, 1050), row(1, 5000)], /suman de más/],
      [[row(2, 1050), row(5, 0), row(1, 5000)], /suman de más/],
    ]) {
      applyIvaRows(c, rows, ALIC);
      assert.equal(c.issues.length, 1);
      assert.match(c.issues[0], text);
      assert.deepEqual([c.importable, c.payload.importe_neto], [false, 14370.81]);
    }
    applyIvaRows(c, [row(2, 1508.94)], ALIC);
    assert.deepEqual([c.issues, c.importable, totalDifference(c)], [[], true, 0]);
  });
  it("editar una línea mueve el neto y respeta el IVA escrito", () => {
    const c = comp();
    assert.equal(shiftNeto(c, -4370.81, ALIC), true);
    assert.deepEqual([c.payload.importe_neto, c.payload.importe_iva, c.alicuotasDirty], [10000, 1050, undefined]);
    applyIvaRows(c, [row(2, 1049)], ALIC);
    shiftNeto(c, 5, ALIC);
    assert.deepEqual([c.payload.importe_neto, c.payload.importe_iva], [10005, 1049]);
    applyIvaRows(c, [row(2, 525.53), row(1, 1050)], ALIC);
    assert.equal(shiftNeto(c, 5, ALIC), false);
  });
  it("al reabrir se vuelve a mandar y muestra los textos de esta pantalla", () => {
    const c = comp({ saved: { alicuotas_iva: [{}] }, iva_rows: [row(1, null, 14370.81)], issues: ["Escribí el monto de IVA de cada alícuota.", "Cada fila de IVA debe tener un neto mayor que cero."] });
    restoreSaved(c);
    refreshIvaIssues(c, ALIC);
    assert.deepEqual([c.alicuotasDirty, c.issues], [true, ["Escribí el monto de IVA de cada alícuota."]]);
  });
});
