# Módulos Python (`src/facturia_matching/`)

Referencia archivo por archivo. Rutas relativas a `src/facturia_matching/`.

---

## Raíz del paquete

| Archivo | Rol |
|---------|-----|
| `main.py` | Crea `FastAPI`, CORS, monta estáticos, incluye `api.routes.router`. |
| `__init__.py` | Marcador de paquete. |

---

## `mcp/`

Servidor MCP para ChatGPT/Claude/Cursor. Doc de uso: [mcp.md](mcp.md).

| Archivo | Rol |
|---------|-----|
| `server.py` | Registra las tools y deja ASGI/OAuth/`main`. `POST /mcp` valida Bearer contra `PUBLIC_BASE_URL/mcp` y `*.run.app/mcp`; 401 loguea `reason=` sin el token. `build_streamable_http_app` para Claude web. Entry `main` / `facturia-mcp` (`stdio` o `streamable-http`). |
| `oauth_as.py` | AS OAuth 2.1: PKCE, DCR/CIMD, tokens HMAC, `PUBLIC_BASE_URL` / `FACTURIA_MCP_PUBLIC_URL`. |
| `tools_search.py` | `tool_odoo_health`, `tool_search_proveedor`, `tool_search_producto`, `tool_search_cuenta`. |
| `tools_preview.py` | Tool de preview y menú de destinos. |
| `tools_assign.py` | Tools que editan el preview: línea, cabecera, cuenta, cuentas faltantes. |
| `tools_confirm.py` | Init ERP, confirmación e import de borradores a Odoo. |
| `preview_store.py` | Acceso compartido de esas tools al store, la API y las filas del proceso. |
| `tools_upload.py` | Prepare/upload/wait de factura y `start_arca_process`. |
| `tools_miguitas.py` | `tool_preview_miguitas` / `tool_import_miguitas` (destino Miguitas Gastos; llaman `api/route_miguitas.py` en proceso). Ver [miguitas.md](miguitas.md). |
| `tools_holistor.py` | `tool_list_holistor_planes`, `tool_select_holistor_plan`, `tool_export_holistor_asientos`, resolución de plan activo en sesión MCP. |
| `api_client.py` | HTTP contra matching UI (`FACTURIA_MATCHING_URL`). En loopback llama las rutas en proceso (lectura, conversión, import, CSV, planilla, Holistor, búsquedas). |
| `facturia_client.py` | HTTP FacturIA: `POST /api/process`, `POST /api/process/arca`, `GET /api/arca`, `GET /api/process/{id}/erp-import/init`. |
| `holistor_download.py` | Link firmado: el `GET` reconstruye y descarga el Excel. |
| `preview.py` | **`build_match_preview`**: resumen legible + gaps por comprobante. |
| `preview_table.py` | `tabla_markdown` (vista mes / plano), con el formato de números de la empresa de la sesión. |
| `preview_gaps.py` | Datos faltantes según el destino. |
| `preview_otros.py` | Otros impuestos: etiquetas, slots de monto, normalización para Odoo. |
| `preview_destinations.py` | Destinos, alias y paso siguiente. |
| `preview_catalog.py` | Helpers de filas y etiquetas de catálogo. |
| `confirm.py` | Preview + HMAC `confirmation_token` portable (multi-instancia) + `import_id`/`token` erp. |
| `__main__.py` | `python -m facturia_matching.mcp`. |

Con `FACTURIA_MCP_HTTP=1`, `main.py` monta `/mcp`. Extra: `mcp` (`pip install -e '.[mcp]'`).

---

## `api/`

