/**
 * Desglose de IVA editable del pie (Miguitas). Mismo criterio que el formulario de
 * Miguitas: cada fila es alícuota + neto y el IVA se calcula. Sin DOM: testeable.
 */
const ISSUE_RATE = "Elegí la alícuota de IVA.";
const ISSUE_NET = "Cada fila de IVA debe tener un neto mayor que cero.";
const ISSUE_REPEATED = "Alícuota de IVA repetida.";
/** Avisos del server sobre el IVA detectado: dejan de valer cuando el operador lo edita. */
const STALE = [
  ISSUE_RATE, ISSUE_NET, ISSUE_REPEATED,
  "No existe la alícuota", "El neto no cierra con las alícuotas", "El neto es menor que la base",
  "El total no coincide con neto", "Falta el importe neto", "El importe neto debe", "El IVA debe",
  "El importe total debe", "Alícuota ", "IVA sin desglose", "Neto no gravado/exento", "Neto FacturIA (",
];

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

function percentOf(id, alicuotas) {
  const row = (alicuotas || []).find((a) => String(a.id) === String(id));
  return row ? Number(row.porcentaje) || 0 : null;
}

/** Filas a mostrar. Sin desglose detectado, una fila para elegir la alícuota. */
export function ivaRows(comp, alicuotas) {
  const p = comp.payload || {};
  const rows = p.alicuotas_iva || [];
  if (!rows.length) {
    return [{ alicuota_iva_id: null, importe_neto: p.importe_neto ?? null, importe_iva: Number(p.importe_iva) || 0 }];
  }
  return rows.map((r) => ({
    alicuota_iva_id: r.alicuota_iva_id,
    importe_neto: r.importe_neto,
    // Una sola fila sin editar: el IVA impreso en la factura, que puede diferir en centavos.
    importe_iva: rows.length === 1 && !comp.alicuotasDirty
      ? Number(p.importe_iva) || 0
      : ivaAmount(r.importe_neto, percentOf(r.alicuota_iva_id, alicuotas)),
  }));
}

function setTotals(comp, rows, alicuotas) {
  const p = comp.payload || (comp.payload = {});
  const neto = rows.reduce((a, r) => a + cents(r.importe_neto), 0);
  const iva = rows.reduce((a, r) => a + cents(ivaAmount(r.importe_neto, percentOf(r.alicuota_iva_id, alicuotas))), 0);
  p.alicuotas_iva = rows.map((r) => ({ alicuota_iva_id: r.alicuota_iva_id, importe_neto: r.importe_neto }));
  p.importe_neto = neto / 100;
  p.importe_iva = iva / 100;
  p.importe_total = (neto + iva + cents(p.importe_percepciones) + cents(p.importe_impuestos_internos)) / 100;
}

/** El operador cambió el desglose: recalcula importes y rehace los errores de IVA. */
export function applyIvaRows(comp, rows, alicuotas) {
  comp.alicuotasDirty = true;
  setTotals(comp, rows, alicuotas);
  const fresh = (m) => !STALE.some((s) => String(m).startsWith(s));
  comp.issues = (comp.issues || []).filter(fresh);
  comp.warnings = (comp.warnings || []).filter(fresh);
  const ids = rows.map((r) => r.alicuota_iva_id).filter((id) => id != null);
  if (ids.length < rows.length) comp.issues.push(ISSUE_RATE);
  if (new Set(ids.map(String)).size < ids.length) comp.issues.push(ISSUE_REPEATED);
  if (rows.some((r) => !(Number(r.importe_neto) > 0))) comp.issues.push(ISSUE_NET);
  comp.importable = !comp.issues.length;
}

/**
 * Cambió el importe de una línea: con una sola alícuota, el neto del pie la sigue.
 * Con varias no se sabe a cuál corresponde y queda como está.
 */
export function shiftNeto(comp, delta, alicuotas) {
  const rows = (comp.payload || {}).alicuotas_iva || [];
  if (rows.length !== 1 || !Number.isFinite(delta) || !delta) return false;
  const next = [{ ...rows[0], importe_neto: (cents(rows[0].importe_neto) + cents(delta)) / 100 }];
  if (comp.alicuotasDirty) applyIvaRows(comp, next, alicuotas);
  else setTotals(comp, next, alicuotas);
  return true;
}

/** Diferencia con el total impreso en la factura (0 si coincide o no se conoce). */
export function totalDifference(comp) {
  const original = comp.importe_total_factura;
  if (original == null) return 0;
  const diff = cents((comp.payload || {}).importe_total) - cents(original);
  return Math.abs(diff) <= 2 ? 0 : diff / 100;
}
