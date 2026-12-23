/** Formato de números de la empresa (Ajustes FacturIA). Hasta el bootstrap, es-AR. */
const LEGACY_NUMBER_FORMAT = Object.freeze({ decimal: ",", thousands: "." });
const DECIMAL_OPTIONS = new Set([".", ","]);
const THOUSANDS_OPTIONS = new Set(["", ".", ",", " "]);

let currentNumberFormat = { ...LEGACY_NUMBER_FORMAT };

export function normalizeNumberFormat(fmt) {
  const decimal = DECIMAL_OPTIONS.has(fmt?.decimal) ? fmt.decimal : ".";
  let thousands = THOUSANDS_OPTIONS.has(fmt?.thousands) ? fmt.thousands : "";
  if (thousands === decimal) thousands = "";
  return { decimal, thousands };
}

export function setNumberFormat(fmt) {
  currentNumberFormat = fmt ? normalizeNumberFormat(fmt) : { ...LEGACY_NUMBER_FORMAT };
  return currentNumberFormat;
}

export function getNumberFormat() {
  return currentNumberFormat;
}

function stripMoneyNoise(raw) {
  return String(raw ?? "")
    .trim()
    .replace(/\$/g, "")
    .replace(/[\s\u00a0]/g, "");
}

/** Corrige híbridos tipo "350.0,00" (punto + coma) antes de parsear. */
export function sanitizeNumericString(raw) {
  let s = stripMoneyNoise(raw);
  if (!s) return s;
  const hybrid = /^([+-]?)(\d+)\.(\d{1,2}),(\d+)$/.exec(s);
  if (hybrid) {
    s = `${hybrid[1]}${hybrid[2]},${hybrid[4]}`;
  }
  return s;
}

function groupingOk(intPart, sep) {
  const groups = String(intPart || "").split(sep);
  return groups[0].length >= 1 && groups[0].length <= 3 && groups.slice(1).every((g) => g.length === 3);
}

function canonicalFromSeparators(s, fmt) {
  const lastDot = s.lastIndexOf(".");
  const lastComma = s.lastIndexOf(",");
  if (lastDot !== -1 && lastComma !== -1) {
    const decimal = lastComma > lastDot ? "," : ".";
    const thousands = decimal === "," ? "." : ",";
    const idx = s.lastIndexOf(decimal);
    const intPart = s.slice(0, idx);
    const decPart = s.slice(idx + 1);
    if (intPart.includes(decimal) || (decPart && decPart.includes(thousands))) return null;
    if (!groupingOk(intPart.replace(/^[+-]/, ""), thousands) && intPart.replace(/^[+-]/, "").includes(thousands)) {
      return null;
    }
    return `${intPart.split(thousands).join("")}.${decPart}`;
  }

  const sep = lastDot !== -1 ? "." : lastComma !== -1 ? "," : "";
  if (!sep) return s;

  const groups = s.split(sep);
  const sign = groups[0].startsWith("-") || groups[0].startsWith("+") ? groups[0][0] : "";
  const first = groups[0].replace(/^[+-]/, "");
  if (groups.length > 2) {
    if (!groups.slice(1).every((g) => g.length === 3 && /^\d+$/.test(g))) return null;
    return `${sign}${first}${groups.slice(1).join("")}`;
  }

  const frac = groups[1] || "";
  // Separador único igual al decimal de la empresa: siempre decimal.
  if (sep === fmt.decimal) return `${groups[0]}.${frac}`;
  // Coma con empresa en punto: conversiones viejas ("15,175").
  if (sep === "," && fmt.decimal === ".") return `${groups[0]}.${frac}`;
  // Miles: el separador de la empresa, o el punto legado es-AR si la empresa usa coma decimal.
  const thousandsSep = fmt.thousands || (fmt.decimal === "," ? "." : "");
  if (sep === thousandsSep && frac.length === 3 && first.length >= 1 && first.length <= 3) {
    return `${sign}${first}${frac}`;
  }
  return `${groups[0]}.${frac}`;
}