| Archivo | Rol |
|---------|-----|
| `routes.py` | Facade: compone `route_meta` + `route_odoo` + `route_miguitas` + `route_proceso` + `route_padron_config` + `route_padron_sheets` + `route_padron_facturas` + `route_holistor`. |
| `route_miguitas.py` | `/api/miguitas/*`: health, catálogo, preview e import (`POST /api/facturas` de Miguitas). Ver [miguitas.md](miguitas.md). |
| `profile.py` | `_resolve_request_odoo_profile`, `_with_odoo_profile`, `_public_health_payload`. |
| `proceso_response.py` | `_build_proceso_response`, `_handle_process_load_errors` (MySQL→503 / conversión→400). |
| `route_meta.py` | `/`, metadata, bootstrap, options, padrón, CSV. **`POST /api/partners`** y **`POST /api/products`**: alta en Odoo solo si el perfil activo es Aliare (`odoo/catalog_create.py`). |
| `route_odoo.py` | Health Odoo + `POST /api/odoo/import` (`target_state` `draft` \| `posted`; callback FacturIA erp-imports si hay `import_id`/`token`). |
| `route_proceso.py` | `/api/proceso/*` (load, archivo, OC, UM, conversion, revert). `/archivo` mapea GCS/MySQL/`AmbiguousProcessError` a mensajes fijos (sin `gs://`). |
| `route_padron_config.py` | `/api/padron-excel/*`: config (pub o `spreadsheet_id`+SA), upload CSV/XLSX, datos, preview de hoja, `invalidate-cache`. |
| `route_padron_sheets.py` | `/api/padron-excel/*`: listar hojas / fila 1 (headers), `sheets/append`, `sheets/next-row`, `gastos/append`, `entrega`. |
| `route_padron_facturas.py` | `/api/padron-excel/*`: match, CRUD facturas, export CSV, `GET /proceso/{n}`. |
| `route_holistor.py` | `/api/padron-excel/holistor/*`: planes, plan de cuentas, asientos (`export_holistor_asiento_parts`, que también usa el MCP). |
| `__init__.py` | Vacío / export mínimo. |

**Funciones clave:**

- `_with_odoo_profile()` (`profile.py`) — context manager por request.
- `_build_proceso_response()` (`proceso_response.py`) — envuelve filas con `build_output_rows`, metadata de conversión y purchase matching.

---

## `core/`

| Archivo | Rol |
|---------|-----|
| `row_contract.py` | Constantes de las claves de fila (`invoice_line_ids/…`, `__fac_*`, OC, `__solo_encabezado`) y `UiRow`. `otros_impuesto_key` / `otros_impuesto_monto_key`. Espejo JS: `static/js/core/rowKeys.js`. |
| `catalog.py` | **`get_catalog`**: el de `odoo`, con los rubros del padrón Postgres como respaldo si el tenant no tiene `x_rubros`. |
| `load_session.py` | **`load_process_rows`**: lee el perfil del request y delega en `load_session`. Orquestación de la sesión (`profile` y `empresa` explícitos). Camino guardado y camino generado. El match de proveedor queda en el parse. En conversión guardada, `backfill_empty_header_line_amounts_from_process` completa cantidad/precio de líneas ARCA vacías sin pisar ediciones. |
| `saved_row_remap.py` | **`remap_saved_rows_to_catalog`**: al abrir conversión guardada, actualiza IDs de producto/tipo doc/etc. si el catálogo cambió. Partner: CUIT de la factura (incluye lookup live si no está en cache). Si el `partner_id` guardado tiene otro CUIT, se reemplaza o se limpia. |
| `process_rows.py` | **`build_process_rows`**: arma las filas sin I/O a partir de `ProcessSources` / `ExcelSources`. Se testea con fakes, sin `patch`. |
| `process.py` | **`parse_process_json`**: JSON FacturIA → filas; matching proveedor/cuenta/diario/tipo doc; aplica **memoria de cabecera** (diario/cuenta/rubro desde conversiones pasadas del mismo partner) sobre el fuzzy del padrón; aplica impuestos padrón. Si `items` está vacío o es un placeholder, una línea con monto de encabezado (A: subtotal; B/109: total). `apply_purchase=True` (default) enriquece OC antes de sanitizar. **`build_output_rows`**: ordena columnas para UI. **`attach_facturia_item_quantities`**, **`backfill_fac_iva_montos_from_process`**, **`backfill_empty_header_line_amounts_from_process`**. |
| `options.py` | Opciones para comboboxes: desde Odoo catalog y/o Postgres (`get_options`, `build_metadata_payload`). **`otros_impuestos_options_from_odoo`**: **todos** los `account.tax` del tenant (orden alfabético; EN→ES para Internal/Other taxes). |
| `constants.py` | `OUTPUT_HEADERS`, headers CSV, columnas purchase, `append_purchase_columns`. |
| `__init__.py` | Re-exports si aplica. |

