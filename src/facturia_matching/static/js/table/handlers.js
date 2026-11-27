import { applyProveedorToCuit, stripDuplicatedIvaFromOtros } from "../rows/index.js";
import {
  allContentLinesExplicitZeroIva,
  classifyComprobanteTaxMode,
  clearFacIvaFooter,
  persistRealignedFooterRates,
} from "../comprobanteTax/index.js";
import { syncOtrosFooterFromRowSelection } from "../comprobanteView/footer.js";
import {
  isFacturaCTypeId,
  findOptionLabel,
} from "../utils/index.js";
import { groupBounds } from "../singleLine/index.js";
import { updateRowTotals } from "./totals.js";
import { DOC_NUM_KEY } from "./constants.js";
import { comprobanteDigitUiHint } from "../validation/index.js";

function syncFacIvaFooterAfterIvaChange(state, rowIdx) {
  const [s, e] = groupBounds(state.rows, rowIdx);
  const groupRows = state.rows.slice(s, e);
  if (allContentLinesExplicitZeroIva(groupRows)) {
    clearFacIvaFooter(groupRows);
    return;
  }
  // Cambió la alícuota: el pie no puede seguir guardando la vieja (iría a Odoo).
  persistRealignedFooterRates(groupRows);
}

export function isTotalAffectingKey(k) {
  return (
    k === "invoice_line_ids/quantity" ||
    k === "invoice_line_ids/price_unit" ||
    k === "iva_monto" ||
    k === "otros_impuestos_monto" ||
    /^otros_impuestos_\d+_monto$/.test(k)
  );
}

/** Re-renderiza si el modo cruza el límite line (cambia columna IVA vs pie editable). */
export function maybeRerenderOnTaxModeChange(state, rowIdx, handlers) {
  const [s, e] = groupBounds(state.rows, rowIdx);
  const compKey = String(state.rows[s]?.__comprobante_idx ?? s);
  const groupRows = state.rows.slice(s, e);
  const oldMode = state.comprobanteTaxModes?.[compKey];
  const newMode = classifyComprobanteTaxMode(groupRows);
  state.comprobanteTaxModes[compKey] = newMode;
  if (oldMode !== newMode && (oldMode === "line" || newMode === "line")) {
    handlers?.onRerender?.();
    return true;
  }
  return false;
}

export function refreshComprobanteHints(tableWrap, state) {
  tableWrap.querySelectorAll("[data-doc-hint-row]").forEach((el) => {
    const r = parseInt(el.getAttribute("data-doc-hint-row"), 10);
    const hint = comprobanteDigitUiHint(state.rows[r]?.[DOC_NUM_KEY]);
    if (!hint) {
      el.textContent = "";
      el.removeAttribute("title");
      el.hidden = true;
      el.className = "fieldHint";
      return;
    }
    el.textContent = hint.text;
    el.title = hint.text;
    el.hidden = false;
    el.className = hint.kind === "bad" ? "fieldHint bad" : "fieldHint warn";
  });
}

export function handleSelectionChange(state, r, k, ctx) {
  const { refs, handlers } = ctx;
  const tableWrap = refs?.tableWrap;
  if (k === "invoice_line_ids/account_id") {
    // Force-sync cuenta a todas las líneas del comprobante (chrome/tabla).
    const [s, e] = groupBounds(state.rows, r);
    const val = String(state.rows[r]?.[k] ?? "").trim();
    for (let i = s; i < e; i++) {
      if (state.rows[i]) state.rows[i][k] = val;
    }
    handlers.onRerender?.();
    return;
  }
  if (k === "partner_id") {
    applyProveedorToCuit(state, r);
    // Unifica partner en todas las filas del comprobante (como el backend).
    const [s, e] = groupBounds(state.rows, r);
    const partner = String(state.rows[r]?.partner_id ?? "").trim();
    for (let i = s; i < e; i++) {
      if (state.rows[i]) state.rows[i].partner_id = partner;
    }
    // Siempre rematchear: aparece/desaparece «Buscar OCs» según el nuevo proveedor.
    // skipAutoSave lo setea rematchPurchase tras sus guards (evita quedar trabado).
    if (handlers.onRematchPurchase) {
      handlers.onRematchPurchase(r);
      return;
    }
    handlers.onRerender?.();
    return;
  }
  if (k === "journal_id" || k === "x_studio_category") {
    const [s, e] = groupBounds(state.rows, r);
    const val = String(state.rows[r]?.[k] ?? "").trim();
    for (let i = s; i < e; i++) {
      if (state.rows[i]) state.rows[i][k] = val;
    }
    return;
  }
  if (k === "invoice_line_ids/product_id") {
    if (handlers.onRematchProductUom) {
      handlers.onRematchProductUom(r);
      return;
    }
  }
  if (k === "__um_empresa") {
    if (handlers.onSelectProductUom) {
      const uomId = String(state.rows[r]?.__um_empresa_id || "").trim();
      if (uomId) handlers.onSelectProductUom(r, uomId);
      return;
    }
  }
  if (k === "l10n_latam_document_type_id") {
    const docTypeRaw = String(state.rows[r]?.[k] ?? "").trim();
    const ivaKey = "iva_pct";
    const docOpts = state.options?.document_types || [];
    const docLabel = findOptionLabel(docOpts, docTypeRaw);
    if (docLabel) state.rows[r].__doc_type_label = docLabel;
    const isFacturaC =
      isFacturaCTypeId(docTypeRaw, state) ||
      (() => {
        const lab = findOptionLabel(docOpts, docTypeRaw).toUpperCase();
        return lab === "FACTURAS C" || lab === "FACTURA C" || lab === "C";
      })();
    if (isFacturaC) {
      state.rows[r][ivaKey] = "IVA No Corresponde";
      state.rows[r].__iva_monto_manual = false;
      syncFacIvaFooterAfterIvaChange(state, r);
      stripDuplicatedIvaFromOtros(state.rows);
      const ivaSel = tableWrap?.querySelector(`select[data-r="${r}"][data-k="${ivaKey}"]`);
      if (ivaSel) ivaSel.value = "IVA No Corresponde";
      handlers.onRerender?.();
      return;
    }
  }
  if (k === "iva_pct") {
    state.rows[r].__iva_monto_manual = false;
    syncFacIvaFooterAfterIvaChange(state, r);
    stripDuplicatedIvaFromOtros(state.rows);
    updateRowTotals(state, refs, r);
    if (!maybeRerenderOnTaxModeChange(state, r, handlers)) {
      if (handlers.onRerender) handlers.onRerender();
      else handlers.onUpdateComprobanteFooters?.();
    }
    return;
  }
  if (k === "otros_impuestos" || /^otros_impuestos_\d+$/.test(k)) {
    syncOtrosFooterFromRowSelection(state, r);
    updateRowTotals(state, refs, r);
    handlers.onUpdateComprobanteFooters?.();
    return;
  }
}
