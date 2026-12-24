/**
 * IVA editable del pie (Miguitas): cada fila es alícuota + monto de IVA, escrito a mano.
 * El neto de la factura queda fijo; el neto por alícuota que pide Miguitas se deduce.
 * Sin DOM: testeable.
 */
const ISSUE_RATE = "Elegí la alícuota de IVA.";
const ISSUE_AMOUNT = "Escribí el monto de IVA de cada alícuota.";
const ISSUE_REPEATED = "Alícuota de IVA repetida.";
const ISSUE_NET = "Los montos de IVA no cierran con el neto";
/** Avisos del server sobre el IVA: dejan de valer cuando el operador lo edita. */
const STALE = [
  ISSUE_RATE, ISSUE_AMOUNT, ISSUE_REPEATED, ISSUE_NET, "Cada fila de IVA debe",
  "No existe la alícuota", "El neto no cierra con las alícuotas", "El neto es menor que la base",
  "El total no coincide con neto", "Falta el importe neto", "El importe neto debe", "El IVA debe",
  "El importe total debe", "Alícuota ", "IVA sin desglose", "Neto no gravado/exento", "Neto FacturIA (",
];
/** Redondeo del IVA llevado a neto: hasta 10 centavos van a la alícuota mayor (igual que el server). */
const NET_TOLERANCE = 10;

const cents = (v) => Math.round((Number(v) || 0) * 100);

/** Redondeo a centavos hacia arriba en el medio, como Miguitas y el server. */
export function ivaAmount(neto, pct) {
  return Math.round((cents(neto) * Math.round((Number(pct) || 0) * 100)) / 10000) / 100;
}

/** «14.370,81», «14370.81» o «14.370» → número con dos decimales; null si no es un importe. */
export function parseImporte(raw) {
  let s = String(raw ?? "").replace(/[$\s]/g, "");
  if (s.includes(",") || /^\d{1,3}(\.\d{3})+$/.test(s)) s = s.replace(/\./g, "").replace(",", ".");
  return /^(\d+\.?\d*|\.\d+)$/.test(s) ? cents(s) / 100 : null;
}

/** Porcentaje de una alícuota de Miguitas; null si no se eligió. */
export function percentOf(id, alicuotas) {
  const row = (alicuotas || []).find((a) => String(a.id) === String(id));
  return row ? Number(row.porcentaje) || 0 : null;
}

/** Filas a mostrar. Sin desglose detectado, una fila para elegir la alícuota. */
export function ivaRows(comp) {
  const p = comp.payload || {};
  if (!(comp.iva_rows || []).length) {
    return [{ alicuota_iva_id: null, importe_neto: p.importe_neto ?? null, importe_iva: p.importe_iva ?? null }];
  }
  return comp.iva_rows.map((r) => ({ ...r }));
}

/** Neto por alícuota: IVA / tasa. Exento o No gravado se lleva lo que falta. */
function assignNetos(rows, neto, alicuotas) {
  const total = cents(neto);
  if (rows.length === 1) {
    rows[0].importe_neto = total / 100;
    return 0;
  }
  let rest = total;
  rows.forEach((r) => {
    const pct = percentOf(r.alicuota_iva_id, alicuotas);
    r.importe_neto = pct ? Math.round((cents(r.importe_iva) * 100) / pct) / 100 : 0;
    rest -= cents(r.importe_neto);
  });
  const zero = rows.find((r) => percentOf(r.alicuota_iva_id, alicuotas) === 0);
  if (zero && rest > 0) {
    zero.importe_neto = rest / 100;
    return 0;
  }
  if (!zero && Math.abs(rest) <= NET_TOLERANCE) {
    const top = rows.reduce((a, b) => (b.importe_neto > a.importe_neto ? b : a));
    top.importe_neto = (cents(top.importe_neto) + rest) / 100;
    return 0;
  }
  return rest / 100 || -0.01;
}

