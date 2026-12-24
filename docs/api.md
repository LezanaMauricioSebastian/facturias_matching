# API REST

Base URL local: `http://localhost:8080`. Router compuesto: `api/routes.py` (`route_meta` + `route_odoo` + `route_proceso` + `route_padron_*` + `route_holistor`).

## Parámetros comunes

Muchos endpoints aceptan:

| Parámetro | Ubicación | Descripción |
|-----------|-----------|-------------|
| `odoo_profile_test` | query / body | `default`, `aliare`, `sudata` |
| `perfil` | query | Alias de `odoo_profile_test` |
| `odoo_cloud` | query / body | `1` / `true` → fuerza perfil `sudata` |
| `empresa` | query / body | Filtro `company_id` en MySQL |

El perfil activo queda en contexto via `odoo_profile_context` y afecta catálogo, padrón, resolución de tax ids e import.

**Aliare / Sudata:** sin `odoo_profile_test` correcto, los ids de IVA en la UI no coinciden con Odoo (ej. 21 % → id Dinner 63 vs Aliare 65). Usar siempre `?odoo_profile_test=aliare` en la URL de la app y en el body/query del import. El parámetro legacy `odoo_profile` se ignora.

---

## Página y configuración

### `GET /`

Sirve `static/html/index.html` con cache-bust de CSS/JS.

### `GET /api/metadata`

Metadata estática de la app (columnas, flags de perfil). Ver `build_metadata_payload()`.

**Respuesta**: JSON con headers, perfiles soportados, etc.

### `GET /api/bootstrap`

Carga inicial de la UI: metadata + opciones (sin padrón completo). Reusa el catálogo Odoo en memoria (`ODOO_CATALOG_CACHE_TTL`, default 600s) con **stale-while-revalidate**: si el cache expiró, responde con el catálogo viejo y refresca en background. Cold start (sin cache) sigue pegándole a Odoo (partners paginados + products/journals/…). Partners recién creados: búsqueda live `GET /api/partners/search` al tipear en Proveedor, o `?refresh=1` en bootstrap para forzar re-fetch.

**Catálogo en matching:** `GET /api/proceso` usa `get_catalog`. Con cache **fresco** (TTL) responde **sin RPC a Odoo** (ni `db_exist`/probe ni refresh) — así el 2º proceso no se cuelga si Odoo está ocupado tras el primero. Cache vencido → stale + refresh background. Sin cache → fetch síncrono. `ODOO_CATALOG_FORCE_ON_MATCH` ya no bypasea el TTL (partners nuevos: búsqueda live). En Dinner/Sudata el listado de proveedores incluye `supplier_rank > 0` y contactos con CUIT. Si el CUIT de la factura no está en ese cache, el matching lo busca live y lo suma al catálogo en memoria. El CUIT gana al nombre; un fuzzy no asigna un partner con otro CUIT.

**Query**: `empresa`, `perfil`, `odoo_profile_test`, `odoo_cloud`, `refresh`

`number_format` sale de la tabla `settings` de esa `empresa` (`number_decimal_sep` / `number_thousands_sep`). Sin `empresa` o sin fila: punto decimal y sin miles.

**Respuesta**:
```json
{
  "metadata": { },
  "options": { "proveedores": [], "journals": [], ... },
  "odoo_profile": "default",
  "number_format": { "decimal": ".", "thousands": "" }
}
```

### `GET /api/partners/search`

Búsqueda **live** de proveedores en Odoo (`name` / CUIT). Complementa el catálogo precargado (Central Ticket tiene decenas de miles de contactos). En la UI de Proveedor el resultado remoto es **autoritativo** para el dropdown (≥2 chars); el catálogo en memoria se actualiza con esos hits y se podan coincidencias locales ausentes cuando `count < limit` (resultado completo).

**Query**: `q` (mín. 2 chars), `limit` (1–100), más los params de perfil/`empresa` habituales.

**Respuesta**:
```json
{ "query": "dan alan", "count": 1, "proveedores": [ { "id": 7, "name": "GORDON DAN ALAN", "vat": "20-41316809-1" } ] }
```

### `GET /api/products/search`

Búsqueda **live** de productos (`name` / `default_code`).

**Query**: igual que partners (`q`, `limit`, perfil/`empresa`).

**Respuesta**:
```json
{ "query": "mozzarella", "count": 1, "productos": [ { "id": 900, "name": "LAC-MOZARELLA", "code": "LAC-MOZ" } ] }
```

### `GET /api/accounts/search`

Búsqueda **live** de cuentas (`name` / `code` / `id`).

**Respuesta**:
```json
{ "query": "147", "count": 1, "cuentas": [ { "id": 147, "name": "Compra de mercadería", "code": "…" } ] }
```

### `GET /api/options`

Opciones para comboboxes.

