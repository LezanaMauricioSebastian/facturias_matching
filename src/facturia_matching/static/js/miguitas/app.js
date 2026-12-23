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
import { escapeAttr } from "../utils/html.js";
import { filterOptions, optionLabel, optionValue } from "../utils/options.js";


var qs = new URLSearchParams(location.search);
var $ = function (id) { return document.getElementById(id); };
var state = {
  catalog: null,
  comps: [],
  processNumber: "",
  empresa: "",
  viewMode: loadViewMode(),
  carouselIndex: 0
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
function combobox(opts, value, placeholder) {
  var wrapper = el("div", { className: "combobox" });
  var display = "";
  if (value != null && value !== "") {
    var found = opts.find(function (o) { return String(o.value) === String(value); });
    display = found ? found.label : "";
  }
  var input = el("input", {
    type: "text",
    className: "combobox-input",
    autocomplete: "off",
    spellcheck: false,
    placeholder: placeholder || "Buscar…",
    value: display
  });
  var listEl = el("div", { className: "combobox-list", role: "listbox", hidden: true });
  wrapper.appendChild(input);
  wrapper.appendChild(listEl);
  wrapper._opts = opts;
  wrapper._value = value;
  wrapper._input = input;
  wrapper._listEl = listEl;
  return wrapper;
}

/** Adjunta handlers al combobox para filtrar por texto (tipo-para-filtrar). */
function attachCombobox(wrapper, onSelect) {
  var input = wrapper._input;
  var listEl = wrapper._listEl;
  var opts = wrapper._opts;
  
  function renderList(query) {
    var rawOpts = opts.map(function (o) {
      return { id: o.value, name: o.label, vat: o.cuit || "" };
    });
    var filtered = filterOptions(rawOpts, query, 50);
    if (!filtered.length) {
      listEl.innerHTML = '<div class="combobox-empty">Sin resultados</div>';
    } else {
      var parts = [];
      filtered.forEach(function (o) {
        var ov = optionValue(o);
        var lab = optionLabel(o);
        var sel = ov === String(wrapper._value) ? " combobox-item-selected" : "";
        parts.push(
          '<button type="button" class="combobox-item' + sel + '" data-value="' + 
          escapeAttr(ov) + '">' + escapeAttr(lab) + '</button>'
        );
      });
      listEl.innerHTML = parts.join("");
    }
  }
  
  function openList() {
    var query = input.value || "";
    renderList(query);
    listEl.hidden = false;
    wrapper.classList.add("combobox-open");
    positionList();
  }
  
  function closeList(revert) {
    listEl.hidden = true;
    wrapper.classList.remove("combobox-open");
    if (revert) {
      var currentVal = wrapper._value;
      if (currentVal != null && currentVal !== "") {
        var found = opts.find(function (o) { return String(o.value) === String(currentVal); });
        input.value = found ? found.label : "";
      } else {
        input.value = "";
      }
    }
  }
  
  function positionList() {
    var rect = input.getBoundingClientRect();
    listEl.style.position = "fixed";
    listEl.style.left = rect.left + "px";
    listEl.style.width = rect.width + "px";
    listEl.style.maxHeight = "220px";
    listEl.style.top = (rect.bottom + 4) + "px";
  }
  
  input.addEventListener("focus", function () {
    openList();
  });
  
  input.addEventListener("input", function () {
    if (!wrapper.classList.contains("combobox-open")) {
      openList();
    } else {
      renderList(input.value || "");
    }
  });
  
  input.addEventListener("keydown", function (e) {
    if (e.key === "Escape") {
      closeList(true);
      input.blur();
    } else if (e.key === "Enter") {
      e.preventDefault();
      var first = listEl.querySelector(".combobox-item");
      if (first && !listEl.hidden) first.click();
    }
  });
  
  input.addEventListener("blur", function () {
    setTimeout(function () {
      closeList(true);
    }, 150);
  });
  
  listEl.addEventListener("mousedown", function (e) {
    e.preventDefault();
  });
  
  listEl.addEventListener("click", function (e) {
    var btn = e.target.closest(".combobox-item");
    if (!btn) return;
    var val = btn.getAttribute("data-value") || "";
    wrapper._value = val;
    var found = opts.find(function (o) { return String(o.value) === val; });
    input.value = found ? found.label : val;
    closeList(false);
    if (onSelect) onSelect(val);
  });
  
  // Ajustar posición al scroll / resize
  window.addEventListener("scroll", function () {
    if (!listEl.hidden) positionList();
  }, true);
  
  window.addEventListener("resize", function () {
    if (!listEl.hidden) positionList();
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
    onchange: function (ev) { bindItem("cantidad", ev.target.value); }
  });
  var puIn = el("input", {
    className: "miguitasCellInput",
    value: pu == null ? "" : String(pu),
    onchange: function (ev) { bindItem("precio_unitario", ev.target.value); }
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
    el("td", { className: "miguitasHeadCell" }, [refs.punto_venta]),
    el("td", { className: "miguitasHeadCell" }, [refs.numero]),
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
function syncRefsToState() {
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
    delete comp.refs;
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
      value: x.id, 
      label: ((x.razon_social || "").trim() || "(sin nombre)") + " · " + (x.cuit || "s/CUIT"),
      cuit: x.cuit
    };
  });
  var tipoOpts = (c.tipos_comprobante || []).map(function (t) { return { value: t.id, label: t.nombre }; });
  var catOpts = (c.categorias || []).map(function (t) { return { value: t.id, label: t.nombre }; });
  var ccOpts = (c.centros_costo || []).map(function (t) { return { value: t.id, label: t.nombre }; });
  
  // Combobox para proveedor (tipo-para-filtrar)
  var provCombobox = combobox(provOpts, p.proveedor_id, "Buscar proveedor…");
  
  return {
    proveedor_id: provCombobox,
    tipo_comprobante_id: select(tipoOpts, p.tipo_comprobante_id, "— elegir tipo —"),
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

/**
 * Persiste PV/número en payload al tipear (no depende de blur + refs).
 * Limpia pill Duplicada y warnings de “ya existe”; el import/recalc re-dedupea.
 */
function docNumberInput(comp, field, value) {
  var inp = el("input", { value: value });
  function writePayload() {
    var p = comp.payload || (comp.payload = {});
    p[field] = String(inp.value || "");
  }
  function isDupMsg(m) {
    var s = String(m);
    return s.indexOf("Ya está en Miguitas") !== -1 || s.indexOf("Ya existe en Miguitas") !== -1;
  }
  function clearDuplicateUi() {
    if (!comp.duplicate && !(comp.warnings || []).some(isDupMsg) && !(comp.issues || []).some(isDupMsg)) {
      return;
    }
    comp.duplicate = null;
    comp.warnings = (comp.warnings || []).filter(function (m) { return !isDupMsg(m); });
    comp.issues = (comp.issues || []).filter(function (m) { return !isDupMsg(m); });
    if (!(comp.issues && comp.issues.length)) comp.importable = true;
    updateProcessTotal();
    render(); // una vez al blur/change — no en cada tecla (perdería el foco)
  }
  inp.addEventListener("input", writePayload);
  inp.addEventListener("change", function () {
    writePayload();
    clearDuplicateUi();
  });
  return inp;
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
  if (comp.importedFacturaId) {
    return el("span", {
      className: "miguitasPill ok",
      text: "En Miguitas #" + comp.importedFacturaId,
      title: "Ya se creó / ya estaba en Miguitas; no se vuelve a enviar"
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
  (comp.issues || []).forEach(function (m) { msgs.appendChild(el("li", { className: "issue", text: m })); });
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
    field("Punto de venta", refs.punto_venta),
    field("Número", refs.numero),
    field("Fecha de emisión", refs.fecha_emision),
    field("Categoría de gasto" + (comp.categoria_source ? " (" + comp.categoria_source + ")" : ""), refs.categoria_id),
    field("Centro de costo", refs.centro_costo_id)
  ]);
}

function updateProcessTotal() {
  var total = 0;
  var okN = 0;
  var inMiguitasN = 0;
  var visible = visiblePreviewComps(state.comps);
  visible.forEach(function (comp) {
    if (comp.excluded || comp.importedFacturaId) {
      if (comp.importedFacturaId || comp.duplicate) inMiguitasN += 1;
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
  $("totalGeneral").textContent = "$" + money(total);
  var bits = [visible.length + " comprobante(s)", okN + " listo(s) para importar"];
  if (inMiguitasN) bits.push(inMiguitasN + " ya en Miguitas");
  if (visible.some(function (c) { return c.excluded && !c.importedFacturaId; })) {
    bits.push("excluidos no se envían");
  }
  $("summary").textContent = bits.join(" · ");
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

function cardActions(comp) {
  var btn = el("button", {
    type: "button",
    className: "secondary facturaArchivoBtn facturaArchivoBtn--pushRight",
    onclick: function () { openArchivo(comp.index); }
  });
  btn.innerHTML = '<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" fill="none"><path d="M7 3h7l5 5v13a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z" stroke="currentColor" stroke-width="1.6"/><path d="M14 3v5h5" stroke="currentColor" stroke-width="1.6"/></svg><span>Ver factura</span>';
  return el("div", { className: "comprobanteCardHeaderActions" }, [
    statusPill(comp),
    excludeBtn(comp),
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
    comp.issues = (comp.issues || []).filter(function (m) {
      var s = String(m).toLowerCase();
      return String(m) !== "Falta el proveedor (sin match en Miguitas)."
        && s.indexOf("sin match") === -1;
    });
    comp.importable = !(comp.issues && comp.issues.length);
    updateProcessTotal();
    render();
    recalc({ silent: true }).catch(function () {});
  });
}

/** Lista: como Odoo — tabla por líneas; encabezado solo en la 1ª fila. */
function renderListaCard(comp, catalog) {
  var refs = buildCompRefs(comp, catalog);
  comp.refs = refs;

  wireProveedorCombobox(comp, refs);

  return el("section", {
    className: "comprobanteCard" + (comp.excluded ? " is-excluded" : ""),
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

/** Carrusel: un comprobante con chrome AFIP. */
function renderCarruselCard(comp, catalog) {
  var p = comp.payload || {};
  var d = comp.draft || {};
  var tipoLabel = tipoLabelFor(comp, catalog);
  var letter = letterFromTipo(tipoLabel, d.tipo_raw);
  var refs = buildCompRefs(comp, catalog);
  comp.refs = refs;
  
  wireProveedorCombobox(comp, refs);

  var header = el("div", { className: "facturaAfipHeader" }, [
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
  return el("div", { className: "comprobantesStack comprobantesStack--carrusel" }, [
    el("section", {
      className: "comprobanteCard comprobanteCard--factura facturaPaper" + (comp.excluded ? " is-excluded" : ""),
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
  syncRefsToState();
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
      if (c.importedFacturaId != null) prevImported[c.index] = c.importedFacturaId;
    });
  }
  state.comps = (list || []).map(function (c) {
    if (prevExcluded[c.index]) c.excluded = true;
    if (prevDirty[c.index]) c.itemsDirty = true;
    if (prevImported[c.index] != null) {
      c.importedFacturaId = prevImported[c.index];
      c.excluded = true;
    }
    return c;
  });
  if (keepFlags) preserveRemovedFromPreview(prevComps, state.comps);
}

async function load() {
  closeArchivo();
  status("Cargando…");
  try {
    var q = new URLSearchParams();
    if ($("empresa").value) q.set("empresa", $("empresa").value);
    var data = await api("/api/miguitas/proceso/" + Number($("proceso").value) + (q.toString() ? "?" + q : ""));
    state.catalog = data.catalog;
    applyComps(data.comprobantes || [], false);
    state.processNumber = String(data.process_number || $("proceso").value);
    state.empresa = String($("empresa").value || "").trim();
    state.carouselIndex = 0;
    render();
    status(state.comps.length + " comprobante(s) en el proceso " + data.process_number);
  } catch (e) {
    status(e.message, true);
  }
}

async function recalc(opts) {
  opts = opts || {};
  if (!opts.silent) status("Recalculando matching…");
  try {
    var b = bodyBase();
    b.comprobantes = overrides();
    var data = await api("/api/miguitas/proceso/" + b.process_number + "/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(b)
    });
    state.catalog = data.catalog;
    applyComps(data.comprobantes || [], true);
    if (typeof opts.after === "function") opts.after();
    render();
    if (!opts.silent) status("Preview actualizado");
    return data;
  } catch (e) {
    status(e.message, true);
    throw e;
  }
}

async function doImport() {
  var toSend = visiblePreviewComps(state.comps).filter(function (x) {
    return x.importable && !x.excluded && !x.importedFacturaId && !x.duplicate;
  });
  var n = toSend.length;
  if (!n) {
    status("No hay comprobantes para importar (todos excluidos, ya en Miguitas o con errores).", true);
    return;
  }
  // En iframe FacturIA (sin allow-modals) confirm() falla en silencio y el click “no hace nada”.
  if (!embed && !window.confirm("Se crearán " + n + " factura(s) en Miguitas. ¿Confirmás?")) return;
  $("btnImport").disabled = true;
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
    var inMiguitasByIndex = {};
    created.forEach(function (c) {
      if (c.factura_id != null) inMiguitasByIndex[c.index] = c.factura_id;
    });
    dupes.forEach(function (d) {
      if (d.factura_id != null && inMiguitasByIndex[d.index] == null) {
        inMiguitasByIndex[d.index] = d.factura_id;
      }
    });
    var msg = created.length + " creada(s), " +
      dupes.length + " ya en Miguitas, " +
      (res.errors || []).length + " con error";
    if (dupes.length) {
      msg += " · #" + dupes.map(function (d) { return d.factura_id; }).filter(Boolean).join(", #");
    }
    if ((res.errors || []).length) {
      msg += ": " + res.errors.map(function (e) { return "#" + (e.index + 1) + " " + e.error; }).join(" | ");
    }
    // No hacer load(): tiraba los PV/número editados y re-marcaba como “otra” la que acabamos de crear.
    if (created.length || dupes.length) {
      try {
        await recalc({
          silent: true,
          after: function () {
            state.comps.forEach(function (c) {
              if (inMiguitasByIndex[c.index] != null) {
                c.importedFacturaId = inMiguitasByIndex[c.index];
                c.excluded = true;
              }
            });
          }
        });
      } catch (e) { /* status ya set por recalc */ }
    }
    status(msg, (res.errors || []).length > 0 || created.length === 0);
    updateProcessTotal();
  } catch (e) {
    status(e.message, true);
    updateProcessTotal();
  }
}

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

syncViewModeButtons();
if ($("proceso").value) load();