---

## `domain/`

Cálculo puro, sin base de datos, red ni configuración (lo controla `tests/test_layers.py`).

| Módulo | Responsabilidad |
|--------|-----------------|
| `amounts.py` | Parseo de montos FacturIA (`parse_amount_loose`, `_sanitize_hybrid_amount_string` para híbridos tipo `350.0,00`); **`format_fac_amount_for_ui`** (coma decimal sin miles, evita que `15.175` se lea como 15175); `fac_header_amount_str`, percepciones, qty/price; **`fac_empty_items_qty_price`** / **`fac_items_need_header_amount_fallback`** (ARCA sin ítems); **`missing_fac_otros_assignments`** (paridad JS; bloquea import si IIBB/… sin label). |
| `comprobante_tax.py` | Modos `line` / `header` / `mixed`; totales por comprobante; **`fac_iva_montos`** / **`_explicit_fac_iva_montos`** (parseo es-AR del JSON del pie; en `header` con una alícuota usa `__fac_iva_monto` aunque el precio de línea no cierre con el %); `sanitize_inflated_line_amounts`; **`propagate_single_footer_iva_to_lines`** (un solo IVA en el pie → `iva_pct` en líneas vacías); **`reconcile_fac_iva_for_import`** (no recalcula desde líneas si hay pie en header/mixed). **Debe parity con JS** (`ivaBreakdown.js`, `rows/totals.js`, `migration.js`). |
| `number_format.py` | Separadores decimal/miles de FacturIA: **`normalize_number_format`**, **`format_amount`**, **`format_money`**, **`parse_display_amount`**. Default sin ajuste: punto decimal y sin miles. |
| `iva_options.py` | `IVA_OPTIONS`, `IVA_SPECIAL_OPTIONS`: alícuotas que ofrece la UI. |

---

## `padron/`

