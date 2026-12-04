import { buildApiQuery, escapeHtml } from "../utils/index.js";

const PANEL_ID = "facturaArchivoPanel";
const WIDTH_KEY = "facturia.archivoPanelWidth";
const DEFAULT_WIDTH_PCT = 50;
const MIN_WIDTH_PCT = 22;
const MAX_WIDTH_PCT = 78;

const MSG_MISSING = "No hay PDF ni foto para este comprobante.";
const MSG_UNAVAILABLE = "No se pudo acceder al archivo. Reintentá más tarde.";
const MSG_AMBIGUOUS =
  "Este proceso existe en más de una empresa. Elegí la empresa e intentá de nuevo.";
const MSG_LOAD_FAIL = "No se pudo mostrar el archivo.";

function archivoUrl(state, compIdx) {
  const pn = String(state.processNumber || "").trim();
  if (!pn) return "";
  return `/api/proceso/${encodeURIComponent(pn)}/archivo${buildApiQuery({
    comprobante_idx: compIdx,
    empresa: state.empresa || "",
  })}`;
}

function isImagePath(path) {
  return /\.(jpe?g|jfif|png|gif|webp|bmp)$/i.test(String(path || ""));
}

function isImageContentType(ctype) {
  return String(ctype || "")
    .split(";")[0]
    .trim()
    .toLowerCase()
    .startsWith("image/");
}

/** Detecta imagen/PDF por magic bytes cuando Content-Type viene vacío/octet-stream. */
export async function sniffBlobKind(blob) {
  try {
    const buf = await blob.slice(0, 16).arrayBuffer();
    const u8 = new Uint8Array(buf);
    if (u8.length >= 4 && u8[0] === 0x25 && u8[1] === 0x50 && u8[2] === 0x44 && u8[3] === 0x46) {
      return "pdf";
    }
    if (u8.length >= 3 && u8[0] === 0xff && u8[1] === 0xd8 && u8[2] === 0xff) {
      return "image";
    }
    if (
      u8.length >= 8 &&
      u8[0] === 0x89 &&
      u8[1] === 0x50 &&
      u8[2] === 0x4e &&
      u8[3] === 0x47
    ) {
      return "image";
    }
    if (u8.length >= 6 && u8[0] === 0x47 && u8[1] === 0x49 && u8[2] === 0x46) {
      return "image";
    }
    if (u8.length >= 2 && u8[0] === 0x42 && u8[1] === 0x4d) {
      return "image";
    }
    if (
      u8.length >= 12 &&
      u8[0] === 0x52 &&
      u8[1] === 0x49 &&
      u8[2] === 0x46 &&
      u8[3] === 0x46 &&
      u8[8] === 0x57 &&
      u8[9] === 0x45 &&
      u8[10] === 0x42 &&
      u8[11] === 0x50
    ) {
      return "image";
    }
  } catch {
    /* ignore */
  }
  return "";
}

/** Mensaje legible para jefes/usuarios; nunca gs:// ni HTTP crudo. */
export function friendlyArchivoError(status, detail) {
  const raw = String(detail || "").trim();
  const lower = raw.toLowerCase();
  if (
    status === 409 ||
    lower.includes("más de una empresa") ||
    lower.includes("mas de una empresa")
  ) {
    return MSG_AMBIGUOUS;
  }
  if (
    status === 404 ||
    lower.includes("no hay pdf") ||
    lower.includes("no hay archivo") ||
    lower.includes("sin imagen")
  ) {
    return MSG_MISSING;
  }
  if (
    /gs:\/\//i.test(raw) ||
    /http\s*\d{3}/i.test(raw) ||
    /runtimeerror|traceback|exception/i.test(raw) ||
    /error leyendo|no se pudo conectar a gcs/i.test(raw)
  ) {
    return status >= 500 || status === 502 || status === 503 ? MSG_UNAVAILABLE : MSG_MISSING;
  }
  if (raw && raw.length < 160 && !/[\\{}<>]/.test(raw) && !/\.py\b/i.test(raw)) {
    return raw;
  }
  if (status >= 500 || status === 502 || status === 503) return MSG_UNAVAILABLE;
  return MSG_LOAD_FAIL;
}

