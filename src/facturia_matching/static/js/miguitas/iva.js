/**
 * IVA del pie (Miguitas): se elige la alícuota y el monto se calcula (neto × alícuota).
 * Miguitas rechaza un IVA que difiera de esa cuenta en más de $0,02. Sin DOM: testeable.
 */
const ISSUE_RATE = "Elegí la alícuota de IVA.";
/** Avisos del server sobre el IVA detectado: dejan de valer cuando el operador lo edita. */
const STALE = [
  ISSUE_RATE, "Alícuota de IVA repetida", "Cada fila de IVA debe", "El IVA de la factura", "Se descartó",
  "No existe la alícuota", "El neto no cierra con las alícuotas", "El neto es menor que la base",
  "El total no coincide con neto", "Falta el importe neto", "El importe neto debe", "El IVA debe",
  "El importe total debe", "Alícuota ", "IVA sin desglose", "Neto no gravado/exento", "Neto FacturIA (",
];

const cents = (v) => Math.round((Number(v) || 0) * 100);

/** Redondeo a centavos hacia arriba en el medio, como Miguitas y el server. */
export function ivaAmount(neto, pct) {
  return Math.round((cents(neto) * Math.round((Number(pct) || 0) * 100)) / 10000) / 100;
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

/** Calcula el IVA de cada fila y rehace los totales. Sin alícuota elegida, el monto queda. */
function setTotals(comp, rows, alicuotas) {
  const p = comp.payload || (comp.payload = {});
  rows.forEach((r) => {
    const pct = percentOf(r.alicuota_iva_id, alicuotas);
    if (pct != null) r.importe_iva = ivaAmount(r.importe_neto, pct);
  });
  const iva = rows.reduce((a, r) => a + cents(r.importe_iva), 0);
  comp.iva_rows = rows.map((r) => ({ ...r }));
  p.alicuotas_iva = rows.map((r) => ({ alicuota_iva_id: r.alicuota_iva_id, importe_neto: r.importe_neto }));
  p.importe_iva = iva / 100;
  p.importe_total = (cents(p.importe_neto) + iva + cents(p.importe_percepciones) + cents(p.importe_impuestos_internos)) / 100;
}

/** El operador cambió una alícuota: recalcula montos y rehace los errores de IVA. */
export function applyIvaRows(comp, rows, alicuotas) {
  comp.alicuotasDirty = true;
  setTotals(comp, rows, alicuotas);
  const fresh = (m) => !STALE.some((s) => String(m).startsWith(s));
  comp.issues = (comp.issues || []).filter(fresh);
  comp.warnings = (comp.warnings || []).filter(fresh);
  if (rows.some((r) => percentOf(r.alicuota_iva_id, alicuotas) == null)) comp.issues.push(ISSUE_RATE);
  comp.importable = !comp.issues.length;
}

/**
 * Cambió el importe de una línea: con una sola alícuota, el neto y el IVA la siguen.
 * Con varias no se sabe a cuál corresponde y queda como está.
 */
export function shiftNeto(comp, delta, alicuotas) {
  const rows = ivaRows(comp);
  if (!(comp.iva_rows || []).length || rows.length !== 1 || !Number.isFinite(delta) || !delta) return false;
  comp.payload.importe_neto = (cents(comp.payload.importe_neto) + cents(delta)) / 100;
  rows[0].importe_neto = comp.payload.importe_neto;
  setTotals(comp, rows, alicuotas);
  return true;
}

/** Diferencia con el total impreso en la factura (0 si coincide o no se conoce). */
export function totalDifference(comp) {
  const original = comp.importe_total_factura;
  if (original == null) return 0;
  const diff = cents((comp.payload || {}).importe_total) - cents(original);
  return Math.abs(diff) <= 2 ? 0 : diff / 100;
}