| Archivo | Rol |
|---------|-----|
| `fiscal/postgres.py` | Cache de vista padrón; `detect_padron_fields`; **`match_proveedor`** (fuzzy CUIT/nombre); `get_table_columns`. Respeta `PADRON_SOURCE` y orden Odoo-first en Aliare/Sudata. |
| `fiscal/odoo.py` | **`build_padron_rows_from_odoo`**: últimas facturas proveedor → filas estilo padrón (rubro, cuenta, diario). |
| `excel/excel.py` | Fuzzy padrón Excel: **`match_proveedor_excel`** (nombre sin S.A./S.R.L. si es fuerte → CUIT exacto → fuzzy razón/fantasía), **`match_producto`** (nombre + UoM), concepto/forma de pago. El paquete `excel/__init__.py` reexporta estas funciones. |
| `excel/excel_match.py` | **`match_excel_invoice`**. La ruta HTTP lo llama y deja `_match_invoice` como alias. |
| `excel/excel_user.py` | Flags `?excel_user=1` / alias `?pepe=1` (+ `gastos_columns` Pepe). |
| `excel/pepe_schema.py` | Layout hardcodeado hoja Gastos Pepe (`PEPE_GASTOS_COLUMNS`, export CSV). |
| `holistor/plan_integrations.py` | Qué planes hay: `company_google_sheets_integrations` (Sheets FacturIA) con cache TTL (`HOLISTOR_PLAN_CACHE_TTL`, default 300s), exclusiones y fallback a `integrations.json`. **`list_planes`**. |
| `holistor/plan_selection.py` | Qué plan aplica a un pedido (**`resolve_plan_selection`**) y qué preguntar si falta o es ambiguo. |
| `holistor/plan_source.py` | Contenido del plan: Sheets / Drive / CSV local (**`materialize_plan`**) e invalidación (`invalidate_plan_cache`). |
| `holistor/plan_rows.py` | Lee y normaliza filas del plan; cuenta por código, alias o rol (`role_code`). |
| `holistor/plan_search.py` | Búsqueda multi-término insensible a tildes (`suggest_codes_multi`). |
| `holistor/plan_summary.py` | `summarize_plan`: `capitulos`, `cuentas_frecuentes`, `cuentas_sistema_detalle`. |
| `holistor/holistor_asientos.py` | Asiento resumen mensual (dominio): padrón, montos, notas de crédito, balance. |
| `holistor/asientos_export.py` | Serialización: XLSX de Importar asientos, CSV y payload de vista previa. |
| `excel/template_entrega.py` | Proyecta columnas de un `export_template` (`source_value`) sobre el match Excel. `is_dropdown` en sugerencia (`lookup_suggest`) y en proveedor, concepto, forma de pago, producto, rubro y diario. Una fila por ítem solo si hay columnas `items[]`. Coincidir con no abre filas: Gastos es una fila por comprobante. **Coincidir con CUIT/CUIL/DNI:** `_cell_value` usa el CUIT de la factura y el nombre de la lista gana aunque la razón social OCR esté en la misma lista. `should_repeat=0` deja vacía la cabecera cruda desde la 2ª línea de ítem; un hit de `lookup_suggest` se repite en cada ítem. Fecha en `DD/MM/YYYY` (no se cambia por otra). Mes / Mes de pago = mes en español. Monto de un origen vacío no se inventa ni se repite. Sin tilde `lookup_suggest` y sin origen, Fecha/Monto/Fecha de pago quedan vacías. Plantilla Holistor (Cuenta Cod + Debe + Haber): Debe/Haber con el formato de números de la empresa. |
| `excel/column_suggest.py` | Cualquier columna con Coincidir con. Texto de factura ya listado → wire exacto. **Coincidir con CUIT/CUIL/DNI:** usa el CUIT de la factura y ese hit gana al nombre OCR, historial e IA. **Concepto / categoría:** sin tilde = historial Gastos + fuzzy; con tilde = IA (ajusta al más cercano si hace falta). **Otras vinculadas (Sucursal, Forma de pago, …):** sin tilde = no autocompleta (celda vacía; dropdown manual); con tilde = IA / matching / memoria. **Concepto `static` vacío:** `_raw_for` no hereda descripción de ítem/cabecera; con tilde DeepSeek igual corre con `descripciones`/proveedor como contexto. Sin proveedor ni ítems, queda vacío. Un valor de otra lista se ajusta a la de esa columna. **Forma de pago:** con tilde, tras el concepto decidido aplica `template_sheet_memory` (producto→forma). Razón social: el nombre de la factura gana sobre el historial de otro proveedor, salvo lookup por CUIT. |
| `excel/template_lookup.py` | Listas del spreadsheet guardado en la integración (`spreadsheet_id` + pestaña). Si `lookup_return_column` viene vacía, la lista es `lookup_match_column`; si viene otra, el match es por la primera y se devuelve la segunda (CUIT → nombre). La clave CUIT sale de `invoice_document_id` (CUIT de la factura), no de la razón social. `deleted_at` en la fila no vacía la lista: reconectar el Sheet crea otro id pero el id viejo sigue apuntando al mismo archivo. `is_active = 0` sí la apaga. Forma de pago sin match (score 0) no se sugiere: no se copia el texto de la extracción. |
| `excel/sheet_client.py` | Service account (`GOOGLE_SERVICE_ACCOUNT_JSON`), parseo de URL y HTTP a Sheets API / Drive API (meta, download, upload del mismo archivo). |
| `excel/drive_xlsx.py` | `.xlsx` en Drive (Sheets API 400 «Office file»): baja el libro, lee pestañas (`gid` = índice) y, al escribir, edita esa pestaña y vuelve a subir el mismo archivo. |
| `excel/google_sheets.py` | Operaciones de pestaña: export CSV, listar hojas, fila 1, `update_rows` / `append_rows` / Enviar al Sheet. Si el archivo es `.xlsx`, delega en `drive_xlsx`. |
| `excel/process_to_invoice.py` | FacturIA `json_data` → dicts tipo InvoiceInput para match Excel. |
| `excel/sheet_loader.py` | Fetch CSV pub o privado; parse CSV/XLSX; mapeo filas → proveedores/productos. |
| `excel/catalog_excel.py` | Arma el padrón estructurado desde config (URL + archivos subidos). |
| `excel/padron_config_store.py` | JSON en `data/padrones/` (mapeo, URL, paths de upload). |
| `excel/excel_store.py` | JSON de facturas cargadas en la UI Excel (`data/facturas_excel.json`). |
| `fiscal/taxes.py` | Padrón fiscal PG; **`match_padron_taxes`**, **`apply_padron_taxes_to_row`** (solo slot 1 en UI; `_padron_other_tax_ids` para import). |
| `__init__.py` | Marcador. |