function showArchivoError(errEl, bodyEl, message) {
  if (errEl) {
    errEl.hidden = false;
    errEl.textContent = message;
  }
  if (bodyEl) bodyEl.innerHTML = "";
}

function clampWidthPct(pct) {
  const n = Number(pct);
  if (!Number.isFinite(n)) return DEFAULT_WIDTH_PCT;
  return Math.max(MIN_WIDTH_PCT, Math.min(MAX_WIDTH_PCT, n));
}

function readStoredWidthPct() {
  try {
    const raw = localStorage.getItem(WIDTH_KEY);
    if (raw == null || raw === "") return DEFAULT_WIDTH_PCT;
    return clampWidthPct(raw);
  } catch {
    return DEFAULT_WIDTH_PCT;
  }
}

function persistWidthPct(pct) {
  try {
    localStorage.setItem(WIDTH_KEY, String(clampWidthPct(pct)));
  } catch {
    /* ignore */
  }
}

function applyPanelWidth(panel, pct) {
  const widthPct = clampWidthPct(pct);
  panel.style.setProperty("--archivo-panel-width", `${widthPct}%`);
  panel.dataset.widthPct = String(widthPct);
  return widthPct;
}

function notifyLayoutChange() {
  requestAnimationFrame(() => {
    window.dispatchEvent(new Event("resize"));
  });
}

function revokeBlobUrl(panel) {
  const prev = panel?.dataset?.blobUrl;
  if (prev) {
    try {
      URL.revokeObjectURL(prev);
    } catch {
      /* ignore */
    }
    delete panel.dataset.blobUrl;
  }
}

function wireResizer(panel) {
  const handle = panel.querySelector("[data-archivo-resizer]");
  if (!handle || handle.dataset.wired === "1") return;
  handle.dataset.wired = "1";

  handle.addEventListener("pointerdown", (ev) => {
    if (ev.button != null && ev.button !== 0) return;
    ev.preventDefault();
    const startX = ev.clientX;
    const startW = panel.getBoundingClientRect().width;
    const pointerId = ev.pointerId;
    try {
      handle.setPointerCapture(pointerId);
    } catch {
      /* ignore */
    }

    document.body.classList.add("archivo-resizing");

    const onMove = (e) => {
      const dx = startX - e.clientX; // drag left → wider panel
      const vw = window.innerWidth || 1;
      applyPanelWidth(panel, ((startW + dx) / vw) * 100);
    };

    const onUp = () => {
      document.body.classList.remove("archivo-resizing");
      handle.removeEventListener("pointermove", onMove);
      handle.removeEventListener("pointerup", onUp);
      handle.removeEventListener("pointercancel", onUp);
      try {
        handle.releasePointerCapture(pointerId);
      } catch {
        /* ignore */
      }
      const pct = Number(panel.dataset.widthPct) || DEFAULT_WIDTH_PCT;
      persistWidthPct(pct);
      notifyLayoutChange();
    };

    handle.addEventListener("pointermove", onMove);
    handle.addEventListener("pointerup", onUp);
    handle.addEventListener("pointercancel", onUp);
  });

  handle.addEventListener("dblclick", (ev) => {
    ev.preventDefault();
    applyPanelWidth(panel, DEFAULT_WIDTH_PCT);
    persistWidthPct(DEFAULT_WIDTH_PCT);
    notifyLayoutChange();
  });
}

