/**
 * Autosave del preview Miguitas (mismo criterio que Odoo: guarda solo, 1,5 s
 * después de editar) + leyenda de dígitos de PV / Número. Sin DOM: testeable.
 */
export const AUTO_SAVE_DELAY_MS = 1500;

/** Mismos límites y textos que `validate_payload` en miguitas/export.py. */
const DOC_NUMBER_RULES = {
  punto_venta: { max: 5, issue: "El punto de venta debe tener entre 1 y 5 dígitos." },
  numero: { max: 8, issue: "El número debe tener entre 1 y 8 dígitos." },
};

/** Leyenda bajo el campo; "" cuando cumple. Los ceros a la izquierda no cuentan. */
export function docNumberHint(field, value) {
  const max = DOC_NUMBER_RULES[field].max;
  const ok = new RegExp("^0*[0-9]{1," + max + "}$").test(String(value ?? "").trim());
  return ok ? "" : "Necesita de 1 a " + max + " números.";
}

export function isDocNumberIssue(msg) {
  return Object.values(DOC_NUMBER_RULES).some((r) => r.issue === String(msg));
}

/** Actualiza issues / importable de PV y Número sin esperar al Recalcular. */
export function syncDocNumberIssues(comp) {
  const p = comp.payload || {};
  comp.issues = (comp.issues || []).filter((m) => !isDocNumberIssue(m));
  Object.keys(DOC_NUMBER_RULES).forEach((f) => {
    if (docNumberHint(f, p[f])) comp.issues.push(DOC_NUMBER_RULES[f].issue);
  });
  comp.importable = !comp.issues.length;
}

/**
 * Lo que hay que guardar: por comprobante, lo ya guardado al abrir (`saved`) más
 * los campos distintos de cómo se abrió (`base`). Lo no tocado no se guarda, así
 * al reabrir se vuelve a matchear. null = no guardar (se borró todo, como Odoo).
 */
export function buildDraft(comps, current, base, saved) {
  if (!comps.length || comps.every((c) => c.removedFromPreview)) return null;
  const out = [];
  comps.forEach((comp, i) => {
    const now = current[i];
    const before = base[comp.index] || {};
    const prev = saved[comp.index] || {};
    const entry = { index: comp.index };
    Object.keys(now).forEach((k) => {
      if (k === "index") return;
      if (k === "items" || now[k] !== before[k]) entry[k] = now[k];
      else if (k in prev) entry[k] = prev[k];
    });
    if (comp.removedFromPreview) entry.removed = true;
    else if (comp.excluded) entry.excluded = true;
    if (comp.imported) entry.imported = comp.imported;
    if (Object.keys(entry).length > 1) out.push(entry);
  });
  return out;
}

/** Vuelve a poner en el comprobante lo que no viaja como override. */
export function restoreSaved(comp) {
  const saved = comp.saved;
  if (!saved) return;
  if (saved.items) comp.itemsDirty = true; // si no, el import no mandaría las líneas editadas
  if (saved.alicuotas_iva) comp.alicuotasDirty = true;
  if (saved.excluded) comp.excluded = true;
  if (saved.removed) {
    comp.removedFromPreview = true;
    comp.excluded = true;
  }
  // Solo si Miguitas todavía la tiene: una factura anulada se puede volver a cargar.
  if (saved.imported && comp.duplicate && String(comp.duplicate.id) === String(saved.imported.id)) {
    comp.imported = saved.imported;
  }
}

/** build() → datos o null; send(datos, closing) → promesa; onStatus(pending|saving|synced|error). */
export function createAutoSaver({ build, send, onStatus, delay = AUTO_SAVE_DELAY_MS }) {
  let timer = null;
  let last = "";
  let inFlight = null;
  let sending = "";

  function clear() {
    if (timer) clearTimeout(timer);
    timer = null;
  }

  async function save(closing) {
    clear();
    const data = build();
    if (!data) return;
    const json = JSON.stringify(data);
    if (json === last) {
      if (!inFlight && !closing) onStatus("synced");
      return;
    }
    if (inFlight && json === sending) return; // ya va en camino (visibilitychange + pagehide)
    onStatus("saving");
    const mine = send(data, closing);
    inFlight = mine;
    sending = json;
    try {
      await mine;
      last = json;
      if (inFlight === mine && !timer) onStatus("synced");
    } catch (e) {
      if (inFlight === mine) onStatus("error");
    } finally {
      if (inFlight === mine) inFlight = null;
    }
  }

  return {
    /** Tras cargar: lo que se ve ya es lo guardado. */
    reset() {
      clear();
      last = JSON.stringify(build());
    },
    schedule() {
      const data = build();
      if (!data || (!inFlight && !timer && JSON.stringify(data) === last)) return;
      onStatus("pending");
      clear();
      timer = setTimeout(async () => {
        timer = null;
        // De a uno: que un guardado viejo no llegue después del nuevo.
        while (inFlight) await inFlight.catch(() => {});
        if (!timer) save(false);
      }, delay);
    },
    async flush() {
      while (inFlight) await inFlight.catch(() => {});
      await save(false);
    },
    /** Guarda aunque no haya cambios respecto de lo cargado (Restaurar pisa lo anterior). */
    overwrite() {
      last = "";
      return this.flush();
    },
    /** El panel se cierra: no hay tiempo de esperar nada. */
    flushOnClose() {
      save(true);
    },
  };
}
