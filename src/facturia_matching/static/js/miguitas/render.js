/** @module miguitas/render — tarjetas Lista / Carrusel, totales y edición en pantalla. */
import { openArchivoViewer } from "../comprobanteView/archivoViewer.js";
import { persistViewMode } from "../core/state.js";
import { confirmDeleteRow, createRowDeleteButton } from "../preview/rowDelete.js";
import { $, afipCode, el, field, letterFromTipo, money, select } from "./dom.js";
import { docNumberHint, isDocNumberIssue, syncDocNumberIssues } from "./draftSave.js";
import { applyIvaRows, expectedIva, ivaRows, parseImporte, percentOf, shiftNeto, totalDifference } from "./iva.js";
import { hideComprobanteIfNoItems, visiblePreviewComps } from "./previewRemove.js";
import { attachCombobox, combobox } from "./providerCombobox.js";
import { clearDuplicate, embed, importedOf, state, syncRefsToState } from "./state.js";

/** Lo que una edición dispara fuera de la pantalla. Lo conecta app.js (evita el ciclo). */
var actions = { scheduleSave: function () {}, recalc: function () { return Promise.resolve(); } };

export function connectActions(handlers) {
  Object.assign(actions, handlers);
}

var SAVE_LABELS = { saving: "Guardando…", synced: "Cambios guardados", error: "Error al guardar los cambios" };

