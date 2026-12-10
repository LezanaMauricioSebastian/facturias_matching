import { groupBounds } from "../singleLine/groups.js";
import { otrosImpuestoKey, otrosImpuestoMontoKey } from "../utils/options.js";

const MAX_OTROS_SLOTS = 20;

/** Etiqueta canónica de Impuesto IVA → alias Odoo (ES y EN). */
const SPECIAL_ALIASES = {
  "IVA No Corresponde": [
    "IVA NO CORRESPONDE",
    "IVA NO CORRESP",
    "0% NA",
    "VAT NA",
    "NOT APPLICABLE",
  ],
  "IVA No Gravado": [
    "IVA NO GRAVADO",
    "IVA NO GRAV",
    "0% NT",
    "VAT NT",
    "NOT TAXED",
    "UNTAXED",
  ],
  "IVA Exento": ["IVA EXENTO", "IVA EXEN", "0% EXEMPT", "VAT EXEMPT", "EXEMPT"],
};

function collapse(raw) {
  return String(raw ?? "").trim().replace(/\s+/g, " ");
}

function upperKey(raw) {
  return collapse(raw).toUpperCase();
}

function rateNumber(pct) {
  if (SPECIAL_ALIASES[pct]) return null;
  const cleaned = pct.replace(/\s+/g, "").replace(",", ".");
  if (!/^\d+(?:\.\d+)?$/.test(cleaned)) return null;
  const n = Number(cleaned);
  if (!Number.isFinite(n) || n <= 0) return null;
  return n;
}

function rateTokens(n) {
  const rounded = Math.round(n * 10000) / 10000;
  const text =
    Math.abs(rounded - Math.round(rounded)) < 1e-9
      ? String(Math.round(rounded))
      : String(rounded);
  const tokens = [text];
  if (text.includes(".")) tokens.push(text.replace(".", ","));
  return tokens;
}

function escapeRe(s) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function claimKey(pct) {
  if (SPECIAL_ALIASES[pct]) return pct;
  const n = rateNumber(pct);
  return n == null ? "" : `n:${n}`;
}

function optionText(opt) {
  if (opt == null) return "";
  if (typeof opt === "string" || typeof opt === "number") return String(opt);
  if (typeof opt === "object") return String(opt.name ?? opt.label ?? opt.id ?? "");
  return String(opt);
}

/**
 * El label de Otros Impuestos es la misma alícuota que `ivaPct`.
 * Solo `IVA 21%` / `VAT 21%` (coma o punto). `IVA Adicional 21%` no coincide.
 */
export function otrosLabelMatchesIvaPct(label, ivaPct) {
  const key = upperKey(label);
  const pct = collapse(ivaPct);
  if (!key || !pct || pct === "0") return false;
  const aliases = SPECIAL_ALIASES[pct];
  if (aliases) return aliases.some((alias) => key === alias || key.includes(alias));
  const rate = rateNumber(pct);
  if (rate == null) return false;
  const body = collapse(label);
  for (const token of rateTokens(rate)) {
    const re = new RegExp(`^(?:IVA|VAT)\\s+${escapeRe(token)}\\s*%?$`, "i");
    if (re.test(body)) return true;
  }
  return false;
}

/** Alícuotas elegidas en Impuesto IVA de estas filas (sin `0` ni vacías). */
export function claimedIvaPcts(groupRows) {
  const out = [];
  const seen = new Set();
  for (const row of groupRows || []) {
    const pct = collapse(row?.iva_pct);
    const key = claimKey(pct);
    if (!key || seen.has(key)) continue;
    seen.add(key);
    out.push(pct);
  }
  return out;
}

export function otrosLabelMatchesClaimed(label, claimedPcts) {
  return (claimedPcts || []).some((pct) => otrosLabelMatchesIvaPct(label, pct));
}

function groupSlice(rows, rowIdx) {
  if (!Array.isArray(rows) || !rows.length) return [];
  const idx = Number.isFinite(rowIdx) ? rowIdx : 0;
  const [s, e] = groupBounds(rows, idx);
  if (e <= s) return [];
  return rows.slice(s, e);
}

export function claimedIvaPctsForRow(rows, rowIdx) {
  return claimedIvaPcts(groupSlice(rows, rowIdx));
}

export function otrosLabelIsClaimedIva(label, rows, rowIdx) {
  return otrosLabelMatchesClaimed(label, claimedIvaPctsForRow(rows, rowIdx));
}

/** Opciones de Otros Impuestos sin la alícuota ya elegida en Impuesto IVA. */
export function filterOtrosImpuestoOptions(opts, rows, rowIdx) {
  const list = Array.isArray(opts) ? opts : [];
  const claimed = claimedIvaPctsForRow(rows, rowIdx);
  if (!claimed.length) return list;
  return list.filter((opt) => !otrosLabelMatchesClaimed(optionText(opt), claimed));
}

function facMontoKeys(groupRows) {
  const keys = new Set();
  const percs = groupRows?.[0]?.__fac_percepciones;
  if (!Array.isArray(percs)) return keys;
  for (const p of percs) {
    const mk = String(p?.ui_monto_key ?? "").trim();
    if (mk) keys.add(mk);
  }
  return keys;
}

/**
 * Saca de Otros Impuestos la alícuota que ya está en Impuesto IVA, en todas
 * las líneas del comprobante. El monto se conserva si el slot es un monto
 * FacturIA (IIBB / Percepción IVA / Impuesto Interno).
 */
export function stripDuplicatedIvaFromOtros(rows) {
  if (!Array.isArray(rows) || !rows.length) return false;
  let changed = false;
  let i = 0;
  while (i < rows.length) {
    const [s, e] = groupBounds(rows, i);
    if (e <= s) break;
    const groupRows = rows.slice(s, e);
    const claimed = claimedIvaPcts(groupRows);
    const keepMonto = facMontoKeys(groupRows);
    if (claimed.length) {
      for (const row of groupRows) {
        if (!row || typeof row !== "object") continue;
        for (let n = 1; n <= MAX_OTROS_SLOTS; n++) {
          const nameKey = otrosImpuestoKey(n);
          const lab = collapse(row[nameKey]);
          if (!lab || !otrosLabelMatchesClaimed(lab, claimed)) continue;
          row[nameKey] = "";
          changed = true;
          const mirrorKey = `__otros_pie_mirror_${n}`;
          if (row[mirrorKey]) {
            delete row[mirrorKey];
            changed = true;
          }
          const montoKey = otrosImpuestoMontoKey(n);
          if (!keepMonto.has(montoKey) && collapse(row[montoKey])) {
            row[montoKey] = "";
            changed = true;
          }
        }
      }
    }
    i = e;
  }
  return changed;
}
