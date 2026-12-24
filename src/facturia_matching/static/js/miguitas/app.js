/** @module miguitas/app — preview de Miguitas: cargar, recalcular, guardar, importar y restaurar. */
import { closeArchivoViewer } from "../comprobanteView/archivoViewer.js";
import { api, bodyBase } from "./api.js";
import { $, el } from "./dom.js";
import { buildDraft, createAutoSaver, restoreSaved } from "./draftSave.js";
import { refreshIvaIssues } from "./iva.js";
import { visiblePreviewComps } from "./previewRemove.js";
import {
  connectActions,
  render,
  renderSummaryLine,
  setViewMode,
  shiftCarousel,
  syncViewModeButtons,
  updateProcessTotal,
} from "./render.js";
import {
  applyComps,
  docKey,
  dropOwnDupWarning,
  embed,
  importedOf,
  overrides,
  qs,
  state,
} from "./state.js";

var cb = { import_id: qs.get("import_id"), token: qs.get("token") };
if (embed) {
  document.documentElement.classList.add("embed-mode");
  document.body.classList.add("embed-mode");
}
$("proceso").value = qs.get("proceso") || "";
$("empresa").value = qs.get("empresa") || "";

function status(msg, isErr) {
  var s = $("status");
  s.textContent = msg || "";
  s.className = isErr ? "status bad" : "status";
}
/** Resultado del import: cartel destacado (kind: ok | partial | none). */
function statusResult(kind, title, detail) {
  var s = $("status");
  s.textContent = "";
  s.className = "status miguitasResult miguitasResult--" + kind;
  s.appendChild(el("strong", { text: title }));
  if (detail) s.appendChild(el("div", { text: detail }));
}

function closeArchivo() {
  closeArchivoViewer();
}

var autoSave = createAutoSaver({
  build: function () {
    var L = state.loaded;
    return L ? buildDraft(state.comps, overrides(), L.base, L.saved) : null;
  },
  send: function (comprobantes, closing) {
    var body = JSON.stringify({ empresa: state.loaded.empresa, comprobantes: comprobantes });
    return api("/api/miguitas/proceso/" + state.loaded.process_number + "/draft", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: body,
      // keepalive: que el guardado sobreviva al cierre del panel (el navegador limita a 64 KB).
      keepalive: !!closing && body.length < 30000
    });
  },
  onStatus: function (s) {
    state.saveStatus = s;
    renderSummaryLine();
  }
});

connectActions({ scheduleSave: function () { autoSave.schedule(); }, recalc: recalc });

function rememberLoaded(data, empresa) {
  state.loaded = null;
  state.saveStatus = "";
  // No se pudo leer lo guardado: no autoguardar encima.
  if (data.draft_error) return;
  var L = { process_number: Number(data.process_number), empresa: empresa || null, base: {}, saved: {} };
  overrides().forEach(function (o) { L.base[o.index] = o; });
  state.comps.forEach(function (c) { if (c.saved) L.saved[c.index] = c.saved; });
  state.loaded = L;
  autoSave.reset();
}

/** opts.regenerate: ignorar y pisar las ediciones guardadas (botón Restaurar). */
async function load(opts) {
  var restore = !!(opts && opts.regenerate);
  closeArchivo();
  status(restore ? "Restaurando…" : "Cargando…");
  try {
    await autoSave.flush(); // lo pendiente del proceso que estaba abierto
    var q = new URLSearchParams();
    if ($("empresa").value) q.set("empresa", $("empresa").value);
    if (restore) q.set("regenerate", "true");
    var data = await api("/api/miguitas/proceso/" + Number($("proceso").value) + (q.toString() ? "?" + q : ""));
    var imported = {};
    if (restore) state.comps.forEach(function (c) { imported[c.index] = c.imported; });
    state.catalog = data.catalog;
    applyComps(data.comprobantes || [], false);
    // Restaurar no olvida lo que ya se cargó en Miguitas.
    state.comps.forEach(function (c) {
      if (imported[c.index]) c.saved = { imported: imported[c.index] };
    });
    state.comps.forEach(function (c) {
      restoreSaved(c);
      refreshIvaIssues(c, (state.catalog || {}).alicuotas_iva);
      dropOwnDupWarning(c);
    });
    state.processNumber = String(data.process_number || $("proceso").value);
    state.empresa = String($("empresa").value || "").trim();
    state.carouselIndex = 0;
    rememberLoaded(data, state.empresa);
    render();
    $("btnRestore").disabled = false;
    if (restore) {
      await autoSave.overwrite();
      if (state.saveStatus !== "error") status("Se restauraron los datos originales.");
      else status("Se restauraron los datos originales, pero no se pudo guardar: al reabrir pueden volver tus cambios.", true);
    } else if (data.draft_error) {
      status("No se pudieron recuperar los cambios guardados y lo que edites ahora no se va a guardar. Cerrá y volvé a abrir.", true);
    } else {
      status(state.comps.length + " comprobante(s) en el proceso " + data.process_number +
        (state.comps.some(function (c) { return c.saved; }) ? " · con tus cambios guardados" : ""));
    }
  } catch (e) {
    status(e.message, true);
  }
}

