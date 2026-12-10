import { renderComprobantes, updateComprobanteFooters } from "../comprobanteView/index.js";
import { renderSummary, scheduleAutoSave } from "./autoSave.js";

export {
  applyExcelUserChrome,
  applyProcesoPayload,
  loadExcelPadronOptions,
  syncExcelConceptoColumn,
  syncExcelVisibleColumns,
  syncPurchaseColumns,
} from "./procesoApply.js";

export function purchaseStatusPart(pm) {
  if (!pm?.enabled || !pm?.show_purchase_columns) return "";
  if (pm.rows_matched || pm.oc_detected) {
    return (
      ` · OC: ${pm.rows_matched || 0}/${pm.rows_total || 0} líneas` +
      (pm.oc_detected ? ` (${pm.oc_detected})` : "")
    );
  }
  return " · OC: sin match";
}


/** Handlers mínimos cuando buscarProceso se invoca sin el objeto completo de main. */
export function createFallbackHandlers(state, refs, setStatusFn) {
  const handlers = {
    onRerender: () => renderComprobantes(state, refs, handlers),
    onUpdateComprobanteFooters: () => updateComprobanteFooters(state, refs),
    onToggleSoloEncabezadoAll: () => {},
    onDeleteRow: () => {},
    onAutoSave: () => scheduleAutoSave(state, refs, setStatusFn),
  };
  return handlers;
}

export function resolveHandlers(handlers, state, refs, setStatusFn) {
  return handlers || createFallbackHandlers(state, refs, setStatusFn);
}

export function updateSummaryFromState(refs, state) {
  renderSummary(refs, state);
}