async function openArchivo(compIdx) {
  state.processNumber = String($("proceso").value || state.processNumber || "").trim();
  state.empresa = String($("empresa").value || "").trim();
  await openArchivoViewer(state, compIdx, "");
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
    var before = Number(lineTotal(row)) || 0;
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
    if (shiftNeto(comp, (Number(lineTotal(row)) || 0) - before, (state.catalog || {}).alicuotas_iva)) {
      refreshCard(comp);
      refreshFooter(comp);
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

export function syncViewModeButtons() {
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

export function renderSummaryLine() {
  var label = SAVE_LABELS[state.saveStatus];
  $("summary").textContent = state.summaryText + (label ? " · " + label : "");
}

export function updateProcessTotal() {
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

/** Desplegable con las alícuotas de Miguitas. No se repiten, y Exento / No gravado van de a una. */
function alicuotaSelect(row, rows, alicuotas, onChange) {
  var sel = select(alicuotas.map(function (a) {
    return { value: a.id, label: a.descripcion || a.porcentaje + "%" };
  }), row.alicuota_iva_id, row.alicuota_iva_id == null ? "— elegir —" : null);
  Array.prototype.forEach.call(sel.options, function (o) {
    o.disabled = o.value !== "" && rows.some(function (r) {
      return r !== row && r.alicuota_iva_id != null && (String(r.alicuota_iva_id) === o.value ||
        (percentOf(r.alicuota_iva_id, alicuotas) === 0 && percentOf(o.value, alicuotas) === 0));
    });
  });
  sel.className = "miguitasIvaSelect";
  sel.setAttribute("aria-label", "Alícuota de IVA");
  sel.addEventListener("change", function () { onChange(sel.value === "" ? null : Number(sel.value)); });
  return sel;
}

/** Pie: Neto, una fila por alícuota con su monto de IVA a mano y Total. */
function totalsFooter(comp) {
  var p = (comp && comp.payload) || {};
  var alicuotas = (state.catalog || {}).alicuotas_iva || [];
  var rows = ivaRows(comp);
  var totalTd = el("td", {});
  var hintTd = el("td", { colSpan: 2 });
  hintTd.setAttribute("aria-live", "polite");
  var hintTr = el("tr", { className: "miguitasTotalDiff" }, [hintTd]);

  function paint() {
    totalTd.textContent = "$" + money(p.importe_total);
    var hints = [];
    var expected = expectedIva(comp, alicuotas);
    if (expected != null) {
      hints.push("El " + percentOf(rows[0].alicuota_iva_id, alicuotas).toLocaleString("es-AR") + "% del neto es $" + money(expected) + ".");
    }
    var diff = totalDifference(comp);
    if (diff) hints.push("La factura dice $" + money(comp.importe_total_factura) + ": hay $" + money(Math.abs(diff)) + (diff > 0 ? " de más." : " de menos."));
    hintTr.hidden = !hints.length;
    hintTd.textContent = hints.join(" ");
  }
  /** rebuild: cambió la cantidad de filas o las opciones; si no, no se toca el campo con foco. */
  function changed(rebuild, focusSelector) {
    applyIvaRows(comp, rows, alicuotas);
    refreshCard(comp);
    if (rebuild) refreshFooter(comp, focusSelector);
    else paint();
    actions.scheduleSave();
  }

  var ivaTrs = rows.map(function (row, i) {
    var exempt = percentOf(row.alicuota_iva_id, alicuotas) === 0;
    var monto = el("input", {
      className: "miguitasIvaMonto",
      value: row.importe_iva == null ? "" : money(row.importe_iva),
      inputMode: "decimal",
      disabled: exempt,
      title: exempt ? "Exento y No gravado no llevan IVA" : "Monto de IVA según la factura"
    });
    monto.setAttribute("aria-label", "Monto de IVA");
    monto.addEventListener("input", function () {
      row.importe_iva = parseImporte(monto.value);
      monto.setAttribute("aria-invalid", row.importe_iva > 0 ? "false" : "true");
      changed(false);
    });
    monto.addEventListener("blur", function () {
      if (row.importe_iva != null) monto.value = money(row.importe_iva);
    });
    var controls = [
      el("span", { text: "IVA" }),
      alicuotaSelect(row, rows, alicuotas, function (id) {
        // Al salir de Exento no queda un $0 escrito: falta el monto real.
        if (exempt) row.importe_iva = null;
        row.alicuota_iva_id = id;
        // El monto no se recalcula: lo escribe el operador, que ya queda parado ahí.
        changed(true, 'tr[data-iva="' + i + '"] ' + (percentOf(id, alicuotas) ? "input" : "select"));
      })
    ];
    if (rows.length > 1) {
      var del = el("button", {
        type: "button", className: "secondary miguitasIvaDel", text: "×", title: "Quitar esta alícuota",
        onclick: function () { rows.splice(i, 1); changed(true, ".miguitasIvaSelect"); }
      });
      del.setAttribute("aria-label", "Quitar esta alícuota");
      controls.push(del);
    }
    return el("tr", { dataset: { iva: String(i) } }, [
      el("td", {}, [el("div", { className: "miguitasIvaRow" }, controls)]),
      el("td", {}, [el("div", { className: "miguitasIvaRow miguitasIvaRow--monto" }, [el("span", { text: "$" }), monto])])
    ]);
  });

  var body = [el("tr", {}, [el("td", { text: "Neto" }), el("td", { text: "$" + money(p.importe_neto) })])].concat(ivaTrs);
  if (rows.length < alicuotas.length) {
    body.push(el("tr", {}, [el("td", { colSpan: 2, className: "miguitasIvaAddCell" }, [el("button", {
      type: "button", className: "secondary miguitasIvaAdd", text: "+ Agregar alícuota",
      onclick: function () {
        rows.push({ alicuota_iva_id: null, importe_neto: null, importe_iva: null });
        changed(true, 'tr[data-iva="' + (rows.length - 1) + '"] select');
      }
    })])]));
  }
  if (amountPositive(p.importe_percepciones)) {
    body.push(el("tr", {}, [el("td", { text: "Percepciones" }), el("td", { text: "$" + money(p.importe_percepciones) })]));
  }
  if (amountPositive(p.importe_impuestos_internos)) {
    body.push(el("tr", {}, [el("td", { text: "Imp. internos" }), el("td", { text: "$" + money(p.importe_impuestos_internos) })]));
  }
  body.push(el("tr", { className: "totalsGrand" }, [el("td", { text: "Total" }), totalTd]), hintTr);
  paint();
  return el("div", { className: "comprobanteFooter" }, [
    el("table", { className: "comprobanteTotalsTable miguitasTotals" }, [el("tbody", {}, body)])
  ]);
}

/** Rearma solo el pie de la tarjeta; el resto (y su foco) queda igual. */
function refreshFooter(comp, focusSelector) {
  var cur = $("cards").querySelector('[data-comp="' + comp.index + '"] .comprobanteFooter');
  if (!cur) return;
  var next = totalsFooter(comp);
  cur.replaceWith(next);
  var target = focusSelector && next.querySelector(focusSelector);
  if (target) target.focus();
  if (target && target.select) target.select();
}

function toggleExclude(comp) {
  syncRefsToState();
  comp.excluded = !comp.excluded;
  render();
  actions.scheduleSave();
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
  shiftNeto(comp, -(Number(lineTotal(comp.draft.items[itemIdx])) || 0), (state.catalog || {}).alicuotas_iva);
  comp.draft.items.splice(itemIdx, 1);
  comp.itemsDirty = true;
  // Última línea: sacar el comprobante de la lista (queda el siguiente).
  hideComprobanteIfNoItems(comp);
  render();
  actions.scheduleSave();
  actions.recalc({ silent: true }).catch(function () {});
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
    actions.scheduleSave();
    actions.recalc({ silent: true }).catch(function () {});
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

export function setViewMode(mode) {
  syncRefsToState();
  state.viewMode = persistViewMode(mode);
  render();
}

export function shiftCarousel(delta) {
  var visible = visiblePreviewComps(state.comps);
  if (state.viewMode !== "carrusel" || !visible.length) return;
  syncRefsToState();
  var n = visible.length;
  state.carouselIndex = (state.carouselIndex + delta + n) % n;
  render();
}

export function render() {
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