async function recalc(opts) {
  opts = opts || {};
  if (!opts.silent) status("Recalculando matching…");
  try {
    var b = bodyBase();
    // Cambiaron el número sin Buscar: es otro proceso, no mezclar ediciones.
    if (state.loaded && b.process_number !== state.loaded.process_number) return load();
    b.comprobantes = overrides();
    var data = await api("/api/miguitas/proceso/" + b.process_number + "/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(b)
    });
    // Si editaron mientras se recalculaba, esta respuesta es vieja: pisaría lo tipeado.
    if (JSON.stringify(overrides()) !== JSON.stringify(b.comprobantes)) return recalc(opts);
    state.catalog = data.catalog;
    applyComps(data.comprobantes || [], true);
    render();
    if (!opts.silent) status("Preview actualizado");
    return data;
  } catch (e) {
    status(e.message, true);
    throw e;
  }
}

function showImportResult(created, dupes, errors) {
  function ids(list) {
    return list.map(function (x) { return x.factura_id; }).filter(Boolean)
      .map(function (id) { return "#" + id; }).join(", ");
  }
  var n = created.length;
  var title = n
    ? "✓ " + (n === 1 ? "Factura importada a Miguitas" : n + " facturas importadas a Miguitas") +
      (ids(created) ? ": " + ids(created) : "")
    : "No se importó ninguna factura";
  var bits = [];
  if (dupes.length) bits.push(dupes.length + " ya en Miguitas" + (ids(dupes) ? " (" + ids(dupes) + ")" : ""));
  if (errors.length) {
    bits.push(errors.length + " con error: " +
      errors.map(function (e) { return "comprobante " + (e.index + 1) + ": " + e.error; }).join(" | "));
  }
  statusResult(!n ? "none" : errors.length ? "partial" : "ok", title, bits.join(" · "));
}

async function doImport() {
  var toSend = visiblePreviewComps(state.comps).filter(function (x) {
    return x.importable && !x.excluded && !importedOf(x) && !x.duplicate;
  });
  var n = toSend.length;
  if (!n) {
    status("No hay comprobantes para importar (todos excluidos, ya en Miguitas o con errores).", true);
    return;
  }
  // En iframe FacturIA (sin allow-modals) confirm() falla en silencio y el click “no hace nada”.
  if (!embed && !window.confirm("Se crearán " + n + " factura(s) en Miguitas. ¿Confirmás?")) return;
  $("btnImport").disabled = true;
  $("btnRestore").disabled = true;
  status("Importando…");
  try {
    var b = bodyBase();
    b.confirm = true;
    b.comprobantes = overrides();
    if (cb.import_id && cb.token) {
      b.import_id = Number(cb.import_id);
      b.token = cb.token;
    }
    b.only = toSend.map(function (x) { return x.index; });
    var res = await api("/api/miguitas/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(b)
    });
    var dupes = res.skipped_duplicates || [];
    var created = res.created || [];
    var errors = res.errors || [];
    // La marca usa lo que se envió, no lo que se haya tipeado mientras tanto.
    function mark(entry, createdNow) {
      var comp = state.comps.find(function (c) { return c.index === entry.index; });
      var sent = b.comprobantes.find(function (o) { return o.index === entry.index; });
      if (!comp || entry.factura_id == null) return;
      comp.imported = { id: entry.factura_id, createdNow: createdNow, key: docKey(sent) };
    }
    dupes.forEach(function (d) { mark(d, false); });
    created.forEach(function (c) { mark(c, true); });
    // No hacer load(): tiraba los PV/número editados. Si el recalc falla, la marca igual se ve.
    if (created.length || dupes.length) {
      try { await recalc({ silent: true }); } catch (e) { render(); }
      autoSave.schedule();
    }
    showImportResult(created, dupes, errors);
    updateProcessTotal();
  } catch (e) {
    status(e.message, true);
    updateProcessTotal();
  } finally {
    $("btnRestore").disabled = false;
  }
}

/**
 * Restaurar pide un segundo click en el mismo botón: descarta ediciones y no se
 * puede deshacer, y en el iframe de FacturIA confirm() no se ve.
 */
