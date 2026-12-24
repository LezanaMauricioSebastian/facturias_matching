/** @module miguitas/api — llamadas HTTP de Miguitas. */
import { $ } from "./dom.js";

export function bodyBase() {
  return {
    process_number: Number($("proceso").value),
    empresa: $("empresa").value || null
  };
}

export async function api(path, opts) {
  var r = await fetch(path, opts);
  var data = await r.json().catch(function () { return {}; });
  if (!r.ok) {
    var detail = data.detail;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail || data));
  }
  return data;
}