`excel/excel_concepts.py`, `excel/gastos_history.py` y `excel/concept_ai.py` (sugerencia de concepto por IA) completan el subpaquete. Sheets está partido en `sheet_client` (auth y HTTP), `drive_xlsx` (el `.xlsx` de Drive) y `google_sheets` (pestañas y append).

La raíz de `padron/` no tiene módulos: se importa siempre desde `padron.fiscal`, `padron.excel` o `padron.holistor` (los shims de compatibilidad `padron/<nombre>.py` se eliminaron).

---

## `odoo/`

| Archivo | Rol |
|---------|-----|
| `env.py` | Perfiles, URLs, DB name resolution, `build_odoo_*_config`, `get_conversion_template_id`, flags `is_odoo_aliare_profile`, `uses_odoo_padron_first`, idioma RPC `resolve_odoo_lang` (env → primer idioma instalado de `ODOO_LANG_CANDIDATES` → default por perfil). |
| `catalog_create.py` | Alta Aliare: **`create_supplier_partner`** (`name`, `supplier_rank=1`, `vat` opcional) y **`create_purchase_product`** (`purchase_ok`, UM Unidades). **`supplier_partner_vals`**, **`product_create_vals`**, **`pick_unidades_uom`**. Otro perfil → `CatalogCreateError`. |
| `tax_catalog.py` | Catálogo `account.tax` e IVA: `get_tax_id_by_name`, `resolve_tax_label_to_id`, `resolve_iva_tax_id_for_pct`, `get_purchase_iva_taxes`. |
| `row_tax_ids.py` | Ids de impuesto de una fila para CSV e import: **`build_csv_tax_ids_dot_id`**, `tax_id_for_csv_export`, `build_csv_additional_taxes`. |
| `catalog.py` | **`get_catalog`** (recibe `rubro_fallback`; el resto de la app usa `core/catalog.py`; cache TTL `ODOO_CATALOG_CACHE_TTL`, default 600s): single-flight por perfil; RPCs independientes en paralelo (partners, products, journals, accounts, docs, rubros). Partners en **páginas** (ya no tope duro 20k). `invalidate_catalog_cache`. Cache **fresco** → return sin RPC (ni probe); TTL expirado → stale + refresh background; sin cache → probe + sync. `force` no bypasea TTL. Perfil **aliare** (Central Ticket): todos los contactos; union extra de `supplier_rank > 0` **solo** si el listado se truncó. Dinner/Sudata: `supplier_rank > 0` **o** `vat` cargado (proveedor de factura con rank 0). **`ensure_catalog_partners_for_cuits`**: si el CUIT de la factura no está en el cache, lookup live y merge. Reexporta `catalog_resolve`. |
| `catalog_resolve.py` | Resolve (`resolve_partner_id`: CUIT primero; fuzzy de nombre **no** asigna un partner con otro CUIT) y búsqueda live (`search_partners_by_query`, `find_partner_by_cuit`, `search_products_by_query`, `search_accounts_by_query`). |
| `request_context.py` | `contextvars` para `odoo_profile` / `empresa`. Catálogo de taxes Odoo: invalidar **solo** al cambiar profile/empresa (no en cada request). |
| `api.py` | Conexión XML-RPC/JSON-RPC: `get_odoo_uid` (cache de uid si login es email), `odoo_search_read`, `get_active_odoo_config`, health checks, `odoo_model_field_names` / `odoo_available_fields` (campos existentes por tenant+modelo: pedir uno inexistente falla el `search_read` completo). |
| `document_types_i18n.py` | Normalización de etiquetas de tipos de comprobante latam; **`is_credit_note_doc_type_name`**. |
| `import_/` | Paquete de import a Odoo. **Documentación:** [docs/import-odoo/](../docs/import-odoo/README.md). Submódulos: `_utils`, `rows`, `purchase`, `taxes`, `planning`, `move_lines`, `sync`, `create`; `__init__.py` reexporta API pública. |
| `purchase_matching/` | Paquete (antes un solo `.py`). **`enrich_rows_with_purchase_data`**, **`search_oc_candidates_for_comprobante`**, **`apply_oc_selection`**, **`rematch_comprobante_purchase`**, **`apply_product_uom_to_row`**, **`list_uoms_for_product`**: fuzzy match factura ↔ PO + UM + aprendizaje (`company_id`). En carga inicial (`fetch_candidates=False`) limita OCs a `ODOO_PO_ENRICH_ORDER_LIMIT` (default 100); header-only sin OC guardada usa `partner_has_confirmed_pos` (limit=1). Búsqueda completa on-demand vía `search-oc`. Submódulos: `_util`, `uom`, `uom_ai` (DeepSeek), `scoring`, `oc`, `match` (enrich/search/rematch), `match_row` (`match_invoice_row`, reexportado por `match.py`). Docs: [import-odoo/purchase-matching.md](import-odoo/purchase-matching.md), [purchase-matching-modulos.md](import-odoo/purchase-matching-modulos.md). |
| `__init__.py` | Marcador. |