export function toNumberLoose(v) {
  if (v == null) return 0;
  const s = sanitizeNumericString(String(v).trim());
  if (!s) return 0;
  const canonical = canonicalFromSeparators(s, currentNumberFormat);
  const n = Number(canonical);
  return Number.isFinite(n) ? n : 0;
}

/** Parsea strings/números. null si no es numérico. */
export function tryParseNumericString(raw) {
  if (raw == null) return null;
  if (typeof raw === "number") return Number.isFinite(raw) ? raw : null;
  const s = sanitizeNumericString(String(raw).trim());
  if (!s) return null;
  if (!/^[+-]?\d+(?:[.,]\d+)*$/.test(s) && !/^[+-]?\d+[.,]\d+$/.test(s)) {
    if (!/^[+-]?[\d.,]+$/.test(s)) return null;
  }
  const canonical = canonicalFromSeparators(s, currentNumberFormat);
  if (canonical == null) return null;
  const num = Number(canonical);
  return Number.isFinite(num) ? num : null;
}

function isMoneyNumericKey(key) {
  return (
    key === "iva_monto" ||
    key === "otros_impuestos_monto" ||
    /^otros_impuestos_\d+_monto$/.test(key)
  );
}

export function numericFormatOptions(key) {
  if (isMoneyNumericKey(key)) return { max: 2, min: 2 };
  return { max: 6, min: 0 };
}

export function numericMaxFractionDigits(key) {
  return numericFormatOptions(key).max;
}

export function numericMinFractionDigits(key) {
  return numericFormatOptions(key).min;
}

function formatWithCompany(n, maxFractionDigits, minFractionDigits) {
  const negative = n < 0;
  const abs = Math.abs(n);
  const factor = Math.pow(10, maxFractionDigits);
  const rounded = Math.round(abs * factor) / factor;
  let [intPart, decPart = ""] = rounded.toFixed(maxFractionDigits).split(".");
  const thousands = currentNumberFormat.thousands;
  if (thousands) intPart = intPart.replace(/\B(?=(\d{3})+(?!\d))/g, thousands);
  if (minFractionDigits > 0) decPart = decPart.padEnd(minFractionDigits, "0");
  else decPart = decPart.replace(/0+$/, "");
  const body = decPart ? `${intPart}${currentNumberFormat.decimal}${decPart}` : intPart;
  return negative ? `-${body}` : body;
}

/** Valor para mostrar en inputs numéricos. Respeta texto no parseable (edición parcial). */
export function formatNumericForDisplay(raw, keyOrMax = 6, minFractionDigits = 0) {
  const opts =
    typeof keyOrMax === "string"
      ? numericFormatOptions(keyOrMax)
      : { max: keyOrMax, min: minFractionDigits };
  const num = tryParseNumericString(raw);
  if (num == null) return String(raw ?? "").trim();
  return formatNumberEsAR(num, opts.max, opts.min);
}

/** Normaliza fila/estado: string parseable → formato de la empresa. */
export function normalizeNumericValue(raw, keyOrMax = 6, minFractionDigits = 0) {
  const opts =
    typeof keyOrMax === "string"
      ? numericFormatOptions(keyOrMax)
      : { max: keyOrMax, min: minFractionDigits };
  const num = tryParseNumericString(raw);
  if (num == null) return String(raw ?? "").trim();
  return formatNumberEsAR(num, opts.max, opts.min);
}

export function normalizeNumericFieldsInRows(state) {
  const numericCols = (state.columns || []).filter((c) => c.type === "numeric");
  for (const row of state.rows || []) {
    for (const c of numericCols) {
      const v = row[c.key];
      if (v == null || String(v).trim() === "") continue;
      row[c.key] = normalizeNumericValue(v, c.key);
    }
  }
}

/** Formato de la empresa (nombre histórico; ya no fuerza es-AR). */
export function formatNumberEsAR(n, maxFractionDigits = 2, minFractionDigits = 0) {
  const num = Number(n);
  if (!Number.isFinite(num)) return "";
  return formatWithCompany(num, maxFractionDigits, minFractionDigits);
}

export function formatMoney(n) {
  const num = Number(n);
  if (!Number.isFinite(num)) return "";
  return `$ ${formatWithCompany(num, 2, 2)}`;
}