function ensurePanel() {
  let el = document.getElementById(PANEL_ID);
  if (el) return el;

  // Drop legacy lightbox if a stale node somehow remains.
  document.getElementById("facturaArchivoOverlay")?.remove();

  el = document.createElement("aside");
  el.id = PANEL_ID;
  el.className = "facturaArchivoPanel";
  el.hidden = true;
  el.setAttribute("role", "complementary");
  el.setAttribute("aria-label", "Factura original");
  el.innerHTML = `
    <div class="facturaArchivoResizer" data-archivo-resizer title="Arrastrá para cambiar el ancho (doble clic = 50%)" role="separator" aria-orientation="vertical" aria-label="Cambiar ancho del panel" tabindex="0"></div>
    <header class="facturaArchivoHeader">
      <strong class="facturaArchivoTitle">Factura original</strong>
      <button type="button" class="facturaArchivoClose" data-archivo-close aria-label="Cerrar">×</button>
    </header>
    <div class="facturaArchivoBody" data-archivo-body></div>
    <p class="facturaArchivoError" data-archivo-error hidden></p>
  `;
  el.addEventListener("click", (ev) => {
    if (ev.target.closest("[data-archivo-close]")) {
      closeArchivoViewer();
    }
  });
  document.addEventListener(
    "keydown",
    (ev) => {
      if (ev.key !== "Escape" || el.hidden) return;
      ev.preventDefault();
      ev.stopImmediatePropagation();
      closeArchivoViewer();
    },
    true
  );
  document.body.appendChild(el);
  wireResizer(el);
  applyPanelWidth(el, readStoredWidthPct());
  return el;
}

export function isArchivoViewerOpen() {
  const el = document.getElementById(PANEL_ID);
  return !!(el && !el.hidden);
}

let archivoFetchAbort = null;

function abortArchivoFetch() {
  if (archivoFetchAbort) {
    try {
      archivoFetchAbort.abort();
    } catch {
      /* ignore */
    }
    archivoFetchAbort = null;
  }
}

export function closeArchivoViewer() {
  abortArchivoFetch();
  const el = document.getElementById(PANEL_ID);
  if (!el) return;
  revokeBlobUrl(el);
  el.hidden = true;
  document.body.classList.remove("archivo-split-open");
  document.documentElement.classList.remove("archivo-split-open");
  const body = el.querySelector("[data-archivo-body]");
  if (body) body.innerHTML = "";
  const err = el.querySelector("[data-archivo-error]");
  if (err) {
    err.hidden = true;
    err.textContent = "";
  }
  notifyLayoutChange();
}