**Query**: `padron=true` para cargar listas grandes desde DB (lento). Pasar `empresa` (y perfil si aplica): sin `empresa` el fallback puede ser otro Odoo/Postgres y pisar el catálogo del bootstrap.

---

## Odoo

### Health checks

`GET /api/odoo/health`, `…/health/import`, `…/health/credenciales_db` y `POST …/health/credenciales`: ver **[api-health.md](api-health.md)** (respuestas **sin** `uid`).

### `POST /api/odoo/import`

Importa filas a Odoo TEST.

**Body**:
```json
{
  "rows": [ { "...": "fila" } ],
  "skip_duplicates": true,
  "update_taxes_if_exists": true,
  "target_state": "draft",
  "empresa": "optional",
  "odoo_profile": "aliare",
  "import_id": 12,
  "token": "callback_token_de_facturia"
}
```

`target_state`: `draft` (defecto, etiqueta UI **Borrador**, no publica) o `posted` (etiqueta UI **Registrado**). Con `posted`, `import_rows_to_odoo` llama `account.move.action_post` **después** de `sync_move_taxes_from_group` y solo si ese comprobante no tuvo error de sync. Otro valor, o la ausencia del campo, equivale a `draft`. Si `action_post` falla, el comprobante queda en borrador y el mensaje entra en `errors` (*«Factura sincronizada pero no se pudo registrar»*).