---

## `persistence/`

| Archivo | Rol |
|---------|-----|
| `back_check.py` | **`get_process`**: lee MySQL `process` por `process_number` (+ `empresa`); **ignora bajas lógicas** (`deleted_at IS NULL`). Cursor **buffered** y probe `id`/`company_id` antes del `SELECT *`: el mismo número en varias empresas sin filtro lanza `AmbiguousProcessError` (HTTP 409), no un 500 de `Unread result found`. Si no se puede conectar, `MySQLUnavailableError` (HTTP 503, «No se pudo conectar a MySQL. Probá de nuevo en unos segundos.»). Otras excepciones: `ProcessTableError`. |
| `process_conversions.py` | CRUD: **`save_conversion`**, **`delete_conversion`**, **`get_saved_conversion`**, **`infer_otro_impuesto_indices`**, **`_strip_empty_extra_otro_impuesto_slots`**. La plantilla llega siempre por argumento (`ConversionTemplate` o `template_id`), armada con `odoo.env.conversion_template()`. Tabla `process_conversions` + FK `export_templates`. |
| `conversion_template.py` | **`ConversionTemplate`**: id, nombre y perfil con que se guarda una conversión. |
| `export_template_store.py` | **`load_export_template`**: `export_templates` + hojas + columnas (`deleted_at` nulo, mismo `company_id` o template global). |
| `number_format_settings.py` | Lee `settings` (`class=Facturia`, `number_decimal_sep` / `number_thousands_sep`) por `company_id`. Cache 10s. Sin fila o sin MySQL: default FacturIA. |
| `product_label_memory.py` | Tabla `product_label_memory` en `PROCESS_SCHEMA` (staging/prod). **`MemoryChoice`**, **`ensure_product_label_memory_table`**, **`upsert_product_memory_choices`**, **`build_memory_index_for_company`** / **`lookup_in_index`**: última elección confirmada de producto + UM por `partner_id` + etiqueta. Seed / `fetch_recent_conversion_row_lists` **excluye** procesos con `deleted_at` (baja lógica). |
| `partner_header_memory.py` | **Sin tabla nueva.** Índice diario/cuenta/rubro por `partner_id` desde las últimas ~100 `process_conversions` vía `fetch_recent_conversion_row_lists` (también excluye bajas lógicas). `apply_learned_header_ids` en `parse_process_json` (prioridad sobre padrón; ids deben existir en el catálogo del perfil). |
| `template_sheet_memory.py` | Memoria de plantilla Excel: parsea `process_conversions.converted_data` en formato hojas FacturIA (`columns`/`rows`). Índice concepto/producto → forma de pago (primera aparición gana). Lo usa `column_suggest` en `/entrega` antes de IA/fuzzy. |
| `__init__.py` | Marcador. |

