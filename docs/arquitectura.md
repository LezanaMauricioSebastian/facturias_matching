# Arquitectura

Visión de capas, canales de entrada y destinos. Detalle archivo por archivo: [modulos-python.md](modulos-python.md), [modulos-frontend.md](modulos-frontend.md). Import Odoo: [import-odoo/](import-odoo/README.md). MCP: [mcp.md](mcp.md).

## Estilo arquitectónico

Arquitectura **en capas (layered)** con borde HTTP fino y dominio en el medio. No es Clean/Hexagonal estricto: `core` todavía habla con padrón/Odoo en el parseo de sesión.

Además:

| Patrón / decisión | Dónde |
|-------------------|--------|
| **Facade** | `api/routes.py` compone `route_*` |
| **Pipeline** (planificar → escribir) | `odoo/import_/` |
| **Multi-canal** | UI REST + servidor MCP (mismo dominio) |
| **Multi-destino** | Odoo / CSV / planilla Sheets / Holistor |
| **Multi-tenant** | `odoo_profile` + `empresa` (credenciales MySQL o `.env`) |
| **Contrato de fila compartido** | `core/row_contract.py` ↔ `static/js/core/rowKeys.js` |

Regla práctica: `core` ↛ `api`; `padron` ↛ `persistence`. El perfil Odoo entra por argumento en código nuevo (`load_session`); el `ContextVar` queda en el borde HTTP / MCP.

## Stack

| Capa | Tecnología |
|------|------------|
| Servidor | Python 3.11+, FastAPI, uvicorn |
| Frontend | HTML/CSS + ES modules (sin bundler) |
| Agente / MCP | `mcp/` (stdio o Streamable HTTP en `/mcp` si `FACTURIA_MCP_HTTP=1`) |
| Proceso FacturIA | MySQL (`process`, `process_conversions`, credenciales ERP) + API FacturIA |
| Padrón fiscal | PostgreSQL (vistas) y/o histórico Odoo |
| Padrón sin Odoo | Google Sheets / CSV / XLSX (`padron/excel/`) |
| Contabilidad estudio | Holistor asientos (`padron/holistor/`) |
| ERP | Odoo vía XML-RPC / JSON-RPC |
| Tests Python | `pytest` (tests escritos con `unittest`) |
| Lint | `ruff` (reglas pyflakes `F`, config en `pyproject.toml`) |
| Tests JS | Node test runner (`npm run test:js`) |

## Canales de entrada y destinos

```mermaid
flowchart LR
  subgraph Entrada
    UI[SPA static/js]
    MCP[mcp/ tools]
  end

  subgraph Borde
    API[api/ route_*]
  end

  subgraph Dominio
    CORE[core/]
    PAD[padron/]
    ODOO[odoo/]
    PERS[persistence/]
  end

  subgraph Destinos
    OdooDraft[Odoo draft/posted]
    CSV[CSV / Pepe]
    Sheet[Planilla Gastos]
    Hol[Holistor XLSX]
  end

  UI --> API
  MCP --> API
  MCP --> Fact[FacturIA HTTP]
  API --> CORE
  API --> PERS
  API --> ODOO
  API --> PAD
  CORE --> PAD
  CORE --> ODOO
  ODOO --> OdooDraft
  API --> CSV
  PAD --> Sheet
  PAD --> Hol
  Fact --> PERS
```

