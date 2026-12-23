import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  buildDraft,
  createAutoSaver,
  docNumberHint,
  restoreSaved,
  syncDocNumberIssues,
} from "../../src/facturia_matching/static/js/miguitas/draftSave.js";

const tick = (ms) => new Promise((r) => setTimeout(r, ms));

describe("leyenda de PV / Número", () => {
  it("PV: 1 a 5 dígitos", () => {
    for (const ok of ["1", "0142", "99999", " 5 ", "000005"]) assert.equal(docNumberHint("punto_venta", ok), "");
    for (const bad of ["", null, "123456", "12a", "1-2"]) {
      assert.match(docNumberHint("punto_venta", bad), /1 a 5/);
    }
  });
  it("Número: 1 a 8 dígitos", () => {
    assert.equal(docNumberHint("numero", "99950743"), "");
    assert.match(docNumberHint("numero", "123456789"), /1 a 8/);
  });
  it("al cumplir limpia solo su error y habilita", () => {
    const pv = "El punto de venta debe tener entre 1 y 5 dígitos.";
    const c = { payload: { punto_venta: "1", numero: "2" }, issues: [pv], importable: false };
    syncDocNumberIssues(c);
    assert.deepEqual([c.issues, c.importable], [[], true]);
    c.issues = [pv, "Falta la fecha de emisión."];
    syncDocNumberIssues(c);
    assert.deepEqual([c.issues, c.importable], [["Falta la fecha de emisión."], false]);
  });
});

describe("qué se guarda", () => {
  const base = { 0: { index: 0, punto_venta: "0001", numero: "5" } };
  it("solo lo tocado, sin perder lo guardado antes", () => {
    const now = [{ index: 0, punto_venta: "0001", numero: "7" }];
    assert.deepEqual(buildDraft([{ index: 0 }], now, base, {}), [{ index: 0, numero: "7" }]);
    assert.deepEqual(buildDraft([{ index: 0 }], now, base, { 0: { index: 0, punto_venta: "0001" } }), [
      { index: 0, punto_venta: "0001", numero: "7" },
    ]);
    assert.deepEqual(buildDraft([{ index: 0 }], [base[0]], base, {}), []);
  });
  it("no guarda si se borró todo", () => {
    assert.equal(buildDraft([{ index: 0, removedFromPreview: true }], [base[0]], base, {}), null);
  });
  it("restaura líneas, excluidos y borrados", () => {
    const c = { saved: { items: [{}], excluded: true } };
    restoreSaved(c);
    assert.deepEqual([c.itemsDirty, c.excluded], [true, true]);
  });
  it("la marca de importada vuelve solo si Miguitas la sigue teniendo", () => {
    const saved = { imported: { id: 9, createdNow: true, key: "k" } };
    const viva = { saved, duplicate: { id: 9 } };
    const anulada = { saved, duplicate: null };
    restoreSaved(viva);
    restoreSaved(anulada);
    assert.equal(viva.imported.id, 9);
    assert.equal(anulada.imported, undefined);
  });
});

describe("autosave", () => {
  function setup(sendImpl) {
    const s = { data: [1], sent: [], status: [] };
    s.saver = createAutoSaver({
      build: () => s.data,
      send: (d, closing) => {
        s.sent.push([d, closing]);
        return sendImpl ? sendImpl(s) : Promise.resolve();
      },
      onStatus: (x) => s.status.push(x),
      delay: 10,
    });
    s.saver.reset();
    return s;
  }
  it("junta ediciones y no guarda si no cambió nada", async () => {
    const s = setup();
    s.saver.schedule();
    await tick(30);
    assert.equal(s.sent.length, 0);
    s.data = [2];
    s.saver.schedule();
    s.data = [3];
    s.saver.schedule();
    await tick(30);
    assert.deepEqual(s.sent, [[[3], false]]);
    assert.equal(s.status.at(-1), "synced");
  });
  it("al cerrar guarda en el acto y una sola vez", () => {
    const s = setup();
    s.data = [2];
    s.saver.schedule();
    s.saver.flushOnClose();
    s.saver.flushOnClose();
    assert.deepEqual(s.sent, [[[2], true]]);
  });
  it("lo editado durante un guardado se guarda después", async () => {
    const s = setup(() => tick(40));
    s.data = [2];
    s.saver.schedule();
    await tick(20);
    s.data = [3];
    s.saver.schedule();
    await tick(120);
    assert.deepEqual(s.sent.map((x) => x[0]), [[2], [3]]);
  });
  it("si falla lo avisa y reintenta con la próxima edición", async () => {
    let fail = true;
    const s = setup(() => (fail ? Promise.reject(new Error("x")) : Promise.resolve()));
    s.data = [2];
    s.saver.schedule();
    await tick(30);
    assert.equal(s.status.at(-1), "error");
    fail = false;
    s.saver.schedule();
    await tick(30);
    assert.equal(s.sent.length, 2);
    assert.equal(s.status.at(-1), "synced");
  });
});
