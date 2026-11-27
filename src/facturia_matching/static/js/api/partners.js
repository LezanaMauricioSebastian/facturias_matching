import { buildApiQuery, apiOdooQueryParams, currentEmpresa, filterOptions } from "../utils/index.js";

/** Búsqueda live de proveedores en Odoo (catálogo precargado incompleto). */
export async function searchPartnersRemote(state, query, limit = 50) {
  const q = String(query || "").trim();
  if (q.length < 2 || state?.excelUser) return [];
  const empresa = currentEmpresa(state);
  const url = `/api/partners/search${buildApiQuery({
    q,
    limit,
    empresa,
    ...apiOdooQueryParams(state),
  })}`;
  const res = await fetch(url);
  if (!res.ok) return [];
  const data = await res.json().catch(() => ({}));
  return Array.isArray(data?.proveedores) ? data.proveedores : [];
}

/**
 * Une hits remotos al catálogo en memoria (para labels / CUIT).
 * Si `query` viene y `remote.length < limit` (resultado completo), poda locales
 * que matchean el query y no están en remote — evita fantasmas tras delete en Odoo.
 */
export function mergePartnerOptions(state, remote, { query = "", limit = 50 } = {}) {
  if (!state.options) state.options = {};
  const prev = Array.isArray(state.options.proveedores) ? state.options.proveedores : [];
  const byId = new Map();
  for (const o of prev) {
    if (o?.id != null) byId.set(String(o.id), o);
  }
  const remoteList = Array.isArray(remote) ? remote : [];
  const remoteIds = new Set();
  for (const o of remoteList) {
    if (o?.id == null) continue;
    const id = String(o.id);
    remoteIds.add(id);
    byId.set(id, o);
  }
  const q = String(query || "").trim();
  if (q && remoteList.length < limit) {
    const matching = filterOptions(prev, q, Math.max(prev.length, 1));
    for (const o of matching) {
      if (o?.id == null) continue;
      const id = String(o.id);
      if (!remoteIds.has(id)) byId.delete(id);
    }
  }
  state.options.proveedores = [...byId.values()];
}
