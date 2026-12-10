import { describe, it } from "node:test";
import assert from "node:assert/strict";
import { mergePartnerOptions } from "../../src/facturia_matching/static/js/api/partners.js";

describe("mergePartnerOptions", () => {
  it("upserts remote hits into the in-memory catalog", () => {
    const state = {
      options: {
        proveedores: [
          { id: 1, name: "Alpha" },
          { id: 2, name: "Beta Old" },
        ],
      },
    };
    mergePartnerOptions(state, [
      { id: 2, name: "Beta New", vat: "20-1" },
      { id: 3, name: "Gamma" },
    ]);
    const byId = Object.fromEntries(state.options.proveedores.map((o) => [String(o.id), o]));
    assert.equal(byId["1"].name, "Alpha");
    assert.equal(byId["2"].name, "Beta New");
    assert.equal(byId["2"].vat, "20-1");
    assert.equal(byId["3"].name, "Gamma");
  });

  it("prunes query-matching locals missing from a complete remote result", () => {
    const state = {
      options: {
        proveedores: [
          { id: 1031, name: "ELIAS TEST" },
          { id: 1032, name: "ELIAS TEST 1" },
          { id: 619, name: "ian" },
        ],
      },
    };
    mergePartnerOptions(state, [], { query: "elias test", limit: 50 });
    const ids = state.options.proveedores.map((o) => o.id).sort((a, b) => a - b);
    assert.deepEqual(ids, [619]);
  });

  it("keeps remote hits that match the query while pruning other matches", () => {
    const state = {
      options: {
        proveedores: [
          { id: 1031, name: "ELIAS TEST" },
          { id: 1032, name: "ELIAS TEST 1" },
          { id: 619, name: "ian" },
        ],
      },
    };
    mergePartnerOptions(state, [{ id: 1032, name: "ELIAS TEST 1", vat: "20-9" }], {
      query: "elias test",
      limit: 50,
    });
    const byId = Object.fromEntries(state.options.proveedores.map((o) => [String(o.id), o]));
    assert.equal(byId["1031"], undefined);
    assert.equal(byId["1032"].vat, "20-9");
    assert.equal(byId["619"].name, "ian");
  });

  it("does not prune when remote length equals limit (possibly truncated)", () => {
    const remote = Array.from({ length: 3 }, (_, i) => ({
      id: 100 + i,
      name: `ELIAS REMOTE ${i}`,
    }));
    const state = {
      options: {
        proveedores: [
          { id: 1031, name: "ELIAS TEST GHOST" },
          { id: 50, name: "Other" },
          ...remote,
        ],
      },
    };
    mergePartnerOptions(state, remote, { query: "elias", limit: 3 });
    const ids = new Set(state.options.proveedores.map((o) => o.id));
    assert.equal(ids.has(1031), true);
    assert.equal(ids.has(50), true);
    assert.equal(ids.has(100), true);
  });

  it("does not prune when query is omitted (create / bootstrap merge)", () => {
    const state = {
      options: {
        proveedores: [{ id: 1031, name: "ELIAS TEST" }],
      },
    };
    mergePartnerOptions(state, [{ id: 200, name: "Nuevo" }]);
    const ids = state.options.proveedores.map((o) => o.id).sort((a, b) => a - b);
    assert.deepEqual(ids, [200, 1031]);
  });
});
