/** @module miguitas/state — proceso abierto, comprobantes y ediciones del operador. */
import { loadViewMode } from "../core/state.js";
import { refreshIvaIssues } from "./iva.js";
import { preserveRemovedFromPreview } from "./previewRemove.js";

export var qs = new URLSearchParams(location.search);
export var state = {
  catalog: null,
  comps: [],
  processNumber: "",
  empresa: "",
  viewMode: loadViewMode(),
  carouselIndex: 0,
  loaded: null, // proceso abierto y cómo se abrió: { process_number, empresa, base, saved }
  saveStatus: "",
  summaryText: ""
};
export var embed = (function () {
  if (qs.has("embed")) {
    var v = (qs.get("embed") || "1").trim().toLowerCase();
    return !(v === "0" || v === "false" || v === "no" || v === "off");
  }
  return !!(qs.get("proceso") && (qs.get("import_id") || qs.get("cliente")));
})();

/** Guarda edits de los refs visibles en payload/comp antes de destruir el DOM. */
/** keepRefs: leer los campos sin re-render después (autosave, import). */
export function syncRefsToState(keepRefs) {
  state.comps.forEach(function (comp) {
    var r = comp.refs;
    if (!r) return;
    var p = comp.payload || (comp.payload = {});
    
    // proveedor_id es un combobox: leer _value en vez de .value
    if (r.proveedor_id && r.proveedor_id._value !== undefined) {
      p.proveedor_id = r.proveedor_id._value === "" ? null : Number(r.proveedor_id._value);
    }
    
    // tipo_comprobante_id es un select normal
    p.tipo_comprobante_id = r.tipo_comprobante_id.value === "" ? null : Number(r.tipo_comprobante_id.value);
    
    ["punto_venta", "numero", "fecha_emision"].forEach(function (k) { p[k] = r[k].value; });
    comp.categoria_id = r.categoria_id.value === "" ? null : Number(r.categoria_id.value);
    comp.centro_costo_id = r.centro_costo_id.value === "" ? null : Number(r.centro_costo_id.value);
    if (!keepRefs) delete comp.refs;
  });
}

function isDupMsg(m) {
  var s = String(m);
  return s.indexOf("Ya está en Miguitas") !== -1 || s.indexOf("Ya existe en Miguitas") !== -1;
}

/** Identidad del comprobante en Miguitas (mismos campos que el dedupe del server). */
export function docKey(p) {
  p = p || {};
  return [p.proveedor_id, p.tipo_comprobante_id, p.punto_venta, p.numero].map(function (v) {
    return v == null || v === "" ? "" : Number(v);
  }).join("|");
}

/**
 * Carga previa de ESTE comprobante, o null. La tarjeta nunca se bloquea: si se
 * edita proveedor/tipo/PV/número pasa a ser otro comprobante y se puede importar;
 * si se vuelve al valor original, la marca reaparece.
 */
export function importedOf(comp) {
  return comp.imported && comp.imported.key === docKey(comp.payload) ? comp.imported : null;
}

/** El dedupe del preview encuentra la factura recién creada: ese aviso sobra. */
export function dropOwnDupWarning(comp) {
  var imp = importedOf(comp);
  if (imp && imp.createdNow) {
    comp.warnings = (comp.warnings || []).filter(function (m) { return !isDupMsg(m); });
  }
}

/** Cambió la identidad: soltar el aviso de duplicado viejo (el alta lo rechequea). */
export function clearDuplicate(comp) {
  comp.duplicate = null;
  comp.warnings = (comp.warnings || []).filter(function (m) { return !isDupMsg(m); });
  comp.issues = (comp.issues || []).filter(function (m) { return !isDupMsg(m); });
  if (!comp.issues.length) comp.importable = true;
}

export function overrides() {
  syncRefsToState(true);
  return state.comps.map(function (comp) {
    var p = comp.payload || {};
    var o = {
      index: comp.index,
      proveedor_id: p.proveedor_id == null || p.proveedor_id === "" ? null : Number(p.proveedor_id),
      tipo_comprobante_id: p.tipo_comprobante_id == null || p.tipo_comprobante_id === "" ? null : Number(p.tipo_comprobante_id),
      categoria_id: comp.categoria_id == null || comp.categoria_id === "" ? null : Number(comp.categoria_id),
      centro_costo_id: comp.centro_costo_id == null || comp.centro_costo_id === "" ? null : Number(comp.centro_costo_id),
      punto_venta: p.punto_venta || "",
      numero: p.numero || "",
      fecha_emision: p.fecha_emision || ""
    };
    if (comp.itemsDirty && comp.draft && Array.isArray(comp.draft.items)) {
      o.items = comp.draft.items.map(function (it) {
        return it && typeof it === "object" ? Object.assign({}, it) : it;
      });
    }
    if (comp.alicuotasDirty) {
      o.importe_neto = p.importe_neto;
      o.alicuotas_iva = (comp.iva_rows || []).map(function (r) { return Object.assign({}, r); });
    }
    return o;
  });
}

export function applyComps(list, keepFlags) {
  var prevExcluded = {};
  var prevDirty = {};
  var prevAlicuotas = {};
  var prevImported = {};
  var prevComps = state.comps;
  if (keepFlags) {
    state.comps.forEach(function (c) {
      if (c.excluded) prevExcluded[c.index] = true;
      if (c.itemsDirty) prevDirty[c.index] = true;
      if (c.alicuotasDirty) prevAlicuotas[c.index] = true;
      if (c.imported) prevImported[c.index] = c.imported;
    });
  }
  state.comps = (list || []).map(function (c) {
    if (prevExcluded[c.index]) c.excluded = true;
    if (prevDirty[c.index]) c.itemsDirty = true;
    if (prevAlicuotas[c.index]) {
      c.alicuotasDirty = true;
      refreshIvaIssues(c, (state.catalog || {}).alicuotas_iva);
    }
    if (prevImported[c.index]) {
      c.imported = prevImported[c.index];
      dropOwnDupWarning(c);
    }
    return c;
  });
  if (keepFlags) preserveRemovedFromPreview(prevComps, state.comps);
}