---

## `miguitas/`

Destino Miguitas Gastos (maestros por API + alta de facturas). Doc: [miguitas.md](miguitas.md).

| Archivo | Rol |
|---------|-----|
| `client.py` | `MiguitasClient`: login Bearer, re-login ante `401`, `list_proveedores` / `list_maestro` / `list_facturas` / `get_factura` / `create_factura`. `get_client()` singleton, `reset_client()`. |
| `access.py` | `MIGUITAS_EMPRESAS`: `allowed_empresas`, `empresa_allowed` (usa el `company_id` del proceso). |
| `catalog.py` | `load_catalog()` con cache TTL (`MIGUITAS_CATALOG_TTL`), `invalidate_catalog_cache()`. |
| `drafts.py` | Tabla `miguitas_drafts`: autosave de las ediciones del preview, una fila por proceso. |
| `memory.py` | Tabla `miguitas_gasto_memory`: última categoría/centro por `company_id` + CUIT; se escribe al importar. |
| `category_ai.py` | Sugerencia de categoría vía DeepSeek (`MIGUITAS_CATEGORY_AI_ENABLED`). |
| `matching.py` | `parse_factura` (FacturIA → borrador), match de proveedor (reusa `padron.excel.match_proveedor_excel`), tipo de comprobante, alícuotas, historial por proveedor y fuzzy de categoría. |
| `export.py` | `resolve_comprobante`, `validate_payload` (reglas del front de Miguitas), `find_duplicate`, `preview_process`, `import_process` (exige `confirm=True`). |
| `__init__.py` | Solo reexporta. |

---

## `export/`

| Archivo | Rol |
|---------|-----|
| `csv_export.py` | **`build_csv_response`**: StreamingResponse CSV con headers Odoo y columnas dinámicas de otros impuestos. |
| `__init__.py` | Marcador. |

---

## `infra/`

| Archivo | Rol |
|---------|-----|
| `config.py` | Variables globales de BD; **`pg_connect`**, **`get_mysql_connection`** (sale del pool); constantes `DB_TABLE_NAME`, `PADRON_*`. |
| `mysql_pool.py` | Pool de conexiones MySQL. `close()` devuelve el socket si sigue vivo. Conexión nueva: `connection_timeout` 8s, un reintento si el corte es de red, y unos segundos sin volver a intentar si el último connect falló. Una conexión idle viva se sigue usando durante ese corte. |
| `env.py` | **`env_strip`** y helpers de lectura `.env`. |
| `settings.py` | Configuración tipada por área: **`mcp_settings`**, `miguitas_settings`, `holistor_settings`, `ai_settings`, `facturia_settings`, `padron_settings`. Se lee en cada llamada. **`check_settings`** avisa en el log al arrancar. Una variable nueva va acá y en `.env.example` (lo exige `tests/test_settings.py`). |
| `cache.py` | **`TtlCache`** (vencimiento, valor vencido como respaldo) y registro de caches: `@registered_cache`, **`reset_all_caches`**. Todos los caches son por instancia de Cloud Run. |
| `db_resolve.py` | **`resolved_pg_dbname`**, **`mysql_connect_kwargs`**: autodetect DB cuando falta nombre. Incluye `connection_timeout` (8s, `MYSQL_CONNECTION_TIMEOUT`). |
| `paths.py` | `HTML_DIR`, `JS_DIR`, `CSS_DIR`, `ENV_FILE`. |
| `normalization.py` | `normalize`, fechas DD/MM/YYYY, `normalize_comprobante_number`, `doc_type_label`. |
| `__init__.py` | Marcador. |

---

## `facturia/`

