# Módulos frontend (`static/js/`)

ES modules servidos en `/js/` sin bundler. Punto de entrada: `index.html` → `main.js`.

### Shell preview compartido (padre) vs hijos ERP

Odoo (`main.js` + `table/` + `comprobanteView/`) y Miguitas (`miguitas/app.js` + `state.js`, `render.js`, `api.js`, `dom.js`, `providerCombobox.js`) son **hijos** del mismo shell liviano. Reutilizan estilos, Lista/Carrusel, Ampliar (`view-expanded`), Ver factura y el botón de borrar fila; **no** comparten el modelo de filas.

| Capa | Qué es |
|------|--------|
| Padre (shell) | `styles.css`, `core/state.js` (`loadViewMode` / `persistViewMode` → `facturia.viewMode`), `comprobanteView/archivoViewer.js`, `preview/rowDelete.js` |
| Hijo Odoo | `state.rows` + columnas Odoo; Acciones Borrar → `splice` fila |
| Hijo Miguitas | `comps[].draft.items` + payload Miguitas; Acciones Borrar → `splice` ítem + override `items`; si no quedan ítems, el comprobante sale del preview (`removedFromPreview`, se conserva al recalcular); header **No importar/Incluir** → `only` (la tarjeta sigue visible) |

---

## Bootstrap y estado global

| Archivo | Rol |
|---------|-----|
| `main.js` | `init()`: crea state, DOM refs, carga bootstrap, wire botones (buscar, CSV, Odoo, revertir), OC picker; delegación en `#tableWrap` para `+` / `×` de otros impuestos. Con `?proceso=` en URL: dispara **en paralelo** `fetchProcesoPayload` ∥ `loadMetaAndOptions`; tras bootstrap «Cargando proceso…»; timeout 90s de red (red de seguridad; el 2º proceso no debería acercarse si el catálogo Odoo está en cache). |
| `app.js` | Legacy/alternativo si existe; el flujo principal es `main.js`. |
| `core/state.js` | **`createState()`**: `rows`, `options`, `columns`, `purchaseMatching`, `comprobanteTaxModes`, `viewMode` / `carouselIndex`, flags autosave. Exporta **`loadViewMode`** / **`persistViewMode`** (también usados por Miguitas). `init` guarda `state.capabilities`. |
| `preview/rowDelete.js` | Shell: `confirmDeleteRow`, `rowDeleteButtonHtml`, `createRowDeleteButton` (`rowDeleteBtn`). Usado por Odoo (`table/render.js`) y Miguitas. |
| `core/rowKeys.js` | Constantes de claves de fila. Mismos strings que `core/row_contract.py`. |
| `core/capabilities.js` | **`deriveCapabilities`**: `{ excel, pepe, embed, viewMode }` desde la URL y el state ya existentes. |
| `core/dom.js` | Referencias a elementos HTML (`getDomRefs`), `setStatus`. |
| `core/handlers.js` | **`createHandlers`**: callbacks de edición celda, agregar/quitar otro impuesto (`+` / `×`; la `×` no usa `confirm` porque en iframe FacturIA falla en silencio), cambios que disparan re-render y autosave. |

---

## API cliente (`api/`)

