/** @module miguitas/dom — helpers de DOM y formato, sin estado. */
export var $ = function (id) { return document.getElementById(id); };

export function el(tag, props, children) {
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

export function money(v) {
  if (v == null || v === "") return "—";
  return Number(v).toLocaleString("es-AR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export function letterFromTipo(tipoNombre, tipoRaw) {
  var s = String(tipoNombre || tipoRaw || "").toUpperCase();
  var m = s.match(/\b([ABCEM])\b/);
  return m ? m[1] : "—";
}

export function afipCode(letter) {
  return ({ A: "01", B: "06", C: "11", E: "19", M: "51" })[letter] || "—";
}

export function select(opts, value, none) {
  var s = el("select", {});
  if (none) s.appendChild(el("option", { value: "", text: none }));
  opts.forEach(function (o) {
    s.appendChild(el("option", { value: String(o.value), text: o.label }));
  });
  s.value = value == null || value === "" ? "" : String(value);
  return s;
}

export function field(label, control) {
  return el("label", {}, [el("span", { text: label }), control]);
}