| Archivo | Rol |
|---------|-----|
| `erp_import_webhook.py` | **`notify_erp_import_webhook`**: `POST /api/erp-imports/webhook` a FacturIA (staging/prod) con `import_id` + `token` tras import Odoo. |
| `archivo.py` | Rutas `archivo_original` / `file_name` → `__fac_archivo`; reescribe `conversion/{otra_empresa}/…` al company del proceso; lectura GCS `facturias-sudata` (`conversion` / `conversion-staging`); candidatos con espacio↔`_`; lista carpeta (basename / ` (N)`); **última regla** slash→espacio bajo el proceso (`Bai/10_10.pdf` → `Bai 10_10.pdf`); luego PDF/foto si CSV/ARCA; `Content-Type` por magic bytes; 404 legible; fallback `FACTURIA_FILE_URL_TEMPLATE`. |
| `__init__.py` | Marcador. |

---

## Grafo de imports críticos

```
parse_process_json (core/process.py)
  ├── get_process (persistence/back_check)
  ├── get_catalog (core/catalog)
  ├── match_proveedor (padron/fiscal/postgres)
  ├── apply_padron_taxes_to_row (padron/fiscal/taxes)
  └── sanitize_inflated_line_amounts (domain/comprobante_tax)
  apply_purchase=True también llama enrich_rows_with_purchase_data

load_process_rows (persistence) → load_session(profile, empresa)
  ├── get_saved_conversion
  ├── remap_saved_rows_to_catalog (si hay guardado) y enrich OC
  └── parse_process_json(apply_purchase=False) + enrich OC (si se genera)

import_rows_to_odoo (odoo/import_/create.py)
  ├── group_rows_into_invoices (odoo/import_/rows.py)
  ├── _prepare_rows_for_import (odoo/import_/purchase.py)
  ├── reconcile_fac_iva_for_import (domain/comprobante_tax)
  └── sync_move_taxes_from_group (odoo/import_/sync.py)
        ├── plan_* (odoo/import_/planning.py)
        ├── vínculos OC (odoo/import_/purchase.py) si hay purchase
        ├── plan_product_price_quantity_reapply (también sin purchase)
        ├── re-aplicar tax_ids; precio otra vez
        ├── _ensure_missing_tax_lines_on_move (odoo/import_/taxes.py)
        └── _apply_tax_line_amount_overwrites (odoo/import_/taxes.py)
```

Detalle paso a paso: [import-odoo/pipeline.md](import-odoo/pipeline.md).

---

## Entrypoints fuera del paquete

| Archivo | Rol |
|---------|-----|
| `/main.py` (raíz) | `uvicorn.run("facturia_matching.main:app", ...)`. |

---

## Variables de entorno (puntero)

No duplicar la lista completa: ver `.env.example`, `.env.aliare.example`, `.env.sudata.example`.

Agrupadas por consumidor:

- **Postgres**: `DB_HOST`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`, `DB_TABLE_NAME`, `DB_TABLE_NAME_TAXES`
- **MySQL**: `DB_HOST_MYSQL`, `DB_USER_MYSQL`, `DB_PASSWORD_MYSQL`, `DB_NAME_MYSQL`
- **Odoo default**: `ODOO_BASE_URL`, `ODOO_DB`, `ODOO_USER`, `ODOO_PASSWORD` / `ODOO_API_KEY`
- **Odoo Aliare/Sudata**: mismas claves con sufijo `_ALIARE` / `_SUDATA`
- **Comportamiento**: `PADRON_SOURCE`, `PADRON_TAX_SOURCE_PROFILE`, `PADRON_FUZZY_MIN_SCORE`, `PADRON_LIMIT`
- **UM con IA**: `FACTURIA_UOM_AI_ENABLED`, `DEEPSEEK_API_KEY`, opcional `FACTURIA_UOM_AI_MODEL` (default `deepseek-flash`)
- **Concepto/Categoría Excel con IA**: `FACTURIA_CONCEPT_AI_ENABLED`, mismo `DEEPSEEK_API_KEY`; memoria = hoja Gastos (`gastos_sheet_gid`). Ver [padron-excel.md](padron-excel.md).

Definición en `infra/settings.py` (por área), `infra/config.py` (BD y catálogo) y `odoo/env.py` (credenciales por perfil).
