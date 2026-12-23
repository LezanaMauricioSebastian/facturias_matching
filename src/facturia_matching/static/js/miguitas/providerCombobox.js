/** @module miguitas/providerCombobox — combobox de proveedor (filtro por tokens + CUIT). */
import {
  closeOpenCombobox,
  dismissCombobox,
  getOpenCombobox,
  installComboboxGlobalListeners,
  openComboboxList,
  setOpenCombobox,
} from "../combobox/dropdown.js";
import { el } from "./dom.js";

/** Combobox: input + lista filtrable (patrón Odoo para Miguitas proveedor). */
/** Texto del input: nombre de la opción (sin el «(id)» que agrega optionLabel). */
function comboName(opts, value) {
  var v = String(value == null ? "" : value);
  var found = opts.find(function (o) { return String(o.id) === v; });
  return found ? found.name : "";
}

/** Combobox de proveedor (filtro por tokens + CUIT). Reusa js/combobox/dropdown.js. */
export function combobox(opts, value, placeholder) {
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

export function attachCombobox(wrapper, onSelect) {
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