| Archivo | Rol |
|---------|-----|
| `index.js` | Re-export de submódulos. |
| `bootstrap.js` | **`loadMetaAndOptions`**: GET `/api/bootstrap`; llena `state.options`, `state.columns`, perfil Odoo y **`setNumberFormat(boot.number_format)`**. |
| `proceso.js` | **`fetchProcesoPayload`** (GET + `AbortController` 90s), **`buscarProceso`** (acepta `prefetched`; cierra Ver factura al buscar), **`revertirOriginal`**. Tras cargar filas pide `GET /api/options?padron=true` **con `empresa`**, para no pisar el catálogo del bootstrap. Si la API responde 503 por MySQL, muestra ese mensaje. El abort a 90s pide elegir empresa solo cuando la URL no trae `empresa`. |
| `procesoShared.js` | Reexporta el apply/chrome y deja handlers de fallback. **`purchaseStatusPart`**. |
| `procesoApply.js` | **`applyProcesoPayload`**, **`applyExcelUserChrome`**, **`syncPurchaseColumns`**, columnas Excel. Lee `state.capabilities` si está y si no, los flags viejos. |
| `sheetAppend.js` | **`loadSheetTabsForAppend`**, **`usesPepeGastosExport`**, **`selectedSheetTab`**. `export.js` los reexporta. |
| `autoSave.js` | Debounce PUT `/api/proceso/{n}/conversion`; indicador `dirty` / `saveStatus`. |
| `export.js` | **`descargarCsv`**, **`copiarCsv`**. Descargar: con `excel_user` CSV preview; con `?pepe=1` layout Gastos; sin excel `POST /api/csv`. Copiar: TSV (tabs) de la grilla para que Excel/Sheets separe columnas al pegar; botón «Copiar». |
| `pepe/gastosUi.js` | Columnas editables Gastos Pepe + hydrate (Estado default Pagado). |
| `purchase.js` | POST `select-oc`, `rematch-purchase`, `rematch-uom` (UM al cambiar producto o al elegir UM). Reexporta **`fetchProductUoms`**. Con `excel_user`: **Restaurar original** hace `/revert`; **Re-matchear** (`btnRematchExcel` → `rematchearExcelPadron`) relee el Sheet. |
| `productUoms.js` | **`fetchProductUoms`** y cache `state.uomOptionsByProductId`. No importa `procesoShared` ni `table/render`. |

Todas las llamadas deben propagar `odoo_profile` / `empresa` según `utils/url.js`.

---

## Tabla principal (`table/`)

| Archivo | Rol |
|---------|-----|
| `index.js` | Orquesta render + handlers de tabla. |
| `columns.js` | Definición de columnas visibles (alineado con `core/constants.py`). |
| `constants.js` | Re-export de keys / anchos (`colWidths.js`). |
| `colWidths.js` | Anchos dinámicos por contenido (fit vs flex, clamp min/max). |
| `render.js` | Pinta `<table>`: celdas editables, combobox attach, selector UM por producto (**prefetch** de opciones + fill in-place), agrupación visual por comprobante. Las UM salen de `api/productUoms.js`. **No inyecta** `<option>` huérfanas para ids de catálogo Odoo (proveedor/diario/cuenta/…) que no estén en `options` del tenant activo. |
| `handlers.js` | Eventos input/blur/change en celdas; sincroniza `state.rows`; llama tax sync y autosave. |
| `totals.js` | Fila de totales globales si aplica. |

---

## Vista por comprobante (`comprobanteView/`)

| Archivo | Rol |
|---------|-----|
| `index.js` | API pública del bloque comprobante (footer expandible). |
| `render.js` | Stack de tarjetas (**Lista**) o una factura (**Carrusel**); **Vista unificada** automática si todas son 1 línea; `setViewMode` / `shiftCarousel`. |
| `facturaChrome.js` | Chrome estilo **factura AFIP AR**: emisor \| letra+COD+ORIGINAL \| FACTURA+PV/nro/fecha; banda período/vto; bloque receptor; wire de campos editables (`documentLetterFromLabel`, `splitDocumentNumber`). |
| `archivoViewer.js` | Botón **Ver factura** (icono + texto) + panel lateral resizable (estilo Odoo, default ~50%) para PDF/imagen vía `GET /api/proceso/{n}/archivo` (GCS `facturias-sudata`). Visible si la fila trae `__fac_archivo`. Errores del panel: mensajes fijos en español (sin `gs://` / HTTP crudo). Ancho en `localStorage` (`facturia.archivoPanelWidth`). |
| `hScroll.js` | Scroller horizontal sticky `#tableHScroll` (espejo de **todos** los `.comprobanteTableMount` en Lista); `wireTableHScroll` / `syncTableHScroll`. |
| `footer.js` | Inputs del pie (IVA y otros por slot); **`setFooterIvaAmount`** / **`setOtrosFooterAmount`**; al elegir impuesto en columna **`syncOtrosFooterFromRowSelection`** agrega fila nombrada. Con **1 línea** (sin pie): **`renderMissingOtrosWarnStrip`** si faltan asignaciones FacturIA. |
| `uiState.js` | Scroll/foco al re-render. |

### Lista / Carrusel

