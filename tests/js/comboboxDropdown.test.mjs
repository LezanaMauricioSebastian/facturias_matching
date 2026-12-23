import assert from "node:assert/strict";
import { describe, it } from "node:test";

// Minimal DOM stubs: dropdown.js only touches these members.
const listeners = { document: [], window: [] };
globalThis.document = {
  addEventListener: (type) => listeners.document.push(type),
};
globalThis.window = {
  innerHeight: 800,
  addEventListener: (type) => listeners.window.push(type),
};

const {
  dismissCombobox,
  getOpenCombobox,
  installComboboxGlobalListeners,
  openComboboxList,
  setOpenCombobox,
} = await import("../../src/facturia_matching/static/js/combobox/dropdown.js");

function fakeClassList() {
  const set = new Set();
  return {
    add: (c) => set.add(c),
    remove: (c) => set.delete(c),
    contains: (c) => set.has(c),
  };
}

function fakeCombobox() {
  const root = { classList: fakeClassList(), contains: () => false };
  const input = {
    value: "",
    getBoundingClientRect: () => ({ left: 0, top: 100, bottom: 120, width: 200 }),
  };
  const listEl = { hidden: true, style: {}, innerHTML: "", scrollHeight: 50, classList: fakeClassList() };
  return { root, input, listEl };
}

const OPTS = [
  { id: 7, name: "LA ALEMANA SRL · 30-12345678-9", vat: "30-12345678-9" },
  { id: 9, name: "GORDON DAN ALAN · 20-11111111-1", vat: "20-11111111-1" },
];

describe("combobox dropdown", () => {
  it("installs global listeners only once", () => {
    installComboboxGlobalListeners();
    installComboboxGlobalListeners();
    assert.deepEqual(listeners.document, ["click"]);
    assert.deepEqual(listeners.window.sort(), ["resize", "scroll"]);
  });

  it("filters by tokens and CUIT digits", () => {
    const { root, input, listEl } = fakeCombobox();
    openComboboxList(root, input, listEl, OPTS, "", "2011111", "");
    assert.match(listEl.innerHTML, /GORDON/);
    assert.doesNotMatch(listEl.innerHTML, /ALEMANA/);
    assert.equal(listEl.hidden, false);
    assert.ok(root.classList.contains("combobox-open"));
  });

  it("reverts the input with the default label (name + id)", () => {
    const { root, input, listEl } = fakeCombobox();
    setOpenCombobox(openComboboxList(root, input, listEl, OPTS, "7", "x", ""));
    input.value = "typed";
    dismissCombobox(true);
    assert.equal(input.value, "LA ALEMANA SRL · 30-12345678-9 (7)");
    assert.equal(getOpenCombobox(), null);
    assert.equal(listEl.hidden, true);
  });

  it("reverts the input with a custom displayLabel when the entry has one", () => {
    const { root, input, listEl } = fakeCombobox();
    const entry = openComboboxList(root, input, listEl, OPTS, "9", "", "");
    entry.displayLabel = (opts, v) => opts.find((o) => String(o.id) === v).name;
    setOpenCombobox(entry);
    dismissCombobox(true);
    assert.equal(input.value, "GORDON DAN ALAN · 20-11111111-1");
  });
});
