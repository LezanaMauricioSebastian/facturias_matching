import {
  buildApiQuery,
  normalizeIvaPctValue,
  syncOdooProfileState,
  hasExplicitOdooProfileOverride,
  activeOdooProfile,
  dropInvalidCatalogIds,
  isDebugMode,
  setNumberFormat,
} from "../utils/index.js";
import {
  ensureOtroImpuestoColumns,
  ensureAddOtroImpuestoActionColumn,
} from "../rows/index.js";

const SUBTOTAL_KEY = "__subtotal";
const SOLO_ENCABEZADO_COL_KEY = "__solo_encabezado";

/** Columna calculada (qty×precio, sin impuestos); siempre visible, antes de Total. */
function ensureSubtotalColumn(state) {
  if (state.columns.some((c) => c.key === SUBTOTAL_KEY)) return;
  const col = {
    key: SUBTOTAL_KEY,
    label: "Subtotal",
    type: "computed",
    editable: false,
  };
  const totalIdx = state.columns.findIndex((c) => c.key === "__total_linea");
  if (totalIdx >= 0) state.columns.splice(totalIdx, 0, col);
  else state.columns.push(col);
}

/** Quita la columna legacy de tilde por factura (ahora el control es global). */
function dropSoloEncabezadoColumn(state) {
  state.columns = (state.columns || []).filter((c) => c.key !== SOLO_ENCABEZADO_COL_KEY);
}

export function odooImportButtonLabel() {
  return "Importar a Odoo";
}

export function odooImportTargetName(state) {
  return odooTenantBadgeLabel(state);
}

/** Etiqueta chica del tenant Odoo activo (ej. Odoo Central Ticket). */
export function odooTenantBadgeLabel(state) {
  const profile = activeOdooProfile(state);
  if (hasExplicitOdooProfileOverride(state)) {
    if (profile === "aliare") return "Odoo Aliare";
    if (profile === "sudata") return "Odoo Sudata";
    return "Odoo Dinner";
  }

  const empresa = String(state?.empresa || "").trim();
  const labels = state?.empresaOdooLabels || {};
  if (empresa && labels[empresa]) return labels[empresa];

  if (profile === "aliare") return "Odoo Aliare";
  if (profile === "sudata") return "Odoo Sudata";
  return "Odoo Dinner";
}

export function updateOdooTenantBadge(state, refs) {
  const badge = refs?.odooTenantBadge;
  if (!badge) return;
  if (state?.excelUser) {
    badge.textContent = "Padrón Excel";
    badge.dataset.profile = "excel";
    badge.hidden = false;
    const err = state?.excelPadron?.sheet_error;
    badge.title = err
      ? `Error Sheet: ${err}`
      : "Matching contra padrón Excel/Sheets (sin Odoo)";
    return;
  }
  const profile = activeOdooProfile(state);
  const label = odooTenantBadgeLabel(state);
  badge.textContent = label;
  badge.dataset.profile = profile;
  badge.hidden = false;
  badge.title = `Destino de importación: ${label}`;
}

export async function loadMetaAndOptions(state, urlParams = {}) {
  const empresa = urlParams.empresa || "";
  const odoo_profile = urlParams.odoo_profile || "";
  const odoo_cloud = urlParams.odoo_cloud || "";
  const url = `/api/bootstrap${buildApiQuery({ empresa, odoo_profile, odoo_cloud })}`;
  const t0 = performance.now();
  const boot = await fetch(url).then((r) => r.json());
  if (isDebugMode()) {
    console.log(
      `[timing] GET /api/bootstrap ${(performance.now() - t0).toFixed(0)}ms`,
      { empresa: empresa || null, odoo_profile: odoo_profile || null }
    );
  }
  const meta = boot?.metadata || {};
  const options = boot?.options || {};
  state.empresaOdooProfiles = boot?.empresa_odoo_profiles || {};
  state.empresaOdooLabels = boot?.empresa_odoo_labels || {};
  state.processSchema = boot?.process_schema || "";
  state.uiEnv = boot?.ui_env === "dev" ? "dev" : "prod";
  state.numberFormat = setNumberFormat(boot?.number_format);
  if (empresa) state.empresa = empresa;
  syncOdooProfileState(state, urlParams);
  if (!state.odooProfileLocked) {
    const bootProfile = boot?.odoo_profile;
    state.odooProfile =
      bootProfile === "aliare" ? "aliare" : bootProfile === "sudata" ? "sudata" : "default";
  }
  state.columns = meta.columns || [];
  state.output_headers = meta.output_headers || [];
  state.columns = [...state.columns, { key: "__total_linea", label: "Total", type: "computed" }];
  ensureOtroImpuestoColumns(state, 1);
  ensureAddOtroImpuestoActionColumn(state);
  dropSoloEncabezadoColumn(state);
  ensureSubtotalColumn(state);
  state.purchaseColumnDefs = (state.columns || []).filter((c) =>
    PURCHASE_COLUMN_KEYS.includes(c.key)
  );
  state.options = { ...state.options, ...(options || {}) };
  if (Array.isArray(state.options.iva_options)) {
    state.options.iva_options = state.options.iva_options.map((o) => normalizeIvaPctValue(o));
  }
  dropInvalidCatalogIds(state);
}

/** Claves de columnas OC; usadas también en procesoShared. */
export const PURCHASE_COLUMN_KEYS = [
  "__qty_pedido",
  "__qty_recibido",
  "__um_empresa",
  "__oc_match_note",
];