| Canal | Entry | Doc |
|-------|--------|-----|
| Operador en browser | `GET /` → `static/js/main.js` → `/api/*` | [guia-usuario.md](guia-usuario.md) |
| Contador vía ChatGPT/Claude/Cursor | `facturia-mcp` / mount `/mcp` | [mcp.md](mcp.md) |
| Callback post-import | `facturia/erp_import_webhook.py` → FacturIA | [modulos-python.md](modulos-python.md#facturia) |

Destinos de cierre (UI y MCP alineados): `odoo`, `csv`/`excel`/`pepe`, `planilla`/`sheet`, `holistor`. Además `miguitas` (paquete `miguitas/`: maestros y alta de facturas por API REST, flujo propio en `/static/miguitas.html` y tools `preview_miguitas` / `import_miguitas`; ver [miguitas.md](miguitas.md)).

## Capas y responsabilidades

### `api/` — HTTP (facade)

Único borde REST de la UI. Sin lógica de negocio pesada: delega en `core/`, `persistence/`, `odoo/`, `padron/`, `export/`, `facturia/`.

| Módulo | Rol |
|--------|-----|
| `routes.py` | Facade: une los `route_*` |
| `profile.py` | Resuelve `odoo_profile` / `empresa`; context manager |
| `proceso_response.py` | Arma payload de proceso (filas, options, purchase_matching) |
| `route_meta.py` | Bootstrap, options, padrón, CSV, alta partner/product (Aliare) |
| `route_odoo.py` | Health + `POST /api/odoo/import` (+ webhook FacturIA) |
| `route_proceso.py` | Load / conversión / OC / UM / revert |
| `route_padron_config.py`, `route_padron_sheets.py`, `route_padron_facturas.py` | Padrón Excel: configuración, Sheets / entrega, match y facturas |
| `route_holistor.py` | Planes y asientos Holistor |

### `core/` — Dominio de filas e impuestos UI

Lógica de sesión y montos, independiente del transporte:

- `load_session.py`: conversión guardada vs parse generado + enrich OC.
- `process.py`: borde del proceso. Lee MySQL, catálogo, padrón y Sheets, arma `ProcessSources` y llama a `process_rows.py`.
- `process_rows.py`: JSON FacturIA → filas, **sin I/O** (`build_process_rows`). Lo externo entra por `ProcessSources` / `ExcelSources`.
- `comprobante_tax.py` / `amounts.py`: modos IVA, sanitizado, paridad con JS.
- `row_contract.py` / `constants.py` / `options.py`: contrato de columnas y dropdowns.

### `padron/` — Matching (tres subpaquetes)

Tres subpaquetes; la raíz de `padron/` no tiene módulos propios:

| Subpaquete | Rol | Doc |
|------------|-----|-----|
| `fiscal/` | Vista PG, padrón desde Odoo, taxes + catálogo `account.tax` | [iva-y-import-odoo.md](iva-y-import-odoo.md) |
| `excel/` | Sheets/CSV/XLSX, Pepe, template entrega, column suggest, Drive | [padron-excel.md](padron-excel.md) |
| `holistor/` | Plan de cuentas + asiento resumen mensual | [holistor-asientos.md](holistor-asientos.md) |

### `odoo/` — Integración ERP

- `env.py` / `request_context.py` / `empresa_profile.py`: perfiles y contexto por request.
- `api.py`: XML-RPC / JSON-RPC.
- `catalog.py` + `catalog_resolve.py` + `catalog_create.py`: catálogo cacheado, búsqueda, alta Aliare.
- `import_/`: pipeline create/sync impuestos/OC. Ver [import-odoo/arquitectura.md](import-odoo/arquitectura.md).
- `purchase_matching/`: OC + UM + scoring. Ver [import-odoo/purchase-matching.md](import-odoo/purchase-matching.md).

### `persistence/` — Estado en MySQL

- `back_check.py`: leer `process` (ambiguity / baja lógica).
- `process_conversions.py`: CRUD conversión; `load_process_rows` → `load_session`.
- `saved_row_remap.py`: remap de IDs stale/cross-tenant **solo** si el id no vale en el tenant activo.
- `partner_header_memory.py` / `product_label_memory.py`: aprendizaje cabecera y producto+UM.
- `company_erp_credentials.py`: Odoo por `empresa` desde MySQL.
- `export_template_store.py` / `template_sheet_memory.py`: plantillas de export / memoria forma de pago en planilla.

### `export/` — Salida tabular

- `csv_export.py`: CSV formato import Odoo + slots `otros_impuestos_N`.

### `facturia/` — Puente con la app FacturIA

- `erp_import_webhook.py`: notifica import a FacturIA (`import_id`/`token`).
- `archivo.py`: deep-link / lectura de archivo original (GCS, candidatos de nombre).

### `mcp/` — Servidor para agentes

Orquesta el mismo dominio vía tools (preview → confirm → destino). Puede montarse en el mismo FastAPI (`FACTURIA_MCP_HTTP=1`) o correr en stdio. Incluye OAuth opcional, upload/ARCA, Holistor download firmado. Ver [mcp.md](mcp.md).

### `infra/` — Configuración transversal

`config.py`, `settings.py`, `cache.py`, `env.py`, `db_resolve.py`, `paths.py`, `normalization.py`.

### `static/` — UI

SPA ligera (estado en memoria). Carpetas relevantes: `table/`, `comprobanteView/`, `comprobanteTax/`, `ocPicker/`, `padronExcel/`, `pepe/`, `api/`, `core/`. Detalle: [modulos-frontend.md](modulos-frontend.md).

## Modelo de datos: una fila

Las claves persistidas viven en un solo contrato: `core/row_contract.py` (`UiRow`, `otros_impuesto_key`) y el espejo `static/js/core/rowKeys.js`. `core/constants.py` apunta ahí (`OUTPUT_HEADERS`, columnas de OC). No se renombran strings ya guardados en `process_conversions`.

Cada fila del array `rows` es un objeto plano. Claves importantes:

### Identidad y agrupación

| Clave | Descripción |
|-------|-------------|
| `l10n_latam_document_number` | Número de comprobante |
| `__comprobante_idx` | Índice de grupo (0, 1, 2…) |
| `__line_idx` | Índice de línea dentro del comprobante |

### Cabecera de factura (repetida o propagada)

`partner_id`, `CUIT`, `l10n_latam_document_type_id`, `invoice_date`, `invoice_date_due`, `journal_id`, `x_studio_category` (si perfil lo soporta).

### Línea

`invoice_line_ids/name`, `invoice_line_ids/product_id`, `invoice_line_ids/account_id`, `invoice_line_ids/quantity`, `invoice_line_ids/price_unit`, `iva_pct`, `iva_monto`.

### Montos FacturIA (encabezado)

`__fac_subtotal`, `__fac_iva_monto`, `__fac_iva_montos` (JSON por alícuota; valores en formato es-AR aceptados), `otros_impuestos_monto`, slots `otros_impuestos_N` / `otros_impuestos_N_monto`.

**Otros impuestos — reglas de columnas:**

- Slot 1 (`otros_impuestos`): puede tener solo etiqueta del padrón.
- Slots `_2..N`: solo si hay monto > 0 en alguna fila (no se generan columnas vacías por ids del padrón).
- Al cargar conversión guardada: `_strip_empty_extra_otro_impuesto_slots` limpia legacy.
- Metadata padrón: `_padron_other_tax_ids` conserva todos los ids no-IVA para import aunque la UI muestre una sola columna.

### Purchase matching

`__purchase_order_id`, `__purchase_line_id`, `invoice_line_ids/purchase_line_id`, campos de resumen en `purchase_matching` a nivel respuesta API.

Solo entran OCs confirmadas del proveedor (`state` purchase/done), **incluyendo no recepcionadas** (`receipt_status=pending` con label en UI). La búsqueda es **bajo demanda** desde el header de cada factura. El selector evoluciona «Buscar OCs similares» → «OC: {nombre} ▾» / «OC: Sin OC ▾». Cambiar proveedor ejecuta rematch y actualiza su visibilidad; la opción `__overwrite_oc_price` permite, de forma explícita, escribir también `purchase.order.line.price_unit`. Detalle en [import-odoo/purchase-oc.md](import-odoo/purchase-oc.md#filtro-de-ocs-en-matching).

### Solo UI (pueden no persistir)

`__iva_monto_manual`, flags de modo tax en `state.comprobanteTaxModes`.

Lista completa de columnas export/UI: `core/constants.py` → `OUTPUT_HEADERS`, `output_headers_for_profile()`.

`load_session` (`core/load_session.py`) arma la sesión: conversión guardada o `parse_process_json`, y el enrich de OC del camino generado. Recibe `profile` y `empresa` por argumento. `load_process_rows` solo lee el perfil del request y delega. El match de proveedor/padrón sigue dentro del loop de `parse_process_json`, porque cada fila se construye a partir de ese match. Parse directo (`apply_purchase=True`) sigue enriqueciendo OC y después sanitiza y propaga IVA. El camino generado de `load_session` llama al parse con `apply_purchase=False` (sanitiza y propaga) y enriquece OC una sola vez después. El camino guardado sigue siendo adjuntar cantidades FacturIA, backfill de IVA de encabezado, backfill de cantidad/precio si la conversión ARCA quedó con líneas vacías (sin pisar precios ya cargados), propagar IVA, enriquecer OC y recién entonces sanitizar.

## Ciclo de vida de una sesión (UI)

```mermaid
sequenceDiagram
  participant U as Usuario
  participant UI as Frontend
  participant API as routes.py
  participant PC as process_conversions
  participant LS as load_session
  participant P as parse_process_json
  participant O as Odoo

  U->>UI: Buscar proceso
  UI->>API: GET /api/proceso/{n}
  API->>PC: load_process_rows
  PC->>LS: profile del request
  alt conversión guardada
    LS-->>API: rows + source=saved
  else regenerar
    LS->>P: parse_process_json
    P->>O: get_catalog (cache)
    LS->>O: enrich OC
    LS-->>API: rows + source=generated
  end
  API-->>UI: rows, options, purchase_matching
  UI->>UI: render table + comprobante footers

  U->>UI: Editar celda
  UI->>API: PUT /api/proceso/{n}/conversion (debounced)
  API->>PC: save_conversion

  U->>UI: Cerrar destino
  alt Odoo
    UI->>API: POST /api/odoo/import
    API->>O: import_rows_to_odoo
  else CSV / Pepe
    UI->>API: POST /api/csv o export Pepe
  else Planilla
    UI->>API: POST /api/padron-excel/gastos/append
  else Holistor
    UI->>API: POST /api/padron-excel/holistor/asientos
  end
```

Flujo agente (preview → confirm → mismo destino): [mcp.md](mcp.md#flujo).

## Caching

| Cache | Módulo | Invalidación |
|-------|--------|--------------|
| Catálogo Odoo | `odoo/catalog.py` | `invalidate_catalog_cache()` |
| Padrón PG | `padron/fiscal/postgres.py` | `reset_padron_cache()` |
| Padrón Odoo | `padron/fiscal/odoo.py` | `reset_padron_odoo_cache()` |
| Impuestos padrón | `padron/fiscal/taxes.py` | `clear_tax_padron_cache()` |
| Tax names Odoo | `padron/fiscal/tax_catalog.py` | `clear_odoo_tax_catalog_cache()` |

En desarrollo con `--reload`, los procesos hijos de uvicorn resetean caches al reiniciar.

## Multi-tenant / perfiles

`odoo/env.py` construye `build_odoo_main_config(profile)` y `build_odoo_import_config(profile)`:

1. **Preferido:** si el request trae `?empresa=N` (o `empresa` en body) y hay fila activa en MySQL `company_erp_credentials` + `company_erp_credential_configs` para ese `company_id` (schema `PROCESS_SCHEMA`), se usan `ODOO_BASE_URL`, `ODOO_USER_ID` / `ODOO_USER`, `ODOO_PASSWORD` y `ODOO_DB` (este último vía `resolve_odoo_db_name`: si está stale se descarta y se deduce por list/auth/hostname; necesario en hosts sin `db.list()`, p. ej. Aliare).
2. **Fallback:** variables de entorno por perfil:
   - **default**: `ODOO_BASE_URL`, `ODOO_USER`, `ODOO_PASSWORD` / `ODOO_API_KEY`
   - **aliare**: sufijo `_ALIARE`
   - **sudata**: sufijo `_SUDATA` o flag `odoo_cloud`

Si el perfil activo **no coincide** con el mapeo `empresa→perfil` (override explícito), se ignora MySQL y se usa el `.env` del perfil pedido.

`get_conversion_template_id()` asocia cada perfil a un `export_templates.id` en MySQL (99 default, ids Aliare/Sudata en env).

### Impuestos multi-tenant

- Resolución de IVA y percepciones: catálogo `account.tax` del perfil activo (`padron/fiscal/tax_catalog.py`, reexportado por `padron/fiscal/taxes.py`).
- Padrón Postgres con ids numéricos legacy: remapeo con `PADRON_TAX_SOURCE_PROFILE` (tenant fuente, default Dinner).
- Import: pie del comprobante manda en header/mixed; sobreescritura de montos en líneas `display_type=tax` al final de `sync_move_taxes_from_group`. En la UI, un `iva_monto` fijo en línea no se recalcula al cambiar precio (ver [iva-y-import-odoo.md](iva-y-import-odoo.md#iva-fijo-al-cambiar-precio-o-cantidad)). Detalle en [iva-y-import-odoo.md](iva-y-import-odoo.md).

## Despliegue

- `main.py` en raíz: lee `PORT`, `HOST`, `RELOAD`.
- `facturia_matching.main:app`: monta estáticos, router API, Holistor download; opcionalmente `/mcp`.
- `deploy.sh` / `deploy_aliare.sh`: Cloud Run.
- Assets estáticos en `/static`, `/css`, `/js` con `Cache-Control: no-cache` + ETag: el navegador revalida siempre y baja solo lo que cambió.

## Dependencias entre paquetes (regla práctica)

```
api → core, persistence, export, odoo, padron, infra, facturia
mcp → api (in-process o HTTP), facturia_client, core/odoo/padron vía tools
facturia → infra (paths/env), HTTP FacturIA / GCS
core/load_session → persistence (CRUD), core/process, odoo.purchase_matching
core → padron, odoo (catalog), persistence (back_check)
persistence → infra, odoo.env
  load_process_rows solo lee el ContextVar y llama load_session(profile, empresa)
padron/fiscal, padron/excel, padron/holistor → infra, odoo (opcional), persistence (memoria plantilla Excel)
  importar siempre desde el subpaquete (padron.fiscal.taxes, padron.excel.google_sheets, …)
  padron/excel/__init__.py reexporta el fuzzy match de padron/excel/excel.py
odoo → infra
  catalog.py cache/fetch; catalog_resolve.py búsqueda y resolve
export → core.constants
```

Evitar que `core` importe `api`. Evitar ciclos `padron` ↔ `persistence` salvo el caso documentado de memoria de plantilla Excel. El perfil Odoo entra por argumento en código nuevo (`load_session`); el ContextVar queda en el borde HTTP.
