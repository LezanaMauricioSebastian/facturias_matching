import { apiOdooQueryParams, buildApiQuery } from "../utils/index.js";
import {
  KEY_LINE_PRODUCT,
  KEY_LINE_QTY,
  KEY_PRODUCT_SUGGESTED,
  KEY_QTY_ESCALADA,
  KEY_QTY_ORIGINAL,
  KEY_UM_EMPRESA,
  KEY_UM_EMPRESA_ID,
  KEY_UM_FACTOR,
  KEY_UM_NOTE,
  KEY_UM_PROVEEDOR,
} from "../core/rowKeys.js";

export const UOM_ROW_KEYS = [
  KEY_UM_PROVEEDOR,
  KEY_UM_EMPRESA,
  KEY_UM_EMPRESA_ID,
  KEY_QTY_ORIGINAL,
  KEY_QTY_ESCALADA,
  KEY_UM_FACTOR,
  KEY_UM_NOTE,
  KEY_PRODUCT_SUGGESTED,
  KEY_LINE_QTY,
  KEY_LINE_PRODUCT,
];

export function cacheProductUoms(state, productId, uoms) {
  if (!state.uomOptionsByProductId) state.uomOptionsByProductId = {};
  const pid = String(productId || "").trim();
  if (!pid || !Array.isArray(uoms)) return;
  state.uomOptionsByProductId[pid] = uoms.map((u) => ({
    id: String(u.id ?? u.value ?? ""),
    name: String(u.name ?? u.label ?? ""),
  }));
}

export async function fetchProductUoms(state, productId) {
  const pn = String(state.processNumber || "").trim();
  const pid = String(productId || "").trim();
  if (!pn || !pid) return [];
  const cached = state.uomOptionsByProductId?.[pid];
  if (Array.isArray(cached) && cached.length) return cached;
  const qs = buildApiQuery({
    product_id: pid,
    ...(state.empresa ? { empresa: state.empresa } : {}),
    ...apiOdooQueryParams(state),
  });
  const res = await fetch(`/api/proceso/${encodeURIComponent(pn)}/product-uoms${qs}`);
  const data = await res.json();
  if (!res.ok) throw new Error(data?.detail || "No se pudieron cargar las UMs");
  cacheProductUoms(state, pid, data.uoms || []);
  return state.uomOptionsByProductId[pid] || [];
}