`import_id` + `token` son opcionales: vienen del deep-link FacturIA (`?import_id=&token=`) tras `GET /api/process/{id}/erp-import/init`. Si están presentes, al terminar el import Odoo la app hace `POST` al webhook FacturIA (`/api/erp-imports/webhook`) para marcar el `process_erp_imports` como completed/failed. Ver [api.md § Callback FacturIA](#callback-facturia-erp-imports).

**Respuesta**: resumen por factura (creada, duplicada, errores, tax sync). Ver [import-odoo/](import-odoo/README.md). Puede incluir `facturia_webhook` con el resultado del callback.

### `POST /api/partners`

Crea un `res.partner` en Odoo. Solo perfil **Aliare** (Central Tickets). Lo usa el combobox de Proveedor al elegir **Crear «nombre»**.

**Body**:

```json
{
  "name": "RAMASSOTTO FRANCO DAVID",
  "vat": "20-12345678-9",
  "empresa": "1",
  "odoo_profile_test": "aliare"
}
```

| Campo | Efecto |
|-------|--------|
| `name` | Obligatorio, al menos 2 caracteres (se colapsan espacios) |
| `vat` o `cuit` | Opcional. En la UI es el CUIT de la fila |
| `supplier_rank` | No se manda: el servidor lo fija en `1` |

**Respuesta**: `{ "id", "name", "vat?" }`.

Perfil distinto de `aliare`, nombre corto u Odoo que rechaza el alta → `400` con `detail`.

### `POST /api/products`

Crea un `product.product` comprable. Solo perfil **Aliare**. Lo usa el combobox de Producto al elegir **Crear «nombre»**.

**Body**:

```json
{
  "name": "Entrada show",
  "empresa": "1",
  "odoo_profile_test": "aliare"
}
```

El servidor arma `purchase_ok`, `type: consu` y `uom_id` / `uom_po_id` de la UM **Unidades** (si no está, **Units** / **Unidad** / **Unit**). Solo manda campos que existan en el tenant.

**Respuesta**: `{ "id", "name" }`. Mismos errores `400` que el alta de proveedor.

La fila **Crear** no aparece si el nombre coincide exactamente (sin distinguir mayúsculas) con una opción ya cargada. En Proveedor, además, espera a que termine `GET /api/partners/search`.

---

## Callback FacturIA (erp-imports)

FacturIA avisa al matching UI cuándo abrir el iframe (init) y el matching UI avisa de vuelta cuando el usuario pudo guardar en Odoo (webhook).

| Env | Base | Webhook |
|-----|------|---------|
| Staging (`PROCESS_SCHEMA=sudataco_staging`) | `https://facturia-staging.sudata.co` | `POST /api/erp-imports/webhook` |
| Prod (`PROCESS_SCHEMA=sudataco_facturia`) | `https://facturia.sudata.co` | `POST /api/erp-imports/webhook` |

Override: `FACTURIA_BASE_URL` o `FACTURIA_ERP_WEBHOOK_URL`.

**Staging abre producción:** el modal de FacturIA (`TemplateSelectorModal.vue`, `matchingUiHost`) apunta siempre a `matching-ui-odoo`. Ese servicio redirige (307, mismos parámetros) a `odoo-dev` las páginas `/`, `/static/miguitas.html` y `/static/padron_excel.html` cuando el `Referer` es `facturia-staging.sudata.co` (`api/staging_redirect.py`). Si el navegador no manda `Referer`, se abre producción. Tiene que estar desplegado en **producción**.

**Init (FacturIA, autenticado):** `GET /api/process/{process_id}/erp-import/init` → crea fila en `process_erp_imports` (`callback_token`) y abre el matching UI con `?import_id=&token=`.

**Webhook body** (matching UI → FacturIA):

```json
{
  "import_id": 12,
  "token": "…",
  "status": "completed",
  "comprobantes_importados": 1
}
```

Código: `facturia/erp_import_webhook.py`. El fallo del webhook **no** tumba el import Odoo.

El servidor MCP reusa este mismo contrato (`init_erp_import` + `import_id`/`token` en draft). Ver [mcp.md](mcp.md).

---

## Padrón

### `GET /api/padron/schema`

Columnas detectadas en la vista Postgres y mapping a campos lógicos.

### `GET /api/padron/odoo`

Muestra filas de padrón construido desde facturas Odoo (diagnóstico).

**Query**: `limit` (1–500)

---

## Proceso FacturIA

### `GET /api/proceso/{process_number}`

Carga filas para la UI.

**Query**: `empresa`, `regenerate=true` (ignora conversión guardada), perfil Odoo, `excel_user=1` (o alias `pepe=1`).

ARCA suele devolver `items: []`. El parse arma **una** fila por comprobante: cantidad `1`; Factura A precio = subtotal (IVA en `__fac_iva_monto`); Factura B / tique 109 precio = total. Las filas incluyen `__fac_subtotal`, `__fac_iva_monto` y `__fac_total` en la 1ª línea. Si hay conversión guardada con cantidad y precio vacíos y el JSON no tiene ítems usables, al cargar se completan esos montos; un precio ya editado no se pisa. Detalle: [guia-usuario.md](guia-usuario.md#solo-encabezado--1-línea).

Con `excel_user=1` (o `?pepe=1`): matching contra padrón Excel/Sheets (`force` refresh), sin Odoo/OC; siempre regenera desde `json_data`. Respuesta incluye `excel_user: true` y `excel_padron: { sheet_error, company_id }`. Deep link UI: `/static/?excel_user=1&proceso=N`. Ver [padron-excel.md](padron-excel.md).

**Respuesta** (campos principales):
```json
{
  "ok": true,
  "process_number": "123",
  "rows": [],
  "source": "saved | generated",
  "etiqueta_options": [],
  "purchase_matching": { "enabled": true, "comprobantes": [] },
  "conversion_id": 1,
  "saved_at": "...",
  "odoo_profile": "default",
  "excel_user": false
}
```

**Errores**: 503 MySQL no disponible; 400 conversión inválida o `json_data` vacío/corrupto en el proceso; 409 si no vino `empresa` y ese `process_number` existe en más de una compañía (el número es por empresa; la respuesta lista los `company_id`); 500 sin `json_data`.

### `GET /api/proceso/{process_number}/archivo`

Sirve el PDF/foto original del comprobante. La ruta sale de `json_data` (`facturas[i].json.archivo_original` o `factura.file_name`).

**Origen de bytes** (en orden):

1. **GCS** `gs://facturias-sudata/` (override `FACTURIA_GCS_BUCKET`):
   - staging (`PROCESS_SCHEMA` con `staging`): `conversion-staging/{company}/{process}/{file}` (fallback `conversion/…`)
   - prod: `conversion/{company}/{process}/{file}` (fallback `conversion-staging/…`)
   - si el basename no existe, también prueba espacio ↔ `_` (ej. `PATRICIO_ALEANDRI.pdf` ↔ `PATRICIO ALEANDRI.pdf`) y la forma mixta que conserva `_` entre dígitos (ej. `la_alemana_7_10.pdf` ↔ `la alemana 7_10.pdf`)
   - si sigue sin hallarse, lista la carpeta del proceso y matchea el basename ignorando espacios/`_`/mayúsculas y el sufijo de copia ` (N)` (ej. `uuid.pdf` ↔ `uuid (1).pdf`)
   - **última regla específica:** si bajo `conversion/{cid}/{pn}/` hay segmentos de más (parecen subcarpeta), los une con espacio y reintenta (`Bai/10_10.pdf` → `Bai 10_10.pdf`, caso user1 262)
   - si FacturIA apunta a un no-visual (p. ej. CSV ARCA) o el nombre no matchea, toma un PDF/foto de esa carpeta (único archivo, o el que mejor matchea el stem); si la carpeta está vacía, 404 con mensaje legible (sin volcar `gs://…`)
   - al normalizar el path, si `json_data` trae `conversion/{otra_empresa}/{pn}/…` y el proceso cargado es otra empresa, se reescribe al `company_id` / `process_number` correctos (evita mezclar user1 con otra compañía)
   - el `Content-Type` de respuesta prioriza magic bytes (JPEG/PNG/PDF/…) para que el panel muestre foto en `<img>` aunque GCS diga `octet-stream`
   - resolución GCS estable: `exists`+download por candidato, luego listado carpeta (match ` (N)` / CSV→PDF). Sin timeouts custom en el cliente GCS (colgaban el panel en “Cargando…”)
2. **HTTP** opcional vía `FACTURIA_FILE_URL_TEMPLATE` si GCS no encuentra el objeto.

**Errores al panel** (siempre mensajes fijos en español; el detalle GCS/MySQL queda en logs): 404 sin PDF/foto; 409 si el `process_number` existe en más de una empresa y no vino `empresa`; 502/503 si GCS o el fallback HTTP fallan.

**Query**: `comprobante_idx` (0-based), `empresa`

Las filas de `GET /api/proceso` incluyen `__fac_archivo` en la 1ª línea de cada comprobante cuando hay ruta.

**Auth GCS**: ADC del Cloud Run SA (`…-compute@developer.gserviceaccount.com`) con `roles/storage.objectViewer` en el bucket.

### `GET /api/proceso/{process_number}/facturia-raw`

**Solo staging/dev** (`PROCESS_SCHEMA` con `staging`, o `FACTURIA_UI_ENV=dev`). En prod responde **404**.

Devuelve el `json_data` crudo de FacturIA (sin conversión guardada), para la pestaña **FacturIA** de la UI.

**Query**: `empresa`

```json
{ "ok": true, "process_number": "89", "json_data": { }, "process_schema": "sudataco_staging" }
```

### `PUT /api/proceso/{process_number}/conversion`

Guarda ediciones (autosave de la UI).

**Body**:
```json
{
  "rows": [ ],
  "empresa": "optional",
  "odoo_profile": "optional"
}
```

### `POST /api/proceso/{process_number}/revert`

Borra conversión guardada y regenera desde `json_data` original.

### `POST /api/proceso/{process_number}/search-oc`

Busca y rankea OCs similares para un comprobante (bajo demanda desde el botón en UI). Guarda la conversión y devuelve `purchase_matching.oc_candidates_by_comprobante` poblado para ese comprobante, con `receipt_status_label` y `deliver_to`. Si la factura no tiene líneas de producto (p. ej. solo encabezado), igualmente lista las OCs del proveedor con score 0. Si el perfil no tiene Odoo configurado, responde 400 con un mensaje explícito en vez de devolver una lista vacía.

**Body**:
```json
{
  "comprobante_idx": 0,
  "rows": [ ],
  "empresa": "optional"
}
```

### `POST /api/proceso/{process_number}/select-oc`

Aplica una orden de compra elegida a un comprobante. `order_id: 0` = **Sin OC**: limpia vínculos y el flag de sobreescritura, pero conserva/reconsulta candidatos para que el selector quede disponible como «OC: Sin OC ▾». Ver [import-odoo/purchase-oc.md](import-odoo/purchase-oc.md#filtro-de-ocs-en-matching).

**Body**:
```json
{
  "comprobante_idx": 0,
  "order_id": 12345,
  "empresa": "optional"
}
```

### `POST /api/proceso/{process_number}/rematch-purchase`

Re-ejecuta matching OC sobre las filas actuales de un comprobante. Se llama al cambiar `partner_id`: limpia la selección anterior, invalida cache de purchase, consulta las OCs del nuevo proveedor y actualiza `oc_provider_has_ocs_by_comprobante`, por lo que el botón aparece/desaparece dinámicamente.

**Body**:
```json
{
  "comprobante_idx": 0,
  "rows": [ ],
  "empresa": "optional"
}
```

### `POST /api/proceso/{process_number}/rematch-uom`

Recalcula la UM al elegir o borrar `invoice_line_ids/product_id`, o al elegir otra UM a mano. Sin `uom_id` usa `uom_po_id` del producto (misma lógica que el matching automático). Con `uom_id`, re-escala desde qty/UM original de factura hacia esa UM (misma categoría).

**Body**:
```json
{
  "row_index": 0,
  "product_id": "620",
  "uom_id": "100",
  "row": { },
  "empresa": "optional"
}
```

`uom_id` es opcional.

**Respuesta**: `{ "ok": true, "row": { ...con __um_empresa_id... }, "uom": { ... }, "uoms": [ {"id": 1, "name": "Unidades"}, ... ] }`.

### `GET /api/proceso/{process_number}/product-uoms`

Lista UOMs de la categoría del producto **sin mutar** la fila (para abrir el selector con conversión ya guardada).

**Query**: `product_id` (requerido), `empresa`, `odoo_profile_test` opcionales.

**Respuesta**: `{ "ok": true, "product_id": "620", "uoms": [ {"id": 1, "name": "Unidades"}, ... ] }`.

---

## Export

### `POST /api/csv`

Genera CSV descargable formato import Odoo.

**Body**:
```json
{
  "rows": [ ]
}
```

**Respuesta**: `StreamingResponse` `text/csv`.

---

## Códigos de error frecuentes

| HTTP | Causa |
|------|-------|
| 400 | Payload inválido, `comprobante_idx` mal, conversión corrupta |
| 503 | MySQL no configurado o caído |
| 500 | `json_data` ausente o ilegible; error interno no capturado |

Detalle en JSON: `{ "detail": "mensaje" }` (FastAPI).

---

## Secuencia típica de la UI

```
GET  /api/bootstrap?odoo_profile_test=aliare
GET  /api/proceso/12345?odoo_profile_test=aliare
PUT  /api/proceso/12345/conversion        (repetido, debounced)
POST /api/odoo/import                     (o POST /api/csv)
```

---

## Padrón Excel

Página: `/static/padron_excel.html`. Detalle: [padron-excel.md](padron-excel.md).

| Método | Path | Uso |
|--------|------|-----|
| GET/PUT | `/api/padron-excel/config` | URL Sheets / `spreadsheet_id` + mapeo (`company_id`) |
| POST | `/api/padron-excel/upload` | Multipart `file` + `kind` (`proveedores` \| `productos` \| `formas_pago` \| `conceptos`) |
| GET | `/api/padron-excel/data` | Listas estructuradas del padrón |
| POST | `/api/padron-excel/preview` | Columnas y sample (URL pub o `spreadsheet_id` + SA) |
| POST | `/api/padron-excel/sheets` | URL/`spreadsheet_id` compartido al SA → lista de hojas (`title`, `gid`, `index`) |
| POST | `/api/padron-excel/sheets/row` | Primera fila (headers) de una hoja (`sheet_gid` y/o `sheet_title`). Alias: `/sheets/column` |
| GET | `/api/padron-excel/entrega` | Columnas del `export_template` para un proceso (`id_cliente`, `proceso`, `id_template`) + `is_dropdown` |
| GET | `/api/padron-excel/proceso/{n}` | FacturIA `json_data` → fuzzy match contra padrón actual (`force_refresh` default true) |
| POST | `/api/padron-excel/match` | `field`: `proveedor` \| `producto` \| `concepto` \| `forma_pago`; opcional `cuit`, `unidades_medida` |
| GET/POST | `/api/padron-excel/facturas` | CRUD de facturas con matching |
| GET | `/api/padron-excel/facturas/export/csv` | Export layout Gastos Pepe (`pepe_schema.PEPE_GASTOS_COLUMNS`) |
| POST | `/api/padron-excel/sheets/append` | Write-back filas a una pestaña elegida (`sheet_title`/`sheet_gid`); opcional `id_template` |
| POST | `/api/padron-excel/sheets/next-row` | **Solo lectura**: fila donde escribiría `/sheets/append` (mismos campos de pestaña, sin `rows`) |
| POST | `/api/padron-excel/gastos/append` | Alias: si no mandan pestaña, usa `gastos_sheet_gid` del padrón (Pepe) |
| GET | `/api/padron-excel/holistor/planes` | Lista planes de cuentas descubiertos desde `company_google_sheets_integrations` (o fallback local) con resumen (`cuentas_total`, `cuentas_imputables`, `ejemplos`, `cuentas_sistema`) |
| GET | `/api/padron-excel/holistor/plan-cuentas` | Busca cuentas del plan de `empresa` y/o `plan` (`company_id` opcional). Sin empresa o ambiguo: `needs_empresa` / `needs_plan` |
| POST | `/api/padron-excel/holistor/asientos` | Filas + opcional `padron_rows`, `empresa`, `plan`, `company_id` → asiento Holistor (`format`: `xlsx`\|`csv`\|`json`; `include_xlsx_base64` en json). Con `format=json` y `company_id`, las líneas y totales salen con el formato de números de esa empresa |

### `POST /api/padron-excel/sheets`

Body: `{ "url": "https://docs.google.com/spreadsheets/d/<id>/edit" }` o `{ "spreadsheet_id": "<id>" }`.

Respuesta: `{ "spreadsheet_id", "title", "source", "sheets": [{ "title", "sheet_id", "gid", "index" }] }`. `source` es `google` o `xlsx`. En un Excel subido a Drive (sin convertir), `gid` es el índice de la pestaña (`0`, `1`, …) y la lectura pasa por la Drive API.

### `POST /api/padron-excel/sheets/row`

Body: `{ "url"|"spreadsheet_id", "sheet_gid"?, "sheet_title"?, "skip_empty": true }`. Si no pasás hoja, usa la primera pestaña. Alias legacy: `/sheets/column` (misma respuesta).

Respuesta: `{ "spreadsheet_id", "sheet_title", "sheet_gid", "values": [...], "count" }` — celdas de la **fila 1** (headers).

### `POST /api/padron-excel/sheets/append`

Write-back genérico: el **front elige la pestaña** del Google Sheet. El `spreadsheet_id` sigue saliendo del padrón (`company_id`).

Body:

```json
{
  "company_id": 0,
  "sheet_title": "Gastos 2026",
  "sheet_gid": "541219037",
  "id_template": 123,
  "template_sheet": "Gastos",
  "rows": [
    ["diciembre", "San Juan", "QERCUS SA", "Alquiler", "28/12/2020", "$10.397,00", "", "", "Efectivo", "Gastos Fijos", "", "Pagado"]
  ]
}
```

- **Required:** `rows` (sin header); **`sheet_title` y/o `sheet_gid`**.
- **`id_template` (opcional):** pad/trim al # de columnas de esa plantilla (`export_templates`); `template_sheet` elige la hoja de la plantilla por nombre (si no, la primera). Respuesta `columns` = `header_label`s.
- Sin `id_template`: `n_cols` = largo máximo de las filas.
- Escribe **justo debajo** del bloque contiguo de datos de esa pestaña. En una Hoja nativa usa `values.update` (`USER_ENTERED`). Si el archivo de Drive es un `.xlsx`, agrega las filas en esa pestaña y reemplaza el mismo archivo: el cliente lo abre en el link de siempre.

Requiere SA + el archivo como **Editor** (Hoja o Excel). Alias: `POST /api/padron-excel/gastos/append` — si no mandan pestaña, usa `gastos_sheet_gid` del padrón (compat Pepe).

Respuesta: `{ "ok", "appended", "spreadsheet_id", "sheet_title", "sheet_gid", "updated_range", "start_row", "company_id", "id_template", "columns" }`.

### `POST /api/padron-excel/sheets/next-row`

**Solo lectura** (no escribe en Google, no guarda config, no invalida caches). Sirve para verificar en qué fila escribiría `/sheets/append` antes de enviar nada. Usa exactamente el mismo código que append (resolución de pestaña, lectura fresca con `force=True` y `find_next_gastos_row_1based`).

Body (mismos campos que append, sin `rows`): `{ "spreadsheet_id"|"sheet_url"?, "sheet_gid"?, "sheet_title"?, "company_id"?, "id_template"?, "template_sheet"? }`. Requiere `sheet_gid` y/o `sheet_title`. `id_template` fija `n_cols` (sin él, 12).

Respuesta: `{ "spreadsheet_id", "sheet_title", "sheet_gid", "header_row", "next_row", "last_data_row", "n_cols", "reference_columns", "source" }`. Todas las filas son 1-based; `header_row` es `null` si no se detecta el header (fallback: cualquier celda de las primeras `n_cols`). `reference_columns` = letras de Proveedor/Concepto (`{"proveedor": "C", "concepto": "D"}`): con header detectado, una fila cuenta como dato solo si alguna de esas dos tiene valor (ignora columnas con default como «Estado de Deuda»). `source`: `google` o `xlsx`.

### Entrega por template

`GET /api/padron-excel/entrega?id_cliente=&proceso=&id_template=`

Lee `export_templates` / `export_template_sheets` / `export_template_columns` del schema `PROCESS_SCHEMA` (`deleted_at` nulo; el template es de ese `company_id` o global). Matchea el proceso como `?excel_user=1` y devuelve solo las columnas del template.

`is_dropdown: true` si la columna apunta a una lista del Sheet o si el origen es un catálogo (`cabecera.proveedor.*`, `cabecera.concepto`, forma de pago, `items[].producto`, rubro, diario). `options` son los valores de `lookup_return_column`, o de `lookup_match_column` si el retorno viene vacío. La lista se lee del `spreadsheet_id` guardado en esa integración, aunque la fila tenga `deleted_at` (reconectar el Sheet crea otro id y deja el anterior borrado, con la misma URL). `is_active = 0` no lista. En cualquier columna con **Coincidir con**, la tilde `lookup_suggest` elige el modo. **Concepto / categoría:** tildado = IA primero (si no es exacta, se ajusta); destildado = fuzzy/historial. **Otras vinculadas (Sucursal, Forma de pago, Proveedor, …):** tildado = IA / matching / memoria; destildado = **no autocompleta** (celda vacía; el dropdown sigue). Si el texto de la factura ya es un valor de la lista (mayúsculas, acentos, S.A./S.R.L.), se usa ese: «EFECTIVO» es «Efectivo». Excepción: si **Coincidir con** es CUIT/CUIL/DNI, gana el documento (párrafo siguiente). Razón social no hereda el historial de otra empresa: «La Alemana» y «LA ALEMANA S.R.L» salen «La Alemana» si ese nombre está en la lista. «MERCADOLIBRE S.R.L» es «Mercado Libre». Una factura sin razón social queda vacía. Fecha, Monto, Fecha de pago y Observación se completan con la factura del proceso solo si ese origen trae valor, o si la columna no tiene origen y la tilde `lookup_suggest` está prendida. Sin tilde y sin origen, quedan vacías. Un total leído vacío no se inventa ni se copia a las líneas siguientes. La fecha sale en `DD/MM/YYYY`. Mes y Mes de pago son el mes en español de esa fecha. Forma de pago con tilde es un valor del padrón (memoria producto→forma / IA / fuzzy); sin tilde no se rellena sola.

**Coincidir con CUIT / CUIL / DNI / documento:** la clave de lookup es el CUIT de la factura (`proveedor.cuit`, `cuit_proveedor` o `cuit`), no la razón social de la columna Proveedor. Si ese documento está en el Sheet, el nombre de retorno gana aunque el OCR haya leído otra empresa (p. ej. CUIT de Demo Limpieza y nombre LA MADRID → Demo Limpieza). El nombre, el historial y la IA no pisan ese hit. Si el CUIT no está en la hoja, se sigue el flujo por nombre. El matching Excel por nombre (`match_proveedor_excel`) no cambia: un CUIT mal leído no pisa «La Alemana» cuando Coincidir con es el nombre. Tests: `test_cuit_match_uses_invoice_cuit_despite_other_razon_social`, `test_cuit_match_beats_listed_name_when_suggest_on`, `test_cuit_miss_falls_back_to_invoice_name`.

Si la hoja tiene columnas `items[]`, cada comprobante devuelve una fila por ítem y la cabecera se repite en esas líneas. **Coincidir con no abre filas.** La preview de Gastos es una fila por factura aunque Proveedor, Concepto o Forma de pago tengan lista: si devolvemos una fila por ítem, FacturIA alinea por posición, el mes muestra la fecha cruda y un total vacío muestra el monto de otra factura. Sin `items[]`, una fila por comprobante. `should_repeat=0` deja la cabecera cruda vacía desde la segunda línea de ítem. Si esa columna tiene `lookup_suggest`, el valor sugerido (matching Excel o lookup del Sheet) se llena en cada línea de ítem; si no hay match, queda vacía y no vuelve el origen crudo (el CUIT o la razón social).

`sheet_error` avisa si no se pudo leer el Sheet **y** no hay `sheets` útiles. Si el padrón company-level falla pero la proyección/lookups igual arman hojas, se loguea el soft error y `sheet_error` queda `null` (FacturIA no debe spamear toast). Para ver los templates de staging el server tiene que correr con `PROCESS_SCHEMA=sudataco_staging`.

#### Preview FacturIA (Gastos): una fila por factura

La pantalla **Previsualización de conversión** de FacturIA (plantilla `JM - Lodepepe - Gastos` y cualquier hoja sin columnas `items[]` y sin el layout de asiento) genera **una fila por comprobante**. El pie dice «N filas totales» y N es la cantidad de facturas, no de ítems. **Coincidir con no cambia eso.** Proveedor, Concepto, Categoría y Forma de pago pueden tener lista y la entrega sigue siendo una fila por factura.

Si la hoja tiene las columnas **Cuenta Cod**, **Debe** y **Haber** (plantilla Importar asiento de Holistor), la entrega no deja esas celdas vacías: arma el **asiento resumen por mes** (fin de mes, `HIVC` o el Tipo Cod estático, Debe de la cuenta de gasto + IVA, Haber proveedores). Una nota de crédito resta. Sin padrón `proveedor→cuenta` el neto va a la cuenta default de mercadería. El pie muestra la cantidad de líneas del asiento, no la de facturas. Debe y Haber se escriben con el formato de números de la empresa (`settings.number_decimal_sep` / `number_thousands_sep`); la respuesta también trae `number_format`. Ver [holistor-asientos.md](holistor-asientos.md).

Si esta API devuelve una fila por ítem, FacturIA alinea por posición contra sus N facturas. A partir de la segunda línea los valores se corren. Síntomas vistos en el proceso 262:

- **Mes** muestra una fecha (`07/10/2026`, `10/10/2026`) en vez del mes en español.
- **Fecha** no es la de esa factura, o queda vacía mientras la flecha muestra un `YYYY-MM-DD` de otro comprobante.
- **Monto** de un total leído vacío aparece con el importe de la factura siguiente (`914730.51`, `10500`), sin formato `$`.

Reglas de la celda (lo que tiene que devolver `/entrega`):

| Columna | Qué va en la celda |
|---|---|
| Mes / Mes de pago | Mes en español de esa fecha (`octubre`, `abril`). Nunca el string de la fecha. Vacío si no hay fecha. |
| Fecha | `DD/MM/YYYY` de `cabecera.fecha`. Un `YYYY-MM-DD` se normaliza al mismo día (`2026-04-04` → `04/04/2026`). No se reemplaza por `fecha_emision` ni por otra fecha. |
| Monto | Total de esa factura, formato `$46.084,91`. Total vacío → celda vacía. No se copia el subtotal del ítem ni el total de otra factura. |
| Fecha de pago | Solo si la columna tiene origen con valor, o si no tiene origen y `lookup_suggest` está prendido. En Lodepepe está apagado y sin origen: queda vacía. |
| Forma de pago | Con tilde: nombre del padrón. Si el texto no está en la lista, gana la **memoria por producto/concepto** de conversiones previas; si no hay, IA/fuzzy/historial. Sin tilde: no autocompleta. `AF05` / `CONTADO` sin match → vacía. |
| Sucursal / otras catálogo (no concepto) | Con tilde: IA/matching. Sin tilde: vacío (dropdown manual). Exacto del OCR si ya es un valor de la lista. |
| Concepto / categoría | Con tilde: IA. Sin tilde: historial + fuzzy (≥ 72). La celda nunca queda con un valor de otra lista. |
| Categoría gasto | Un valor de su lista (`CMV`, `Gastos Insumos`, …). No el concepto. El origen no es el de Concepto: si las dos columnas leen `cabecera.descripcion_linea_1`, la preview pinta el concepto en Categoría. Sin origen, el texto del ítem igual se usa para elegir. |

FacturIA pinta dos cosas distintas. El valor de la celda es el de esta API. La flechita de abajo es el texto crudo de la extracción. Si la celda viene vacía, la UI rellena el control con ese crudo: por eso un Mes vacío se ve como fecha y un Monto vacío se ve como `914730.51`. La forma de que la preview quede vacía es alinear las filas (una por factura) y no dejar el escalar vacío cuando el origen sí tiene valor.

Tests: `test_gastos_sin_items_no_desalinea_el_comprobante_siguiente`, `test_coincidir_con_no_abre_una_fila_por_item` en `tests/test_template_entrega.py`.

### Matching proceso FacturIA

`GET /api/padron-excel/proceso/{n}?empresa=&company_id=&force_refresh=1` — lee el `json_data` del proceso, fuerza refresh del Sheet/Excel y devuelve facturas matcheadas + padrón.

Iframe admin: `/static/padron_excel.html?embed=1&proceso={n}&empresa={id}`.

UI principal (misma grilla): `/static/?excel_user=1&proceso={n}&empresa={id}` → `GET /api/proceso/{n}?excel_user=1`. Env: `GOOGLE_SERVICE_ACCOUNT_JSON` (path o JSON) para Sheets privados.

---

## Miguitas Gastos

Página: `/static/miguitas.html?proceso=N[&empresa=]`. Detalle, mapeos y síntomas: [miguitas.md](miguitas.md). Requiere `MIGUITAS_EMAIL` / `MIGUITAS_PASSWORD` (cuenta Operador).

| Método | Path | Uso |
|--------|------|-----|
| GET | `/api/miguitas/health` | Login contra Miguitas; devuelve `rol` y `can_write` (solo rol Operador) |
| GET | `/api/miguitas/catalog` | Maestros (`proveedores`, `categorias`, `centros_costo`, `tipos_comprobante`, `alicuotas_iva`); `force=true` ignora cache. Con `MIGUITAS_EMPRESAS` exige `?empresa=` permitida |
| GET | `/api/miguitas/proceso/{n}` | Preview: por comprobante `payload`, `proveedor`, `tipo`, `categoria_id`, `centro_costo_id`, `issues`, `warnings`, `duplicate`, `importable`. No escribe. `use_history=false` omite el historial del proveedor |
| POST | `/api/miguitas/proceso/{n}/preview` | Mismo preview aplicando `comprobantes[]` (correcciones del operador por `index`) |
| POST | `/api/miguitas/import` | Body `{process_number, empresa?, confirm: true, only?: [index], comprobantes?: [{index, proveedor_id?, tipo_comprobante_id?, categoria_id?, centro_costo_id?, alicuotas_iva?, punto_venta?, numero?, fecha_emision?}]}` → `{ok, created[], skipped_duplicates[], errors[]}`. Sin `confirm=true` responde 400 |

Modo iframe FacturIA: `/static/miguitas.html?embed=1&proceso=N&empresa=E&import_id=&token=`.

Errores: empresa no habilitada (`MIGUITAS_EMPRESAS`) → 403; Miguitas no configurado → 503; error de la API de Miguitas (`401`/`403`/`422`/red) → 502 con el detalle.

## Extender la API

1. Agregar handler en `api/route_meta.py`, `route_odoo.py`, `route_miguitas.py` o `route_proceso.py` (facade `routes.py`).
2. Si usa Odoo: envolver con `_with_odoo_profile`.
3. Errores de dominio: `ProcessConversionError` → 400; `MySQLUnavailableError` → 503.
4. Documentar payload aquí y en el módulo de dominio que implementa la lógica.