var RESTORE_ICON = '<svg viewBox="0 0 24 24" width="17" height="17" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/></svg>';
var restoreTimer = null;
function setRestoreConfirming(on) {
  clearTimeout(restoreTimer);
  var btn = $("btnRestore");
  btn.classList.toggle("is-confirming", on);
  btn.innerHTML = RESTORE_ICON + (on ? "<span>¿Descartar tus cambios?</span>" : "");
  btn.setAttribute("aria-label", on ? "Confirmar: descartar tus cambios" : "Restaurar los datos originales");
  if (on) restoreTimer = setTimeout(function () { setRestoreConfirming(false); }, 5000);
}
async function onRestoreClick() {
  var btn = $("btnRestore");
  if (!btn.classList.contains("is-confirming")) { setRestoreConfirming(true); return; }
  setRestoreConfirming(false);
  btn.disabled = true;
  // Cambiaron el número sin Buscar: restaurar el proceso que se está viendo.
  if (state.loaded) {
    $("proceso").value = state.loaded.process_number;
    $("empresa").value = state.loaded.empresa || "";
  }
  try { await load({ regenerate: true }); } finally { btn.disabled = false; }
}
setRestoreConfirming(false);
$("btnRestore").addEventListener("click", onRestoreClick);
$("btnRestore").addEventListener("blur", function () { setRestoreConfirming(false); });

$("btnBuscar").addEventListener("click", load);
$("btnRecalc").addEventListener("click", recalc);
$("btnImport").addEventListener("click", doImport);
// Cierre del panel lo maneja archivoViewer; el botón puede no existir en miguitas.html.
if ($("btnCloseArchivo")) $("btnCloseArchivo").addEventListener("click", closeArchivo);
$("btnViewLista").addEventListener("click", function () { setViewMode("lista"); });
$("btnViewCarrusel").addEventListener("click", function () { setViewMode("carrusel"); });

/** Ampliar / Reducir: mismo `view-expanded` que Odoo (CSS compartido en styles.css). */
function setExpandedView(on) {
  var expanded = !!on;
  document.body.classList.toggle("view-expanded", expanded);
  document.documentElement.classList.toggle("view-expanded", expanded);
  var btn = $("btnExpandView");
  if (!btn) return;
  btn.setAttribute("aria-pressed", expanded ? "true" : "false");
  btn.title = expanded ? "Reducir" : "Ampliar";
  btn.setAttribute("aria-label", expanded ? "Reducir vista" : "Ampliar vista");
  var icon = btn.querySelector(".expandViewIcon");
  if (icon) icon.textContent = expanded ? "▣" : "▢";
}
if ($("btnExpandView")) {
  $("btnExpandView").addEventListener("click", function () {
    setExpandedView(!document.body.classList.contains("view-expanded"));
  });
}
$("btnCarouselPrev").addEventListener("click", function () { shiftCarousel(-1); });
$("btnCarouselNext").addEventListener("click", function () { shiftCarousel(1); });
$("proceso").addEventListener("keydown", function (ev) {
  if (ev.key === "Enter") { ev.preventDefault(); load(); }
});
document.addEventListener("keydown", function (ev) {
  if (ev.key === "Escape") {
    // El panel Ver factura (captura Esc primero) se cierra antes; luego recién se reduce Ampliar.
    if (document.body.classList.contains("archivo-split-open")) { closeArchivo(); return; }
    var et = ev.target;
    var inField = et && et.closest && et.closest("input, textarea, select, .combobox, [contenteditable='true']");
    if (!inField && document.body.classList.contains("view-expanded")) setExpandedView(false);
    return;
  }
  if (state.viewMode !== "carrusel") return;
  var t = ev.target;
  var tag = t && t.tagName ? t.tagName.toLowerCase() : "";
  if (tag === "input" || tag === "select" || tag === "textarea" || (t && t.isContentEditable)) return;
  if (ev.key === "ArrowLeft") { ev.preventDefault(); shiftCarousel(-1); }
  if (ev.key === "ArrowRight") { ev.preventDefault(); shiftCarousel(1); }
});

// Cualquier campo de las tarjetas. El blur re-renderiza, por eso también «change».
["input", "change"].forEach(function (type) {
  $("cards").addEventListener(type, function () { autoSave.schedule(); });
});
// Cerrar el panel antes del 1,5 s no pierde lo último.
window.addEventListener("pagehide", function () { autoSave.flushOnClose(); });
document.addEventListener("visibilitychange", function () {
  if (document.visibilityState === "hidden") autoSave.flushOnClose();
});

syncViewModeButtons();
if ($("proceso").value) load();
