import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  hideComprobanteIfNoItems,
  preserveRemovedFromPreview,
  visiblePreviewComps,
} from "../../src/facturia_matching/static/js/miguitas/previewRemove.js";

describe("miguitas preview remove", () => {
  it("keeps the comprobante when other lines remain", () => {
    const comp = { index: 0, draft: { items: [{ descripcion: "A" }] }, excluded: false };
    assert.equal(hideComprobanteIfNoItems(comp), false);
    assert.equal(comp.removedFromPreview, undefined);
    assert.equal(visiblePreviewComps([comp]).length, 1);
  });

  it("hides the comprobante after the last line is deleted", () => {
    const first = { index: 0, draft: { items: [] }, excluded: false };
    const next = { index: 1, draft: { items: [{ descripcion: "B" }] } };
    assert.equal(hideComprobanteIfNoItems(first), true);
    assert.equal(first.removedFromPreview, true);
    assert.equal(first.excluded, true);
    assert.deepEqual(
      visiblePreviewComps([first, next]).map((c) => c.index),
      [1]
    );
  });

  it("keeps a removed comprobante hidden after preview rebuild", () => {
    const prev = [{ index: 0, removedFromPreview: true, draft: { items: [] } }];
    const next = [
      { index: 0, draft: { items: [] } },
      { index: 1, draft: { items: [{ descripcion: "B" }] } },
    ];
    preserveRemovedFromPreview(prev, next);
    assert.equal(next[0].removedFromPreview, true);
    assert.equal(next[0].excluded, true);
    assert.deepEqual(
      visiblePreviewComps(next).map((c) => c.index),
      [1]
    );
  });
});
