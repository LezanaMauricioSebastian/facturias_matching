import { isPepeGastosMode } from "../pepe/gastosUi.js";

/** true si el export debe usar layout Gastos Pepe. */
export function usesPepeGastosExport(state) {
  const caps = state?.capabilities;
  if (caps && typeof caps.pepe === "boolean") return caps.pepe;
  return isPepeGastosMode(state);
}

export function pepePadronCompanyId(state) {
  const fromPadron = state?.excelPadron?.company_id;
  if (fromPadron != null && String(fromPadron).trim() !== "") {
    const n = Number(fromPadron);
    if (Number.isFinite(n)) return n;
  }
  const empresa = String(state?.empresa || "").trim();
  if (/^\d+$/.test(empresa)) return Number(empresa);
  return 0;
}

/** Selected Google tab from ``#selSheetTab`` (value = gid, label = title). */
export function selectedSheetTab(refs) {
  const sel = refs?.selSheetTab;
  if (!sel || sel.disabled) return null;
  const opt = sel.selectedOptions?.[0];
  const gid = String(sel.value || "").trim();
  if (!gid || !opt) return null;
  return {
    sheet_gid: gid,
    sheet_title: String(opt.textContent || "").trim(),
  };
}

function pickDefaultSheetOption(sheets, preferredGid = "") {
  const list = Array.isArray(sheets) ? sheets : [];
  if (!list.length) return null;
  const pref = String(preferredGid || "").trim();
  if (pref) {
    const byGid = list.find((s) => String(s.gid || s.sheet_id || "") === pref);
    if (byGid) return byGid;
  }
  const byName = list.find((s) =>
    /gasto/i.test(String(s.title || s.name || ""))
  );
  return byName || list[0];
}

/**
 * Fill ``#selSheetTab`` from padrón config + ``POST /api/padron-excel/sheets``.
 * Pepe / Enviar al Sheet only.
 */
export async function loadSheetTabsForAppend(state, refs) {
  const wrap = refs?.sheetTabWrap;
  const sel = refs?.selSheetTab;
  if (!wrap || !sel) return;
  if (!usesPepeGastosExport(state)) {
    wrap.hidden = true;
    sel.disabled = true;
    return;
  }
  wrap.hidden = false;
  sel.disabled = true;
  sel.innerHTML = `<option value="">Cargando pestañas…</option>`;
  const companyId = pepePadronCompanyId(state);
  try {
    const cfgRes = await fetch(`/api/padron-excel/config?company_id=${companyId}`);
    const cfg = await cfgRes.json().catch(() => ({}));
    if (!cfgRes.ok) {
      throw new Error(cfg?.detail || "No se pudo leer config del padrón");
    }
    const spreadsheetId = String(cfg.spreadsheet_id || "").trim();
    if (!spreadsheetId) {
      throw new Error("Config sin spreadsheet_id");
    }
    const preferredGid = String(cfg.gastos_sheet_gid || "").trim();
    const listRes = await fetch("/api/padron-excel/sheets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ spreadsheet_id: spreadsheetId }),
    });
    const listData = await listRes.json().catch(() => ({}));
    if (!listRes.ok) {
      throw new Error(listData?.detail || "No se pudieron listar las pestañas");
    }
    const sheets = listData.sheets || [];
    if (!sheets.length) {
      sel.innerHTML = `<option value="">Sin pestañas</option>`;
      return;
    }
    const def = pickDefaultSheetOption(sheets, preferredGid);
    sel.innerHTML = "";
    for (const s of sheets) {
      const gid = String(s.gid ?? s.sheet_id ?? "");
      const title = String(s.title || s.name || gid);
      const opt = document.createElement("option");
      opt.value = gid;
      opt.textContent = title;
      if (def && String(def.gid ?? def.sheet_id ?? "") === gid) {
        opt.selected = true;
      }
      sel.appendChild(opt);
    }
    sel.disabled = false;
  } catch (e) {
    sel.innerHTML = `<option value="">Error al cargar pestañas</option>`;
    sel.disabled = true;
    console.warn("loadSheetTabsForAppend:", e?.message || e);
  }
}