- Toggle en `index.html` (`.viewModeToggle`): **Lista** = stack vertical con header simple (título + OC / Ver factura); **Carrusel** = un comprobante a la vez con chrome AFIP + nav `N / M`. No son el mismo layout.
- Preferencia en `localStorage` clave `facturia.viewMode` (`lista` \| `carrusel`). Estado: `state.viewMode`, `state.carouselIndex` (se resetea al cargar proceso).
- **Solo encabezado** (checkbox `#chkSoloEncabezado` en `processViewActions`): visible con filas cargadas; al tildar aplica `__solo_encabezado` a **todas** las facturas (`applySoloEncabezadoToAll`); al destildar restaura backups. Ya no hay columna de tilde en la tabla.
- **Vista unificada** (default, sin checkbox): en Lista, si hay **≥2 comprobantes** y **todos son de 1 línea** (`classifyProcesoLineMode === "encabezado"` / `canUseUnifiedOneLine`), colapsa el stack en **una sola tabla** (1 `thead` + scroll-x en `.comprobanteTableMount--unified`, tabla `width: max-content` para no encoger columnas). OC / Ver factura pasan a la columna Acciones de cada fila.
- Botón **Ampliar** (`▢` / `▣`): en `view-expanded` queda **solo la factura + el botón** (oculta summary, Lista/Carrusel, Solo encabezado, nav, OC, total del proceso); `Esc` reduce. El layout usa `flex: 1 1 0` en `.tableScroll` para que `#tableHScroll` no quede empujado fuera del clip; tras toggle se llama `syncTableHScroll`. En Ampliar, `.tableScroll` / `.comprobantesStack` / `#tableWrap` llevan padding-bottom extra para que el pie del comprobante no quede cortado al max scroll (sobre todo en embed).
- Botón **Ver factura**: abre el PDF/foto original en un **panel lateral** (no modal): la grilla queda a la izquierda y el archivo a la derecha (~50%, arrastrable; doble clic en el divisor = 50%). Con el split abierto, el chrome AFIP se apila en 1 columna (el `@media` del viewport no alcanza: el pane es angosto aunque la ventana sea ancha). Scroll-x de la grilla en `.comprobanteTableMount` / `#tableHScroll`, no en `.tableScroll`. `Esc` / × cierran el panel. Ruta desde `__fac_archivo` (`archivo_original` / `file_name`); bytes desde GCS `gs://facturias-sudata` (`conversion-staging/…` en odoo-dev). El botón va a la **derecha** de la barra de acciones/toolbar (`facturaArchivoBtn--pushRight`, OC a la izquierda) con **SVG** de documento (no un carácter unicode).
- **Solo encabezado**: el checkbox no debe heredar `min-width: 260px` de `input` (regla global `input[type=checkbox]`).
- **Carrusel:** `hideChromeKeys: true` oculta encabezado, **Notas OC/UM**, **Cant. pedida/recibida**, **Rubros**, **Diario** y **Cuenta** (`CAROUSEL_HIDE_KEYS`); se editan en el chrome AFIP.
- **Lista (multi-línea):** `headerKeysFirstRowOnly` — columnas de `CAROUSEL_CHROME_KEYS` solo en la 1ª fila del comprobante; el resto de filas deja celdas vacías (`chromeHeaderBlank`) para no replicar partner/CUIT/fechas/etc.
- Cache bust de `/` (`route_meta.root`): `?v=` = max mtime de **todo** `static/js` + `static/css` (no solo `main.js` / `render.js`); si no, un cambio solo en `columns.js` deja el grafo ES viejo en el browser.
- Flechas ←/→ cambian de comprobante si el foco no está en input/combobox.

---

## Impuestos / IVA (`comprobanteTax/`)

| Archivo | Rol |
|---------|-----|
| `index.js` | Re-exports. |
| `totals.js` | **`classifyComprobanteTaxMode`**, **`computeComprobanteTotals`** — parity con Python. |
| `lineCalc.js` | IVA sugerido por línea desde base × `iva_pct`; `lineIvaMonto` respeta `iva_monto` explícito. |
| `ivaBreakdown.js` | Desglose por alícuota en el pie; en `header`/`mixed` usa `__fac_iva_monto` si hay una sola alícuota; **`serializeFacIvaMontos`** persiste JSON (formato es-AR en strings). |
| `otrosRules.js` | Reglas puras del desglose de otros impuestos (`computeOtrosBreakdown`, `missingFacOtrosAssignments`, distribución). |
| `otrosBreakdown.js` | Reexporta `otrosRules.js`. |
| `groups.js` | Agrupa `state.rows` por `__comprobante_idx`. |
| `migration.js` | Normaliza filas viejas; **`migrateLegacyComprobanteIva`** solo en saves legacy (no pisa Monto IVA multi-línea); **`propagateSingleFooterIvaToLines`**: un solo IVA en el pie → `iva_pct` en todas las líneas vacías. |

