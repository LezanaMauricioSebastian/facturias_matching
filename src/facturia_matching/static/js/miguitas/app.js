/** @module miguitas/app — hijo Miguitas del shell preview (Lista/Carrusel + archivoViewer + rowDelete). */
import {
  closeArchivoViewer,
  openArchivoViewer,
} from "../comprobanteView/archivoViewer.js";
import { loadViewMode, persistViewMode } from "../core/state.js";
import { confirmDeleteRow, createRowDeleteButton } from "../preview/rowDelete.js";
import {
  hideComprobanteIfNoItems,
  preserveRemovedFromPreview,
  visiblePreviewComps,
} from "./previewRemove.js";
import {
  buildDraft,
  createAutoSaver,
  docNumberHint,
  isDocNumberIssue,
  restoreSaved,
  syncDocNumberIssues,
} from "./draftSave.js";
import {
  closeOpenCombobox,
  dismissCombobox,
  getOpenCombobox,
  installComboboxGlobalListeners,
  openComboboxList,
  setOpenCombobox,
} from "../combobox/dropdown.js";


var qs = new URLSearchParams(location.search);
var $ = function (id) { return document.getElementById(id); };
var state = {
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
var embed = (function () {
  if (qs.has("embed")) {
    var v = (qs.get("embed") || "1").trim().toLowerCase();
    return !(v === "0" || v === "false" || v === "no" || v === "off");
  }
  return !!(qs.get("proceso") && (qs.get("import_id") || qs.get("cliente")));
})();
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
function el(tag, props, children) {
  var n = document.createElement(tag);
  Object.keys(props || {}).forEach(function (k) {
    if (k === "text") n.textContent = props[k];
    else if (k === "html") n.innerHTML = props[k];
    else if (k === "dataset") Object.keys(props[k]).forEach(function (d) { n.dataset[d] = props[k][d]; });
    else if (k.slice(0, 2) === "on" && typeof props[k] === "function") n.addEventListener(k.slice(2).toLowerCase(), props[k]);
    else n[k] = props[k];
  });
  (children || []).forEach(function (c) { if (c) n.appendChild(c); });
  return n;
}
function money(v) {
  if (v == null || v === "") return "—";
  return Number(v).toLocaleString("es-AR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}
function letterFromTipo(tipoNombre, tipoRaw) {
  var s = String(tipoNombre || tipoRaw || "").toUpperCase();
  var m = s.match(/\b([ABCEM])\b/);
  return m ? m[1] : "—";
}
function afipCode(letter) {
  return ({ A: "01", B: "06", C: "11", E: "19", M: "51" })[letter] || "—";
}
function select(opts, value, none) {
  var s = el("select", {});
  if (none) s.appendChild(el("option", { value: "", text: none }));
  opts.forEach(function (o) {
    s.appendChild(el("option", { value: String(o.value), text: o.label }));
  });
  s.value = value == null || value === "" ? "" : String(value);
  return s;
}

/** Combobox: input + lista filtrable (patrón Odoo para Miguitas proveedor). */
/** Texto del input: nombre de la opción (sin el «(id)» que agrega optionLabel). */
function comboName(opts, value) {
  var v = String(value == null ? "" : value);
  var found = opts.find(function (o) { return String(o.id) === v; });
  return found ? found.name : "";
}

/** Combobox de proveedor (filtro por tokens + CUIT). Reusa js/combobox/dropdown.js. */
function combobox(opts, value, placeholder) {
  var wrapper = el("div", { className: "combobox" });
  var hasValue = value != null && value !== "";
  var input = el("input", {
    type: "text",
    className: "combobox-input",
    autocomplete: "off",
    spellcheck: false,
    placeholder: placeholder || "Buscar…",
    value: hasValue ? comboName(opts, value) : ""
  });
  var listEl = el("div", { className: "combobox-list", role: "listbox", hidden: true });
  wrapper.appendChild(input);
  wrapper.appendChild(listEl);
  wrapper._opts = opts;
  wrapper._value = hasValue ? String(value) : "";
  wrapper._input = input;
  wrapper._listEl = listEl;
  return wrapper;
}

function attachCombobox(wrapper, onSelect) {
  var input = wrapper._input;
  var listEl = wrapper._listEl;
  var opts = wrapper._opts;
  installComboboxGlobalListeners();

  function isOpen() {
    var open = getOpenCombobox();
    return !!open && open.root === wrapper;
  }
  function openList(query) {
    dismissCombobox(!isOpen());
    var entry = openComboboxList(wrapper, input, listEl, opts, wrapper._value, query, "");
    entry.displayLabel = comboName;
    setOpenCombobox(entry);
  }

  input.addEventListener("focus", function () { openList(""); });
  input.addEventListener("input", function () { openList(input.value || ""); });
  input.addEventListener("keydown", function (e) {
    if (e.key === "Escape") {
      if (isOpen()) closeOpenCombobox();
      input.blur();
    } else if (e.key === "Enter") {
      e.preventDefault();
      var first = listEl.querySelector(".combobox-item");
      if (first && !listEl.hidden) first.click();
    }
  });
  input.addEventListener("blur", function () {
    // Si el foco volvió al input antes del timeout (re-abrir rápido), no cerrar.
    setTimeout(function () {
      if (isOpen() && document.activeElement !== input) closeOpenCombobox();
    }, 150);
  });
  listEl.addEventListener("mousedown", function (e) { e.preventDefault(); });
  listEl.addEventListener("click", function (e) {
    var btn = e.target.closest(".combobox-item");
    if (!btn) return;
    var val = btn.getAttribute("data-value") || "";
    wrapper._value = val;
    input.value = comboName(opts, val);
    if (isOpen()) dismissCombobox(false);
    if (onSelect) onSelect(val);
  });
}

function field(label, control) {
  return el("label", {}, [el("span", { text: label }), control]);
}
function bodyBase() {
  return {
    process_number: Number($("proceso").value),
    empresa: $("empresa").value || null
  };
}
async function api(path, opts) {
  var r = await fetch(path, opts);
  var data = await r.json().catch(function () { return {}; });
  if (!r.ok) {
    var detail = data.detail;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail || data));
  }
  return data;
}

async function openArchivo(compIdx) {
  state.processNumber = String($("proceso").value || state.processNumber || "").trim();
  state.empresa = String($("empresa").value || "").trim();
  await openArchivoViewer(state, compIdx, "");
}

function closeArchivo() {
  closeArchivoViewer();
}

function lineTotal(it) {
  if (!it || typeof it !== "object") return null;
  if (it.subtotal_sin_iva != null) return it.subtotal_sin_iva;
  if (it.subtotal != null) return it.subtotal;
  if (it.importe != null) return it.importe;
  if (it.total != null) return it.total;
  var cant = it.cantidad != null ? Number(it.cantidad) : Number(it.cant);
  var pu = Number(lineUnitPrice(it));
  if (Number.isFinite(cant) && Number.isFinite(pu)) return Math.round(cant * pu * 100) / 100;
  return null;
}
function lineUnitPrice(it) {
  if (!it || typeof it !== "object") return null;
  if (it.precio_unitario != null) return it.precio_unitario;
  if (it.precio != null) return it.precio;
  if (it.unitario != null) return it.unitario;
  return null;
}
function parseNum(raw) {
  var n = parseFloat(String(raw == null ? "" : raw).replace(",", "."));
  return Number.isFinite(n) ? n : null;
}
function lineCells(it, itemIdx, comp) {
  if (!it) {
    return [
      el("td", { className: "miguitasDesc", text: "—" }),
      el("td", { className: "num", text: "—" }),
      el("td", { className: "num", text: "—" }),
      el("td", { className: "num", text: "—" })
    ];
  }
  var desc = it.descripcion || it.detalle || it.producto || it.nombre || "";
  var cant = it.cantidad != null ? it.cantidad : it.cant;
  var pu = lineUnitPrice(it);
  var totEl = el("td", { className: "num", text: money(lineTotal(it)) });
  function bindItem(field, raw) {
    if (!comp || !comp.draft || !Array.isArray(comp.draft.items)) return;
    var row = comp.draft.items[itemIdx];
    if (!row || typeof row !== "object") return;
    comp.itemsDirty = true;
    if (field === "descripcion") row.descripcion = raw;
    else if (field === "cantidad") {
      var n = parseNum(raw);
      row.cantidad = n != null ? n : raw;
      if (n != null && parseNum(row.precio_unitario) != null) {
        row.subtotal_sin_iva = Math.round(n * Number(row.precio_unitario) * 100) / 100;
        totEl.textContent = money(row.subtotal_sin_iva);
      }
    } else if (field === "precio_unitario") {
      var p = parseNum(raw);
      row.precio_unitario = p != null ? p : raw;
      if (p != null && parseNum(row.cantidad) != null) {
        row.subtotal_sin_iva = Math.round(Number(row.cantidad) * p * 100) / 100;
        totEl.textContent = money(row.subtotal_sin_iva);
      }
    }
  }
  var descIn = el("input", {
    className: "miguitasCellInput miguitasDescInput",
    value: String(desc),
    oninput: function (ev) { bindItem("descripcion", ev.target.value); }
  });
  var cantIn = el("input", {
    className: "miguitasCellInput",
    value: cant == null ? "" : String(cant),
    oninput: function (ev) { bindItem("cantidad", ev.target.value); }
  });
  var puIn = el("input", {
    className: "miguitasCellInput",
    value: pu == null ? "" : String(pu),
    oninput: function (ev) { bindItem("precio_unitario", ev.target.value); }
  });
  return [
    el("td", { className: "miguitasDesc" }, [descIn]),
    el("td", { className: "num" }, [cantIn]),
    el("td", { className: "num" }, [puIn]),
    totEl
  ];
}
function blankHeaderCells() {
  return [
    el("td", { className: "chromeHeaderBlank", "aria-hidden": "true" }),
    el("td", { className: "chromeHeaderBlank", "aria-hidden": "true" }),
    el("td", { className: "chromeHeaderBlank", "aria-hidden": "true" }),
    el("td", { className: "chromeHeaderBlank", "aria-hidden": "true" }),
    el("td", { className: "chromeHeaderBlank", "aria-hidden": "true" }),
    el("td", { className: "chromeHeaderBlank", "aria-hidden": "true" }),
    el("td", { className: "chromeHeaderBlank", "aria-hidden": "true" })
  ];
}
function headerCells(refs) {
  return [
    el("td", { className: "miguitasHeadCell miguitasHeadCell--wide" }, [refs.proveedor_id]),
    el("td", { className: "miguitasHeadCell" }, [refs.tipo_comprobante_id]),
    el("td", { className: "miguitasHeadCell" }, [docField(refs.punto_venta)]),
    el("td", { className: "miguitasHeadCell" }, [docField(refs.numero)]),
    el("td", { className: "miguitasHeadCell" }, [refs.fecha_emision]),
    el("td", { className: "miguitasHeadCell" }, [refs.categoria_id]),
    el("td", { className: "miguitasHeadCell" }, [refs.centro_costo_id])
  ];
}
/** Lista Odoo-style: todo por línea; encabezado solo en la 1ª fila. */
function renderListaTable(comp, refs) {
  var items = (comp.draft && comp.draft.items) || [];
  if (!items.length) items = [null];
  var wrap = el("div", { className: "miguitasLineMount comprobanteTableMount" });
  var table = el("table", { className: "miguitasLineTable" });
  table.appendChild(el("thead", {}, [
    el("tr", {}, [
      el("th", { text: "Proveedor" }),
      el("th", { text: "Tipo" }),
      el("th", { text: "PV" }),
      el("th", { text: "Número" }),
      el("th", { text: "Fecha" }),
        el("th", {
          text: "Categoría" + (comp.categoria_source ? " (" + comp.categoria_source + ")" : "")
        }),
        el("th", {
          text: "Centro costo" + (comp.centro_source ? " (" + comp.centro_source + ")" : "")
        }),
        el("th", { text: "Descripción" }),
        el("th", { text: "Cant." }),
        el("th", { text: "P. unit." }),
        el("th", { text: "Total" }),
        el("th", { text: "Acciones" })
      ])
    ]));
    var tb = el("tbody", {});
    items.forEach(function (it, i) {
      var cells = (i === 0 ? headerCells(refs) : blankHeaderCells())
        .concat(lineCells(it, i, comp))
        .concat([accionesCell(comp, i)]);
      tb.appendChild(el("tr", {}, cells));
    });
    table.appendChild(tb);
    wrap.appendChild(table);
    return wrap;
}
function renderItems(items, comp) {
  var list = (items && items.length) ? items : [null];
  var wrap = el("div", { className: "miguitasItemsMount comprobanteTableMount" });
  var table = el("table", { className: "miguitasLineTable" });
  table.appendChild(el("thead", {}, [
    el("tr", {}, [
      el("th", { text: "Descripción" }),
      el("th", { text: "Cant." }),
      el("th", { text: "P. unit." }),
      el("th", { text: "Total" }),
      el("th", { text: "Acciones" })
    ])
  ]));
  var tb = el("tbody", {});
  list.forEach(function (it, i) {
    tb.appendChild(el("tr", {}, lineCells(it, i, comp || null).concat([
      accionesCell(comp, i)
    ])));
  });
  table.appendChild(tb);
  wrap.appendChild(table);
  return wrap;
}

/** Guarda edits de los refs visibles en payload/comp antes de destruir el DOM. */
/** keepRefs: leer los campos sin re-render después (autosave, import). */
function syncRefsToState(keepRefs) {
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

function syncViewModeButtons() {
  var mode = state.viewMode === "carrusel" ? "carrusel" : "lista";
  if ($("btnViewLista")) $("btnViewLista").classList.toggle("active", mode === "lista");
  if ($("btnViewCarrusel")) $("btnViewCarrusel").classList.toggle("active", mode === "carrusel");
}

function syncCarouselNav() {
  var nav = $("carouselNav");
  var n = visiblePreviewComps(state.comps).length;
  var carrusel = state.viewMode === "carrusel" && n > 0;
  nav.hidden = !carrusel;
  if (!carrusel) return;
  if (state.carouselIndex < 0) state.carouselIndex = 0;
  if (state.carouselIndex >= n) state.carouselIndex = n - 1;
  $("carouselNavLabel").textContent = (state.carouselIndex + 1) + " / " + n;
}

function buildCompRefs(comp, catalog) {
  var c = catalog;
  var p = comp.payload || {};
  var provOpts = (c.proveedores || []).map(function (x) {
    return {
      id: x.id,
      name: ((x.razon_social || "").trim() || "(sin nombre)") + " · " + (x.cuit || "s/CUIT"),
      vat: x.cuit || ""
    };
  });
  var tipoOpts = (c.tipos_comprobante || []).map(function (t) { return { value: t.id, label: t.nombre }; });
  var catOpts = (c.categorias || []).map(function (t) { return { value: t.id, label: t.nombre }; });
  var ccOpts = (c.centros_costo || []).map(function (t) { return { value: t.id, label: t.nombre }; });
  
  // Combobox para proveedor (tipo-para-filtrar)
  var provCombobox = combobox(provOpts, p.proveedor_id, "Buscar proveedor…");
  
  return {
    proveedor_id: provCombobox,
    tipo_comprobante_id: tipoSelect(comp, tipoOpts),
    categoria_id: select(
      catOpts,
      comp.categoria_id,
      "— automática (" + (comp.categoria_source || "memoria/fuzzy/ai") + ") —"
    ),
    centro_costo_id: select(
      ccOpts,
      comp.centro_costo_id,
      "— automática (" + (comp.centro_source || "memoria/historial") + ") —"
    ),
    punto_venta: docNumberInput(comp, "punto_venta", p.punto_venta || ""),
    numero: docNumberInput(comp, "numero", p.numero || ""),
    fecha_emision: el("input", { type: "date", value: p.fecha_emision || "" })
  };
}

function isDupMsg(m) {
  var s = String(m);
  return s.indexOf("Ya está en Miguitas") !== -1 || s.indexOf("Ya existe en Miguitas") !== -1;
}

/** Identidad del comprobante en Miguitas (mismos campos que el dedupe del server). */
function docKey(p) {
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
function importedOf(comp) {
  return comp.imported && comp.imported.key === docKey(comp.payload) ? comp.imported : null;
}

/** El dedupe del preview encuentra la factura recién creada: ese aviso sobra. */
function dropOwnDupWarning(comp) {
  var imp = importedOf(comp);
  if (imp && imp.createdNow) {
    comp.warnings = (comp.warnings || []).filter(function (m) { return !isDupMsg(m); });
  }
}

/** Cambió la identidad: soltar el aviso de duplicado viejo (el alta lo rechequea). */
function clearDuplicate(comp) {
  comp.duplicate = null;
  comp.warnings = (comp.warnings || []).filter(function (m) { return !isDupMsg(m); });
  comp.issues = (comp.issues || []).filter(function (m) { return !isDupMsg(m); });
  if (!comp.issues.length) comp.importable = true;
}

/**
 * Persiste PV/número en payload al tipear (no depende de blur + refs).
 * Limpia pill Duplicada y warnings de “ya existe”; el import/recalc re-dedupea.
 * No hace render(): reemplazaría el campo al que el usuario acaba de pasar.
 */
function docNumberInput(comp, field, value) {
  var inp = el("input", { value: value });
  inp._hint = el("div", { className: "fieldHint bad" });
  inp._hint.setAttribute("aria-live", "polite");
  function refreshHint() {
    var text = docNumberHint(field, inp.value);
    inp._hint.textContent = text;
    inp._hint.hidden = !text;
    inp.setAttribute("aria-invalid", text ? "true" : "false");
  }
  refreshHint();
  inp.addEventListener("input", function () {
    var p = comp.payload || (comp.payload = {});
    p[field] = String(inp.value || "");
    refreshHint();
    // Estado e Importar se actualizan mientras se tipea.
    if (comp.imported || comp.duplicate) clearDuplicate(comp);
    syncDocNumberIssues(comp);
    refreshCard(comp);
  });
  return inp;
}

/** Campo + leyenda debajo, como el N° de comprobante en Odoo. */
function docField(inp) {
  return el("div", { className: "miguitasDocField" }, [inp, inp._hint]);
}

/** Cambiar el tipo también cambia la identidad del comprobante. */
function tipoSelect(comp, opts) {
  var sel = select(opts, (comp.payload || {}).tipo_comprobante_id, "— elegir tipo —");
  sel.addEventListener("change", function () {
    var p = comp.payload || (comp.payload = {});
    p.tipo_comprobante_id = sel.value === "" ? null : Number(sel.value);
    if (comp.imported || comp.duplicate) clearDuplicate(comp);
    refreshCard(comp);
  });
  return sel;
}

function tipoLabelFor(comp, catalog) {
  var p = comp.payload || {};
  var label = "";
  (catalog.tipos_comprobante || []).forEach(function (t) {
    if (String(t.id) === String(p.tipo_comprobante_id)) label = t.nombre;
  });
  return label;
}

function statusPill(comp) {
  var imp = importedOf(comp);
  if (imp) {
    return el("span", {
      className: "miguitasPill " + (imp.createdNow ? "done" : "ok"),
      text: (imp.createdNow ? "✓ Importada · Miguitas #" : "En Miguitas #") + imp.id,
      title: imp.createdNow
        ? "Se creó con esta importación; no se vuelve a enviar"
        : "Ya estaba en Miguitas; no se vuelve a enviar"
    });
  }
  if (comp.excluded) {
    return el("span", { className: "miguitasPill skip", text: "Excluida" });
  }
  if (comp.duplicate) {
    var dupId = comp.duplicate.id != null ? " #" + comp.duplicate.id : "";
    return el("span", {
      className: "miguitasPill dup",
      text: "En Miguitas" + dupId,
      title: "Mismo proveedor + PV + número + tipo. Suele ser la que ya importaste, no otra distinta."
    });
  }
  return comp.importable
    ? el("span", { className: "miguitasPill ok", text: "Lista" })
    : el("span", { className: "miguitasPill bad", text: "Con errores" });
}

function matchMessages(comp) {
  var msgs = el("ul", { className: "miguitasMsgs" });
  var imp = importedOf(comp);
  if (imp && imp.createdNow) {
    msgs.appendChild(el("li", {
      className: "ok",
      text: "Ya quedó cargada en Miguitas: lo que edites acá no la modifica. " +
        "Para cargar otra, cambiá PV/Número y volvé a Importar."
    }));
  }
  // Dígitos de PV/Número: ya lo dice la leyenda bajo el campo.
  (comp.issues || []).filter(function (m) { return !isDocNumberIssue(m); }).forEach(function (m) { msgs.appendChild(el("li", { className: "issue", text: m })); });
  (comp.warnings || []).forEach(function (m) { msgs.appendChild(el("li", { className: "warn", text: m })); });
  return msgs;
}

function matchGrid(comp, refs) {
  var provHint = "";
  if (comp.proveedor_sugerido) {
    provHint = " (sugerido: " + ((comp.proveedor_sugerido.razon_social || "").trim()) +
      " " + Math.round(comp.proveedor_sugerido.score) + "% — confirmalo)";
  } else if (comp.proveedor_score != null) {
    provHint = " (match " + Math.round(comp.proveedor_score) + "%)";
  }
  return el("div", { className: "miguitasMatchGrid" }, [
    field("Proveedor" + provHint, refs.proveedor_id),
    field("Tipo de comprobante", refs.tipo_comprobante_id),
    field("Punto de venta", docField(refs.punto_venta)),
    field("Número", docField(refs.numero)),
    field("Fecha de emisión", refs.fecha_emision),
    field("Categoría de gasto" + (comp.categoria_source ? " (" + comp.categoria_source + ")" : ""), refs.categoria_id),
    field("Centro de costo", refs.centro_costo_id)
  ]);
}

var SAVE_LABELS = { saving: "Guardando…", synced: "Cambios guardados", error: "Error al guardar los cambios" };
function renderSummaryLine() {
  var label = SAVE_LABELS[state.saveStatus];
  $("summary").textContent = state.summaryText + (label ? " · " + label : "");
}

function updateProcessTotal() {
  var total = 0;
  var importedTotal = 0;
  var okN = 0;
  var inMiguitasN = 0;
  var visible = visiblePreviewComps(state.comps);
  visible.forEach(function (comp) {
    var imp = importedOf(comp);
    if (comp.excluded || imp) {
      if (imp || comp.duplicate) inMiguitasN += 1;
      if (imp && imp.createdNow) importedTotal += Number((comp.payload || {}).importe_total) || 0;
      return;
    }
    if (comp.duplicate) {
      inMiguitasN += 1;
      return; // ya en Miguitas: no contar como “listo” ni sumar al total a enviar
    }
    if (comp.importable) okN += 1;
    var tot = (comp.payload || {}).importe_total;
    if (tot != null) total += Number(tot) || 0;
  });
  // Con todo importado, «Total del proceso: $0,00» parecía un import fallido.
  var allDone = okN === 0 && total === 0 && importedTotal > 0;
  $("totalLabel").textContent = allDone ? "Total importado:" : "Total del proceso:";
  $("totalGeneral").textContent = "$" + money(allDone ? importedTotal : total);
  var bits = [visible.length + " comprobante(s)", okN + " listo(s) para importar"];
  if (inMiguitasN) bits.push(inMiguitasN + " ya en Miguitas");
  if (visible.some(function (c) { return c.excluded && !importedOf(c); })) {
    bits.push("excluidos no se envían");
  }
  state.summaryText = bits.join(" · ");
  renderSummaryLine();
  $("btnImport").disabled = okN === 0;
}
function amountPositive(v) {
  var n = Number(v);
  return Number.isFinite(n) && n > 0;
}

/** Pie de totales: oculta impuestos en $0; si neto≈total, solo muestra Total. */
function totalsFooter(comp) {
  var p = (comp && comp.payload) || {};
  var neto = Number(p.importe_neto);
  var total = Number(p.importe_total);
  var netoEqTotal =
    Number.isFinite(neto) && Number.isFinite(total) && Math.abs(neto - total) < 0.005;
  var rows = [];
  if (!netoEqTotal) {
    rows.push(el("tr", {}, [el("td", { text: "Neto" }), el("td", { text: "$" + money(p.importe_neto) })]));
  }
  if (amountPositive(p.importe_iva)) {
    rows.push(el("tr", {}, [el("td", { text: "IVA" }), el("td", { text: "$" + money(p.importe_iva) })]));
  }
  if (amountPositive(p.importe_percepciones)) {
    rows.push(el("tr", {}, [el("td", { text: "Percepciones" }), el("td", { text: "$" + money(p.importe_percepciones) })]));
  }
  if (amountPositive(p.importe_impuestos_internos)) {
    rows.push(el("tr", {}, [el("td", { text: "Imp. internos" }), el("td", { text: "$" + money(p.importe_impuestos_internos) })]));
  }
  rows.push(el("tr", { className: "totalsGrand" }, [
    el("td", { text: "Total" }),
    el("td", { text: "$" + money(p.importe_total) })
  ]));
  return el("div", { className: "comprobanteFooter" }, [
    el("table", { className: "comprobanteTotalsTable" }, [
      el("tbody", {}, rows)
    ])
  ]);
}

function toggleExclude(comp) {
  syncRefsToState();
  comp.excluded = !comp.excluded;
  render();
  autoSave.schedule();
}

/** Excluye el comprobante del envío (`only`); no borra líneas. */
function excludeBtn(comp) {
  return el("button", {
    type: "button",
    className: "secondary miguitasExcludeBtn" + (comp.excluded ? " is-excluded" : ""),
    text: comp.excluded ? "Incluir" : "No importar",
    title: comp.excluded
      ? "Volver a incluir este comprobante en el import"
      : "No enviar este comprobante a Miguitas",
    onclick: function () { toggleExclude(comp); }
  });
}

function deleteItem(comp, itemIdx) {
  if (!comp || !comp.draft || !Array.isArray(comp.draft.items)) return;
  if (itemIdx < 0 || itemIdx >= comp.draft.items.length) return;
  // En iframe FacturIA (sin allow-modals) confirm() falla en silencio.
  if (!embed && !confirmDeleteRow(itemIdx + 1)) return;
  syncRefsToState();
  comp.draft.items.splice(itemIdx, 1);
  comp.itemsDirty = true;
  // Última línea: sacar el comprobante de la lista (queda el siguiente).
  hideComprobanteIfNoItems(comp);
  render();
  autoSave.schedule();
  recalc({ silent: true }).catch(function () {});
}

/** Acciones = borrar ítem (misma semántica/look que Odoo `rowDeleteBtn`). */
function accionesCell(comp, itemIdx) {
  if (!comp || !comp.draft || !Array.isArray(comp.draft.items)) {
    return el("td", { className: "miguitasAcciones" });
  }
  if (itemIdx == null || !comp.draft.items[itemIdx]) {
    return el("td", { className: "miguitasAcciones" });
  }
  return el("td", { className: "miguitasAcciones" }, [
    createRowDeleteButton(function () { deleteItem(comp, itemIdx); })
  ]);
}

function cardStateClass(comp) {
  var imp = importedOf(comp);
  if (imp) return imp.createdNow ? " is-imported" : "";
  return comp.excluded ? " is-excluded" : "";
}

function cardActions(comp) {
  var btn = el("button", {
    type: "button",
    className: "secondary facturaArchivoBtn facturaArchivoBtn--pushRight",
    onclick: function () { openArchivo(comp.index); }
  });
  btn.innerHTML = '<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" fill="none"><path d="M7 3h7l5 5v13a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z" stroke="currentColor" stroke-width="1.6"/><path d="M14 3v5h5" stroke="currentColor" stroke-width="1.6"/></svg><span>Ver factura</span>';
  return el("div", { className: "comprobanteCardHeaderActions" }, [
    statusPill(comp),
    importedOf(comp) ? null : excludeBtn(comp),
    btn
  ]);
}

function cardTitle(comp) {
  var d = comp.draft || {};
  var p = comp.payload || {};
  var nro = p.numero || d.numero_raw || "";
  var name = d.proveedor_nombre || "(sin proveedor)";
  return "#" + (comp.index + 1) + " · " + name + (nro ? " · " + nro : "");
}

/**
 * Al elegir proveedor: limpia el error stale al toque y recalcula
 * (dedupe / importable). Antes quedaba «Falta el proveedor» hasta Recalcular.
 */
function wireProveedorCombobox(comp, refs) {
  if (!(refs.proveedor_id && refs.proveedor_id._input)) return;
  attachCombobox(refs.proveedor_id, function (newVal) {
    var p = comp.payload || (comp.payload = {});
    p.proveedor_id = newVal === "" ? null : Number(newVal);
    refs.proveedor_id._value = newVal;
    clearDuplicate(comp);
    comp.issues = (comp.issues || []).filter(function (m) {
      var s = String(m).toLowerCase();
      return String(m) !== "Falta el proveedor (sin match en Miguitas)."
        && s.indexOf("sin match") === -1;
    });
    comp.importable = !(comp.issues && comp.issues.length);
    updateProcessTotal();
    render();
    autoSave.schedule();
    recalc({ silent: true }).catch(function () {});
  });
}

/** Lista: como Odoo — tabla por líneas; encabezado solo en la 1ª fila. */
function renderListaCard(comp, catalog) {
  var refs = buildCompRefs(comp, catalog);
  comp.refs = refs;

  wireProveedorCombobox(comp, refs);

  return el("section", {
    className: "comprobanteCard" + cardStateClass(comp),
    dataset: { comp: String(comp.index) }
  }, [
    el("header", { className: "comprobanteCardHeader" }, [
      el("div", { className: "comprobanteCardHeaderMain" }, [
        el("h3", { className: "comprobanteCardTitle", text: cardTitle(comp) })
      ]),
      cardActions(comp)
    ]),
    matchMessages(comp),
    renderListaTable(comp, refs),
    totalsFooter(comp)
  ]);
}

/**
 * Actualiza estado, avisos y encabezado de la tarjeta sin tocar los campos
 * (no se pierde el foco). Solo reemplaza lo que cambió, para no comerse un click.
 */
function refreshCard(comp) {
  updateProcessTotal();
  var card = $("cards").querySelector('[data-comp="' + comp.index + '"]');
  if (!card) return;
  function swap(selector, next) {
    var cur = card.querySelector(selector);
    if (cur && !cur.isEqualNode(next)) cur.replaceWith(next);
  }
  card.classList.remove("is-imported", "is-excluded");
  var stateClass = cardStateClass(comp).trim();
  if (stateClass) card.classList.add(stateClass);
  card.querySelector(".comprobanteCardTitle").textContent = cardTitle(comp);
  swap(".comprobanteCardHeaderActions", cardActions(comp));
  swap(".miguitasMsgs", matchMessages(comp));
  swap(".facturaAfipHeader", facturaHeader(comp, state.catalog || {}));
}

function facturaHeader(comp, catalog) {
  var p = comp.payload || {};
  var d = comp.draft || {};
  var tipoLabel = tipoLabelFor(comp, catalog);
  var letter = letterFromTipo(tipoLabel, d.tipo_raw);
  return el("div", { className: "facturaAfipHeader" }, [
    el("div", { className: "facturaEmisor" }, [
      el("div", { className: "facturaEmisorName", text: d.proveedor_nombre || "(sin proveedor)" }),
      el("div", { className: "facturaEmisorMeta", text: "CUIT " + (d.cuit || "—") }),
      el("div", { className: "facturaEmisorMeta", text: "Comprobante #" + (comp.index + 1) })
    ]),
    el("div", { className: "facturaLetterCol" }, [
      el("div", { className: "facturaLetterBox" }, [
        el("div", { className: "facturaLetter", text: letter }),
        el("div", { className: "facturaLetterCode", text: "COD. " + afipCode(letter) })
      ]),
      el("div", { className: "facturaOriginal", text: "ORIGINAL" })
    ]),
    el("div", { className: "facturaRightMeta" }, [
      el("div", { className: "facturaDocTitle", text: (tipoLabel || d.tipo_raw || "COMPROBANTE").toUpperCase() }),
      el("div", { className: "facturaEmisorMeta", text: "Punto de venta: " + (p.punto_venta || "—") }),
      el("div", { className: "facturaEmisorMeta", text: "Comp. Nro: " + (p.numero || d.numero_raw || "—") }),
      el("div", { className: "facturaEmisorMeta", text: "Fecha: " + (p.fecha_emision || "—") })
    ])
  ]);
}

/** Carrusel: un comprobante con chrome AFIP. */
function renderCarruselCard(comp, catalog) {
  var d = comp.draft || {};
  var refs = buildCompRefs(comp, catalog);
  comp.refs = refs;

  wireProveedorCombobox(comp, refs);

  var header = facturaHeader(comp, catalog);
  return el("div", { className: "comprobantesStack comprobantesStack--carrusel" }, [
    el("section", {
      className: "comprobanteCard comprobanteCard--factura facturaPaper" + cardStateClass(comp),
      dataset: { comp: String(comp.index) }
    }, [
      el("div", { className: "comprobanteCardHeader" }, [
        el("div", { className: "comprobanteCardHeaderMain" }, [
          el("div", { className: "comprobanteCardTitle", text: cardTitle(comp) })
        ]),
        cardActions(comp)
      ]),
      header,
      matchGrid(comp, refs),
      matchMessages(comp),
      renderItems(d.items, comp),
      totalsFooter(comp)
    ])
  ]);
}

function setViewMode(mode) {
  syncRefsToState();
  state.viewMode = persistViewMode(mode);
  render();
}

function shiftCarousel(delta) {
  var visible = visiblePreviewComps(state.comps);
  if (state.viewMode !== "carrusel" || !visible.length) return;
  syncRefsToState();
  var n = visible.length;
  state.carouselIndex = (state.carouselIndex + delta + n) % n;
  render();
}

function render() {
  syncRefsToState();
  syncViewModeButtons();
  var box = $("cards");
  box.textContent = "";
  var visible = visiblePreviewComps(state.comps);
  if (!visible.length) {
    box.appendChild(el("div", {
      className: "miguitasEmpty",
      text: state.comps.length ? "No quedan comprobantes en el preview." : "Sin comprobantes todavía."
    }));
    $("totalGeneral").textContent = "$0,00";
    $("btnRecalc").disabled = !state.comps.length;
    $("btnImport").disabled = true;
    syncCarouselNav();
    return;
  }
  var catalog = state.catalog || { proveedores: [], tipos_comprobante: [], categorias: [], centros_costo: [] };

  var mode = state.viewMode === "carrusel" ? "carrusel" : "lista";
  if (mode === "carrusel") {
    if (state.carouselIndex < 0) state.carouselIndex = 0;
    if (state.carouselIndex >= visible.length) state.carouselIndex = visible.length - 1;
    box.appendChild(renderCarruselCard(visible[state.carouselIndex], catalog));
  } else {
    var stack = el("div", { className: "comprobantesStack" });
    visible.forEach(function (comp) {
      stack.appendChild(renderListaCard(comp, catalog));
    });
    box.appendChild(stack);
  }

  $("btnRecalc").disabled = false;
  updateProcessTotal();
  syncCarouselNav();
}

function overrides() {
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
    return o;
  });
}

function applyComps(list, keepFlags) {
  var prevExcluded = {};
  var prevDirty = {};
  var prevImported = {};
  var prevComps = state.comps;
  if (keepFlags) {
    state.comps.forEach(function (c) {
      if (c.excluded) prevExcluded[c.index] = true;
      if (c.itemsDirty) prevDirty[c.index] = true;
      if (c.imported) prevImported[c.index] = c.imported;
    });
  }
  state.comps = (list || []).map(function (c) {
    if (prevExcluded[c.index]) c.excluded = true;
    if (prevDirty[c.index]) c.itemsDirty = true;
    if (prevImported[c.index]) {
      c.imported = prevImported[c.index];
      dropOwnDupWarning(c);
    }
    return c;
  });
  if (keepFlags) preserveRemovedFromPreview(prevComps, state.comps);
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
    state.comps.forEach(function (c) { restoreSaved(c); dropOwnDupWarning(c); });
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