function setTotals(comp, rows) {
  const p = comp.payload || (comp.payload = {});
  const iva = rows.reduce((a, r) => a + cents(r.importe_iva), 0);
  comp.iva_rows = rows.map((r) => ({ ...r }));
  p.alicuotas_iva = rows.map((r) => ({ alicuota_iva_id: r.alicuota_iva_id, importe_neto: r.importe_neto }));
  p.importe_iva = iva / 100;
  p.importe_total = (cents(p.importe_neto) + iva + cents(p.importe_percepciones) + cents(p.importe_impuestos_internos)) / 100;
}

/** El operador cambió alícuota o monto: rehace total, netos y errores de IVA. */
export function applyIvaRows(comp, rows, alicuotas) {
  comp.alicuotasDirty = true;
  const pcts = rows.map((r) => percentOf(r.alicuota_iva_id, alicuotas));
  rows.forEach((r, i) => { if (pcts[i] === 0) r.importe_iva = 0; });
  const rest = assignNetos(rows, (comp.payload || {}).importe_neto, alicuotas);
  setTotals(comp, rows);
  const fresh = (m) => !STALE.some((s) => String(m).startsWith(s));
  comp.issues = (comp.issues || []).filter(fresh);
  comp.warnings = (comp.warnings || []).filter(fresh);
  const ids = rows.map((r) => r.alicuota_iva_id).filter((id) => id != null);
  if (pcts.includes(null)) comp.issues.push(ISSUE_RATE);
  else if (rows.some((r, i) => pcts[i] > 0 && !(r.importe_iva > 0))) comp.issues.push(ISSUE_AMOUNT);
  else if (rest) {
    comp.issues.push(ISSUE_NET + (rest > 0
      ? ": falta asignar una parte. Revisá los montos o agregá Exento / No gravado."
      : ": suman de más. Revisá los montos."));
  }
  if (new Set(ids.map(String)).size < ids.length) comp.issues.push(ISSUE_REPEATED);
  comp.importable = !comp.issues.length;
}

/** Tras recalcular o reabrir: los errores del IVA editado, con los textos de esta pantalla. */
export function refreshIvaIssues(comp, alicuotas) {
  if (comp.alicuotasDirty && (comp.iva_rows || []).length) applyIvaRows(comp, ivaRows(comp), alicuotas);
}

/**
 * Cambió el importe de una línea: con una sola alícuota, el neto la sigue. El IVA se
 * recalcula salvo que lo hayan escrito a mano. Con varias queda como está.
 */
export function shiftNeto(comp, delta, alicuotas) {
  const rows = ivaRows(comp);
  if (!(comp.iva_rows || []).length || rows.length !== 1 || !Number.isFinite(delta) || !delta) return false;
  comp.payload.importe_neto = (cents(comp.payload.importe_neto) + cents(delta)) / 100;
  if (comp.alicuotasDirty) {
    applyIvaRows(comp, rows, alicuotas);
    return true;
  }
  rows[0].importe_neto = comp.payload.importe_neto;
  rows[0].importe_iva = ivaAmount(rows[0].importe_neto, percentOf(rows[0].alicuota_iva_id, alicuotas));
  setTotals(comp, rows);
  return true;
}

/** Con una alícuota: el IVA que daría la cuenta si difiere en más de $1 del escrito; si no, null. */
export function expectedIva(comp, alicuotas) {
  const rows = ivaRows(comp);
  const pct = rows.length === 1 ? percentOf(rows[0].alicuota_iva_id, alicuotas) : null;
  if (!pct) return null;
  const calc = ivaAmount((comp.payload || {}).importe_neto, pct);
  return Math.abs(cents(calc) - cents(rows[0].importe_iva)) > 100 ? calc : null;
}

/** Diferencia con el total impreso en la factura (0 si coincide o no se conoce). */
export function totalDifference(comp) {
  const original = comp.importe_total_factura;
  if (original == null) return 0;
  const diff = cents((comp.payload || {}).importe_total) - cents(original);
  return Math.abs(diff) <= 2 ? 0 : diff / 100;
}