Ver también [iva-y-import-odoo.md](iva-y-import-odoo.md).

---

## Filas (`rows/`)

| Archivo | Rol |
|---------|-----|
| `index.js` | Helpers sobre `state.rows`. |
| `totals.js` | **`computeRowTotal`**: en modo `line`/`mixed`, Total = subtotal + IVA + otros asignados; al quitar el IVA de la línea, Total vuelve al subtotal. No pisa `iva_monto` sticky si difiere del sugerido. |
| `otroImpuestos.js` | Slots dinámicos `otros_impuestos_N`; botón agregar impuesto. |
| `ivaOtrosExclusion.js` | La alícuota de **Impuesto IVA** del comprobante no se ofrece en Otros Impuestos (ninguna línea). `stripDuplicatedIvaFromOtros` limpia un slot que ya la tenía; el monto FacturIA de ese slot se conserva. |
| `migration.js` | Migración de shape de filas al cargar. |

---

## Componentes UI

### `combobox/`

Dropdown searchable para proveedor, producto, cuenta, etc. Filtro por **tokens** (todos deben aparecer, orden libre) + CUIT/VAT: p. ej. `gordo dan alan` encuentra `GORDON DAN ALAN`. El listado inicial de Proveedor sale del bootstrap: en Dinner/Sudata incluye proveedores y contactos con CUIT. En **Proveedor**, con ≥2 caracteres consulta `GET /api/partners/search` (Odoo live): la lista abierta usa **solo** el resultado remoto (autoridad); mergea hits al catálogo en memoria y, si el remote no está truncado (`length < limit`), poda locales que matchean el query y ya no vienen de Odoo (evita fantasmas tras borrar el contacto).

En perfil **Aliare**, si el texto (≥2 caracteres) no coincide exactamente con un nombre del catálogo, la lista agrega **Crear «nombre»** (`api/catalogCreate.js` → `POST /api/partners` o `POST /api/products`). En Proveedor esa fila aparece recién cuando termina la búsqueda remota. El CUIT de la fila viaja como `vat`. El id creado queda en `partner_id` o `invoice_line_ids/product_id`.

La barra de la vista (`#loadStateToggle` / `#selLoadState`) manda `target_state` `draft` (Borrador, defecto) o `posted` (Registrado) en `POST /api/odoo/import`. Oculta en modo Excel.

