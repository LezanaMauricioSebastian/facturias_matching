/**
 * Preview Miguitas: Borrar quita una línea. Si no queda ninguna,
 * el comprobante sale de la lista (solo en esta sesión del panel).
 * Recalcular reconstruye los comprobantes desde el proceso, así que
 * hay que conservar el flag por índice.
 */

export function hideComprobanteIfNoItems(comp) {
  if (!comp || !comp.draft || !Array.isArray(comp.draft.items)) return false;
  if (comp.draft.items.length) return false;
  comp.removedFromPreview = true;
  comp.excluded = true;
  return true;
}

export function visiblePreviewComps(comps) {
  return (comps || []).filter(function (c) {
    return c && !c.removedFromPreview;
  });
}

export function preserveRemovedFromPreview(prevComps, nextComps) {
  var removed = {};
  (prevComps || []).forEach(function (c) {
    if (c && c.removedFromPreview) removed[c.index] = true;
  });
  (nextComps || []).forEach(function (c) {
    if (c && removed[c.index]) {
      c.removedFromPreview = true;
      c.excluded = true;
    }
  });
  return nextComps;
}