export async function openArchivoViewer(state, compIdx, archivoPath) {
  const panel = ensurePanel();
  const body = panel.querySelector("[data-archivo-body]");
  const err = panel.querySelector("[data-archivo-error]");
  abortArchivoFetch();
  revokeBlobUrl(panel);
  const url = archivoUrl(state, compIdx);

  applyPanelWidth(panel, readStoredWidthPct());
  panel.hidden = false;
  document.body.classList.add("archivo-split-open");
  document.documentElement.classList.add("archivo-split-open");
  notifyLayoutChange();

  err.hidden = true;
  err.textContent = "";
  body.innerHTML = `<p class="facturaArchivoLoading">Cargando…</p>`;

  if (!url) {
    showArchivoError(err, body, "No hay proceso cargado.");
    return;
  }

  const ac = typeof AbortController !== "undefined" ? new AbortController() : null;
  archivoFetchAbort = ac;
  // Si el backend se cuelga (GCS), no dejar "Cargando…" eterno.
  const fetchTimer =
    ac && typeof setTimeout === "function"
      ? setTimeout(() => {
          try {
            ac.abort();
          } catch {
            /* ignore */
          }
        }, 25000)
      : null;

  try {
    const res = await fetch(url, ac ? { signal: ac.signal } : undefined);
    if (!res.ok) {
      let detail = "";
      try {
        const data = await res.json();
        if (data?.detail) detail = String(data.detail);
      } catch {
        /* ignore */
      }
      showArchivoError(err, body, friendlyArchivoError(res.status, detail));
      return;
    }
    const blob = await res.blob();
    if (ac && ac.signal.aborted) return;
    const objectUrl = URL.createObjectURL(blob);
    panel.dataset.blobUrl = objectUrl;
    const path = String(archivoPath || "");
    const headerType = res.headers.get("Content-Type") || "";
    let asImage =
      isImageContentType(headerType) ||
      isImageContentType(blob.type) ||
      isImagePath(path);
    const headerIsVague =
      !headerType ||
      /octet-stream/i.test(headerType) ||
      (!isImageContentType(headerType) && !/pdf/i.test(headerType));
    if (headerIsVague && !isImagePath(path)) {
      const kind = await sniffBlobKind(blob);
      if (kind === "image") asImage = true;
      if (kind === "pdf") asImage = false;
    }
    if (asImage) {
      body.innerHTML = `<img class="facturaArchivoImg" src="${escapeHtml(objectUrl)}" alt="Factura original" />`;
      const img = body.querySelector("img");
      if (img) {
        img.addEventListener("error", () => {
          showArchivoError(err, body, MSG_LOAD_FAIL);
        });
      }
    } else {
      body.innerHTML = `<iframe class="facturaArchivoFrame" title="Factura original" src="${escapeHtml(objectUrl)}"></iframe>`;
    }
  } catch (e) {
    if (e?.name === "AbortError") {
      // Cierre / cambio de proceso / timeout: no pisar UI si ya cerramos.
      if (!panel.hidden && body.querySelector(".facturaArchivoLoading")) {
        showArchivoError(err, body, MSG_UNAVAILABLE);
      }
      return;
    }
    showArchivoError(err, body, MSG_UNAVAILABLE);
  } finally {
    if (fetchTimer) clearTimeout(fetchTimer);
    if (archivoFetchAbort === ac) archivoFetchAbort = null;
  }
}

/** SVG documento (icono real, no carácter unicode). */
const VER_FACTURA_ICON_SVG = `<svg class="facturaArchivoBtnIcon" width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true" focusable="false">
  <path stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>
  <path stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" d="M14 2v6h6"/>
  <path stroke="currentColor" stroke-width="2" stroke-linecap="round" d="M8 13h8M8 17h8M8 9h2"/>
</svg>`;

/**
 * HTML del botón (vacío si no hay `__fac_archivo`).
 * @param {{ withIcon?: boolean, pushRight?: boolean }} [opts]
 */
export function renderVerFacturaButtonHtml(groupRows, compIdx, opts = {}) {
  const first = groupRows[0] || {};
  const path = String(first.__fac_archivo || "").trim();
  if (!path) return "";
  const withIcon = opts.withIcon !== false;
  const pushRight = opts.pushRight !== false;
  const cls = [
    "facturaArchivoBtn",
    "secondary",
    withIcon ? "facturaArchivoBtn--withIcon" : "",
    pushRight ? "facturaArchivoBtn--pushRight" : "",
  ]
    .filter(Boolean)
    .join(" ");
  const label = withIcon
    ? `${VER_FACTURA_ICON_SVG}<span class="facturaArchivoBtnLabel">Ver factura</span>`
    : "Ver factura";
  return `<button type="button" class="${cls}" data-ver-factura="${escapeHtml(
    String(compIdx)
  )}" data-archivo-path="${escapeHtml(path)}" title="Ver foto/PDF original">${label}</button>`;
}

export function attachArchivoViewerHandlers(root, state) {
  if (!root) return;
  root.querySelectorAll("[data-ver-factura]").forEach((btn) => {
    if (btn.dataset.archivoWired === "1") return;
    btn.dataset.archivoWired = "1";
    btn.addEventListener("click", (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      const comp = btn.getAttribute("data-ver-factura");
      const path = btn.getAttribute("data-archivo-path") || "";
      openArchivoViewer(state, comp, path);
    });
  });
}