| Archivo | Rol |
|---------|-----|
| `index.js` | API pública. |
| `attach.js` | Monta combobox en celda. |
| `cell.js` | Valor mostrado vs id interno. |
| `dropdown.js` | Lista filtrable y su posición (abre hacia arriba si no entra). Un solo combobox abierto por página (`get/setOpenCombobox`). `installComboboxGlobalListeners()` registra **una vez** click-afuera + scroll/resize; `dismissCombobox` acepta `entry.displayLabel` para el texto del input. También lo usa `miguitas/app.js` ([miguitas.md](miguitas.md#selector-de-proveedor-buscable)). |

### `ocPicker/`

Selector de orden de compra cuando hay purchase matching. **UI: controles en el header de cada tarjeta de factura + modal (`<dialog>`) con tarjetas de candidatas.**

| Archivo | Rol |
|---------|-----|
| `index.js` | **`wireOcPicker`**. |
| `render.js` | **`renderOcHeaderControls`**: controles por comprobante en su header. Botón `secondary` **«Buscar OCs similares»** → «OC: {nombre} ▾» o «OC: Sin OC ▾»; `↻` re-busca. Tras reload, si hay `__selected_oc_*` / `selected_oc_by_comprobante`, prioriza la pastilla «OC: {nombre}» aunque no haya candidatos en memoria. Checkbox **«Sobreescribir precio de la OC»** (tilde + etiqueta en fila), deshabilitado sin OC; se oculta junto con el botón si el proveedor no tiene OCs. La barra global `#ocPickerBar` queda oculta (legacy). El modal incluye **buscador** (nombre/ref/producto) + filtro **Desde** (mes, default ene-2026); foco en el buscador al abrir. |
| `wire.js` | Delegación de eventos en `#tableWrap`: buscar/abrir (ignora botones `disabled`); si se intenta abrir sin candidatos, ejecuta `searchOc` primero; change del checkbox → `__overwrite_oc_price` + autosave; modal → `selectOc` / filtro del buscador. `searchOc` pone el CTA/pastilla en **«Buscando…»** mientras dura la llamada. |

API: `POST /api/proceso/{n}/search-oc` (candidatos bajo demanda), `POST .../select-oc` (`order_id=0` = Sin OC / deseleccionar) y `POST .../rematch-purchase` al cambiar proveedor. El rematch actualiza `oc_provider_has_ocs_by_comprobante` y hace aparecer/desaparecer el botón dinámicamente. Elegir Sin OC no elimina el acceso al selector.

### `singleLine/`

UI para modo **Solo encabezado** / **1 línea** (`__solo_encabezado`, detección por cantidad de filas). El tilde es **global** (`#soloEncabezadoToggle` en `processViewActions`); no hay columna de checkbox por factura.

| Archivo | Rol |
|---------|-----|
| `index.js` | Entry. |
| `collapse.js` | Colapsa multi-línea a una fila (`__solo_encabezado` + backup `__solo_encabezado_backup`); pisa IVA/otros de línea con montos FacturIA; `expandSoloEncabezadoAtRow` restaura al destildar; **`applySoloEncabezadoToAll`** / **`allComprobantesAreSoloEncabezado`** para el tilde global. |
| `groups.js` | Bounds por comprobante; **`isSoloEncabezado`**, **`isEncabezadoOneLineUi`**. |
| `procesoMode.js` | **`classifyProcesoLineMode`** por conteo de filas (1 vs >1). Un proceso **puede** mezclar Encabezado y con Líneas; `"encabezado"` activa Vista unificada por defecto. `mixedProcesoLineModeError` queda en null (sin bloqueo). |

Handler: `onToggleSoloEncabezadoAll` en `core/handlers.js`. Con **1 línea** por comprobante: **sin pie**; montos IVA/otros en la fila (`__ui_one_line`). Con **varias líneas**: pie visible. La columna **Subtotal** es **siempre** visible antes de **Total**.

---

## Validación (`validation/`)

| Archivo | Rol |
|---------|-----|
| `index.js` | **`validateRows`** antes de CSV/Odoo. |
| `validateRows.js` | Antes de CSV/Odoo: `partner_id` y `journal_id` (1ª fila del comprobante); `iva_pct` solo en modo **line** (en header/mixed el IVA está en el pie); número de documento, cuenta si hay línea, fechas y numéricos; **bloquea import Odoo** si `missingFacOtrosAssignments` (IIBB/… FacturIA sin label en Otros impuestos). |
| `documentNumber.js` | Formato número latam. |

---

## Utilidades (`utils/`)

| Archivo | Rol |
|---------|-----|
| `index.js` | Re-exports. |
| `url.js` | **`getUrlParams`**, `isEmbedMode`, `isDebugMode` (`?debug=1` para timing en consola), query `proceso`, `empresa`, `odoo_profile`. |
| `numbers.js` | Parse/format montos con el formato de la empresa (`setNumberFormat` desde bootstrap `number_format`); **`sanitizeNumericString`** para híbridos (`350.0,00`) y miles con espacio; **`toNumberLoose`** no colapsa decimales US con parte entera >3 dígitos (`1457.256`); usado en pie IVA, grilla y totales. |
| `dates.js` | Parse/format fechas. |
| `html.js` | Escape HTML, helpers DOM. |
| `options.js` | Buscar en listas de opciones por id/label. |

---

## Flujo de datos en el cliente

```mermaid
flowchart LR
  bootstrap[bootstrap.js] --> state[state.js]
  proceso[proceso.js] --> state
  handlers[handlers.js] --> rows[rows/]
  handlers --> tax[comprobanteTax/]
  handlers --> autoSave[autoSave.js]
  tax --> compView[comprobanteView/]
  state --> table[table/render.js]
  compView --> table
```

1. **Carga**: bootstrap → opciones + columnas → usuario busca proceso → `state.rows` + `purchaseMatching`. Deep-link (`?proceso=`): fetch bootstrap ∥ proceso; apply en ese orden.
2. **Edición celda**: handler → actualiza row → `syncFacIvaMontosFromLines` → re-render fila/comprobante → autosave.
3. **Export**: `validateRows` → Copiar = preview de grilla al portapapeles (también en Odoo); Descargar = con `excel_user` preview, si no `POST /api/csv`; Import = `/api/odoo/import`.

---

## HTML / CSS

| Archivo | Rol |
|---------|-----|
| `static/html/index.html` | Shell: input proceso, botones (Copiar con menú con/sin encabezado → preview de grilla; Descargar CSV → import Odoo o preview excel), toggle Lista/Carrusel, nav carrusel, pestañas Edición/FacturIA (dev), `#tableWrap`, scripts. |
| `static/html/padron_excel.html` | UI padrón Excel/Sheets (clientes sin Odoo). `?embed=1&proceso=` para iframe FacturIA. Deep link UI principal: `/?excel_user=1&proceso=` (ver [padron-excel.md](padron-excel.md)). |
| `static/js/padronExcel/app.js` | Config fuentes (pub / spreadsheet_id+SA / upload), CRUD facturas, deep-link proceso → match. |
| `static/js/facturiaRaw/tab.js` | Pestaña **FacturIA** (solo `ui_env=dev`): `GET .../facturia-raw`. |
| `static/css/styles.css` | Layout tabla, modos embed, comprobante footer, combobox, chrome factura / toggle vista. Tokens de marca FacturIA (`#5DB35E`, navy `#0E1E35`, Inter) para encajar en el iframe del modal de integración Odoo. Montos, precios, cantidades e IVA % de la grilla usan `--num-size` (13px); el pie usa `--num-size-footer` (14px). |

**Scroll / pies fijos**

| Contenedor | Scroll | Qué queda fijo |
|------------|--------|----------------|
| `.tableScroll` | **vertical** (lista) con `max-height` | badges + toggle vista + **Total del proceso** (`.footerBar` fuera del scroll) |
| `.comprobanteTableMount` | horizontal por tarjeta (barra nativa **ocultada**) | header OC / chrome factura + pie del comprobante |
| `#tableHScroll` | espejo horizontal sticky **siempre visible** debajo de `.tableScroll` (sync `scrollLeft` en **todos** los mounts; ancho = max `scrollWidth`) | — |
| Carrusel | un `.comprobanteCard--factura` | nav `#carouselNav` fuera del scroll |

En embed/deep-link: `html/body` con `overflow: hidden` + flex; solo scrollea `.tableScroll` en vertical. El Total del proceso y el scroller horizontal sticky quedan siempre visibles abajo de la tarjeta. En **Ampliar** (`view-expanded`) el sticky horizontal también debe permanecer visible (no ocultar `#tableHScroll` con el chrome).

Cache bust: `routes.root()` reemplaza `?v=` con mtime de `styles.css`.

---

## Paridad con Python

| Tema | JS | Python |
|------|-----|--------|
| Modo tax | `comprobanteTax/totals.js` | `core/comprobante_tax.py` |
| Fixtures | `tests/js/comprobante_tax.test.mjs` | `tests/test_comprobante_tax.py` |
| Paridad cruzada | — | `tests/test_js_python_parity.py` |

Al cambiar fórmulas fiscales, actualizar ambos lados y `tests/fixtures/tax_scenarios.json`.

---

## URL útiles

| Query | Efecto |
|-------|--------|
| `?proceso=12345` | Auto-carga al iniciar |
| `?empresa=N` | Filtra proceso MySQL |
| `?odoo_profile=aliare` | Perfil Odoo |
| `?odoo_cloud=1` | Equivalente sudata |
| `?embed=1` | CSS compacto para iframe |
| `?import_id=&token=` | Callback FacturIA (`process_erp_imports`); tras **Importar a Odoo** se notifica el webhook |
| Pestaña **FacturIA** | Solo si bootstrap `ui_env=dev` (staging / `PROCESS_SCHEMA` con `staging`) — JSON crudo `GET /api/proceso/{n}/facturia-raw` |
