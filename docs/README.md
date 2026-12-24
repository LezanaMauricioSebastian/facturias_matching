# Documentación del proyecto

Mapa para entender **facturia-matching-ui**: qué hace cada parte, cómo se conectan y dónde mirar al tocar algo.

## Qué es esto

Aplicación web (FastAPI + JS vanilla) que:

1. Lee un proceso de FacturIA desde **MySQL** (`process.json_data`).
2. Matchea proveedor, rubro, diario, cuenta e impuestos contra **PostgreSQL** (padrón) y **Odoo** (catálogos).
3. Muestra una tabla editable con vista por comprobante.
4. Persiste ediciones en **MySQL** (`process_conversions`).
5. Exporta **CSV** o importa borradores a **Odoo TEST**.
6. Para clientes **sin Odoo**, hay un padrón Excel/Sheets (`/static/padron_excel.html`) y también la UI principal con `?excel_user=1` (o `?pepe=1`) que matchea proveedores (CUIT / razón / fantasía), productos + UoM, conceptos y forma de pago. Fuentes: Sheets privado vía service account, `pub?output=csv`, o upload. Ver [padron-excel.md](padron-excel.md).
7. Estudios con **Holistor**: gastos clasificados → asiento resumen mensual (Excel Importar asientos). Ver [holistor-asientos.md](holistor-asientos.md).
8. Cliente **Miguitas Gastos**: maestros (proveedores, categorías, centros de costo) por API, matching y alta de facturas por `POST /api/facturas` (`/static/miguitas.html`). Ver [miguitas.md](miguitas.md).

## Diagrama de capas

Estilo y detalle: [arquitectura.md](arquitectura.md) (layered + MCP + destinos Odoo/CSV/planilla/Holistor).

```mermaid
flowchart TB
  subgraph Entrada["Canales"]
    main[static/js main.js]
    mcp[mcp/ tools]
  end

  subgraph API["FastAPI (api/routes.py facade)"]
    routes[/api/*]
  end

  subgraph Core["Dominio (core/ y domain/)"]
    process[process.py]
    tax[domain/comprobante_tax.py]
    amounts[domain/amounts.py]
    load[load_session.py]
  end

  subgraph Data["Fuentes de datos"]
    mysql[(MySQL process + conversions)]
    pg[(PostgreSQL padrón)]
    odoo[(Odoo XML-RPC)]
    sheets[(Sheets / CSV / XLSX)]
    fact[(FacturIA API / GCS)]
  end

  subgraph Support["Soporte"]
    padron[padron/ fiscal excel holistor]
    odoo_mod[odoo/]
    persist[persistence/]
    export[export/]
    facturia[facturia/]
    infra[infra/]
  end

  main --> routes
  mcp --> routes
  mcp --> fact
  routes --> process
  routes --> load
  routes --> persist
  routes --> export
  routes --> odoo_mod
  routes --> padron
  routes --> facturia
  process --> padron
  process --> odoo_mod
  process --> tax
  persist --> mysql
  padron --> pg
  padron --> sheets
  padron --> odoo_mod
  odoo_mod --> odoo
  facturia --> fact
  process --> mysql
```

## Flujo principal (cargar proceso)

```
Usuario ingresa process_number
  → GET /api/proceso/{n}
    → load_process_rows() [core/load_session.py]
      → ¿hay conversión guardada? → remap_saved_rows_to_catalog()
        (CUIT de la factura; lookup live si el contacto no está en cache)
      → si no → parse_process_json() [core/process.py]
        → get_process() [MySQL]
        → get_catalog() [core/catalog.py → odoo/catalog.py]
        → CUIT de factura → partner (live si falta en catálogo)
        → match_proveedor() [padron/fiscal/postgres.py]
        → apply_padron_taxes_to_row() [padron/fiscal/taxes.py]
        → si items[] vacío (ARCA): 1 línea, precio = subtotal (A) o total (B/109)
        → enrich_rows_with_purchase_data() [odoo/purchase_matching/]
    → build_output_rows() [core/process.py]
  → UI renderiza tabla + pies de comprobante
  → autosave PUT /api/proceso/{n}/conversion
```

## Perfiles Odoo

El parámetro `odoo_profile` (query, body o `perfil`) cambia tenant, padrón y columnas:

| Perfil | Uso típico | Padrón primero | Rubro (`x_studio_category`) |
|--------|------------|----------------|-----------------------------|
| `default` / Dinner | Odoo on-prem Dinner | Postgres | No |
| `aliare` | Tenant Aliare | Odoo → Postgres | Sí (catálogo: todos los contactos, no solo `supplier_rank`) |
| `sudata` | Odoo Cloud Sudata (`odoo_cloud=1`) | Odoo → Postgres | Sí |

Catálogo de Proveedor en Dinner/Sudata: `supplier_rank > 0` **o** contacto con CUIT. Un proveedor de factura con `supplier_rank = 0` (p. ej. Demo Limpieza) entra al listado y al matching por CUIT. El CUIT de la factura gana; un fuzzy de nombre no asigna otro CUIT. Si el CUIT no está en el cache, se busca live en Odoo.

Contexto por request: `odoo/request_context.py` + `odoo/env.py`.

**Importante:** los ids de `account.tax` no son portables entre tenants. En Aliare/Sudata la URL y el import deben incluir `odoo_profile` (ej. `?empresa=1&proceso=48&odoo_profile=aliare`). Ver [iva-y-import-odoo.md](iva-y-import-odoo.md).

El padrón Postgres puede traer tax ids de Dinner; `PADRON_TAX_SOURCE_PROFILE` (default `default`) define el tenant fuente para remapear a ids del perfil activo (`odoo/tax_catalog.py`).

## Matching de producto (memoria → OC → fuzzy)

Por cada línea de factura, el matching **no** busca en todo el catálogo de Odoo. Solo usa productos de las OCs del proveedor (+ memoria de elecciones pasadas). Detalle: [import-odoo/purchase-oc.md](import-odoo/purchase-oc.md).

```mermaid
flowchart TD
  start([Línea de factura]) --> hasPartner{¿Proveedor Odoo?}
  hasPartner -->|No| empty1[Producto vacío<br/>Sin proveedor Odoo]
  hasPartner -->|Sí| mem{¿Memoria<br/>partner + etiqueta?}
  mem -->|Sí| sugMem[Producto + UM aprendidos<br/>exacto o fuzzy ≥88<br/>naranja]
  sugMem --> samePid{¿OC seleccionada con<br/>línea del mismo product_id?}
  samePid -->|Sí| memPlusOc[Memoria + vínculo OC<br/>producto↔producto]
  samePid -->|No| memOnly[Solo memoria<br/>sin vínculo OC]
  mem -->|No| fetchOC[Cargar líneas OC del proveedor]
  fetchOC --> hasOCs{¿El proveedor tiene OCs?}
  hasOCs -->|No| empty2[Producto vacío]
  hasOCs -->|Sí| hasSelOC{¿Hay OC<br/>seleccionada?}
  hasSelOC -->|Sí| matchOC{¿Etiqueta matchea<br/>línea de ESA OC?}
  hasSelOC -->|No| noOcMatch[Sin match de línea OC]
  matchOC -->|Sí y línea libre| linked[Producto + vínculo OC<br/>confirmado]
  matchOC -->|No / línea ya usada| noOcMatch
  noOcMatch --> fuzzy{¿Fuzzy etiqueta vs<br/>productos de OCs del proveedor<br/>≥ umbral?}
  fuzzy -->|Sí| sugFuzzy[Sugerir producto fuzzy<br/>naranja · sin vincular OC]
  fuzzy -->|No| empty3[Producto vacío]
```

Orden corto: **memoria → vínculo OC por mismo product_id (si no, etiqueta) → fuzzy de OCs del proveedor → vacío**.

## Memoria de diario / cuenta / rubro

Aprendizaje de cabecera: **proveedor → diario, cuenta y rubro**. No hay aprendizaje de diario a partir del producto.

Módulo: `persistence/partner_header_memory.py`. Se aplica en `parse_process_json` (`core/process.py`) solo cuando el proceso **no** tiene conversión propia.

| Paso | Qué gana |
|------|----------|
| 1 | Conversión ya guardada de **este** proceso (`remap_saved_rows_to_catalog`). No se vuelve a aplicar el padrón sobre ids válidos. |
| 2 | Memoria del partner: última aparición de ese `partner_id` en ~100 `process_conversions` de la misma empresa y template. Primera aparición en la lista (más reciente) gana. |
| 3 | Fuzzy del padrón (diario / cuenta / rubro del proveedor) |

`apply_learned_header_ids` reemplaza diario, cuenta y rubro del padrón solo si el id aprendido está en el catálogo Odoo del perfil activo. Un id de otro tenant se ignora y queda el del padrón. En el payload, `journal_id` va en **todas** las líneas del comprobante; al cargar la UI, `propagateHeaderDown` también rellena partner/rubro/cuenta vacíos desde la 1ª línea (mismo criterio que al editar).

Qué se indexa por comprobante (`extract_header_choice`): el primer `journal_id`, `invoice_line_ids/account_id` y `x_studio_category` con id numérico > 0. El rubro solo se reaplica si el perfil soporta `x_studio_category` (Dinner).

No se aprende:

- Diario sugerido solo por el producto, o por producto + proveedor como cadena distinta.
- El producto en sí. Eso es `product_label_memory` (partner + etiqueta → producto y UM). Ver [purchase-oc.md](import-odoo/purchase-oc.md#aprendizaje-de-producto-procesos-pasados).

Guía de operador: [guia-usuario.md § Aprendizaje](guia-usuario.md#aprendizaje-diario-cuenta-y-rubro). Tests: `tests/test_partner_header_memory.py`.

## Índice de documentos

| Documento | Contenido |
|-----------|-----------|
| [guia-usuario.md](guia-usuario.md) | **Guía para operadores**: URL, perfil Odoo, pie IVA, import, problemas frecuentes |
| [arquitectura.md](arquitectura.md) | Estilo layered, canales UI/MCP, capas, destinos, deps, filas |
| [capas.md](capas.md) | Quién puede importar a quién: gráfico y regla |
| [propuesta-arquitectura.md](propuesta-arquitectura.md) | Diagnóstico, limpieza hecha y hoja de ruta (módulos grandes, settings, caches, `core` sin I/O) |
| [modulos-python.md](modulos-python.md) | Cada paquete y archivo `.py` del backend |
| [modulos-frontend.md](modulos-frontend.md) | Módulos ES6 en `static/js/` |
| [api.md](api.md) | Endpoints REST y payloads (proceso, import, padrón, …) |
| [api-health.md](api-health.md) | Health Odoo / credenciales (sin exponer `uid`) |
| [tests-y-scripts.md](tests-y-scripts.md) | Tests, fixtures y scripts de diagnóstico |
| [iva-y-import-odoo.md](iva-y-import-odoo.md) | IVA por comprobante e import a Odoo (detalle profundo) |
| [padron-excel.md](padron-excel.md) | Padrón Excel/Sheets: fuentes, matching, endpoints |
| [holistor-asientos.md](holistor-asientos.md) | Holistor: plantilla Importar asientos, plan de cuentas, asiento resumen |
| [mcp.md](mcp.md) | MCP contadores: preview → confirmar → borrador Odoo |
| [miguitas.md](miguitas.md) | Miguitas Gastos: API, maestros, mapeo FacturIA → factura, dedupe, import, MCP |

## Árbol del repo (resumido)

```
facturia-matching-ui/
├── main.py                 # uvicorn entry (python main.py)
├── src/facturia_matching/
│   ├── main.py             # app FastAPI (+ /mcp opcional)
│   ├── api/                # facade routes.py + route_*
│   ├── core/               # sesión, armado de filas, remap de IDs, columnas y opciones
│   ├── domain/             # cálculo puro: montos, IVA, formato de números
│   ├── padron/
│   │   ├── fiscal/         # padrón PG + impuestos por proveedor
│   │   ├── excel/          # Sheets / Pepe / entrega
│   │   └── holistor/       # asientos resumen
│   ├── odoo/               # XML-RPC, catálogo, import_, OC
│   ├── mcp/                # tools agente (preview/confirm/destino)
│   ├── facturia/           # webhook ERP + archivo original
│   ├── persistence/        # MySQL + memorias + credenciales
│   ├── export/             # CSV
│   ├── infra/              # config, env, paths, DB resolve
│   └── static/             # html, css, js
├── tests/                  # unit + integration + js
├── scripts/                # utilidades CLI
└── docs/                   # esta carpeta
```

## Dónde empezar según la tarea

| Quiero… | Mirar primero |
|---------|----------------|
| Cambiar columnas de la tabla | `core/constants.py`, `static/js/table/columns.js` |
| Arreglar matching de proveedor | `padron/fiscal/postgres.py`, `odoo/catalog.py` |
| Impuestos / IVA / IIBB | `odoo/tax_catalog.py`, `odoo/row_tax_ids.py`, `padron/fiscal/taxes.py`, `domain/comprobante_tax.py`, [import-odoo/](import-odoo/README.md), [iva-y-import-odoo.md](iva-y-import-odoo.md), [guia-usuario.md](guia-usuario.md) |
| Import a Odoo | [import-odoo/](import-odoo/README.md), `odoo/import_/` |
| Matching de producto (Odoo) | `odoo/purchase_matching/`, [import-odoo/purchase-oc.md](import-odoo/purchase-oc.md) |
| Miguitas Gastos (matching + alta por API) | [miguitas.md](miguitas.md), `miguitas/`, `api/route_miguitas.py` |
| Padrón Excel / Sheets (clientes sin Odoo) | [padron-excel.md](padron-excel.md), `padron/excel/excel.py`, `padron/excel/excel_user.py`, `api/route_padron_*.py`, `?excel_user=1` en UI principal |
| Guardar / cargar ediciones | `persistence/process_conversions.py`, `core/load_session.py`, `static/js/api/autoSave.js` |
| Nuevo endpoint | `api/route_meta.py` / `route_odoo.py` / `route_proceso.py` (+ facade `routes.py`) |
| Variables de entorno | `.env.example`, `infra/config.py`, `odoo/env.py` |
| Paridad JS ↔ Python en taxes | `tests/fixtures/tax_scenarios.json`, `tests/test_js_python_parity.py` |

## Convenciones para IA / contribuidores

- **Filas**: cada línea de factura es un `dict` con claves tipo Odoo (`partner_id`, `invoice_line_ids/name`, …) más metadatos `__*` (`__comprobante_idx`, `__fac_iva_monto`, etc.).
- **Grupos**: un comprobante = filas con mismo `__comprobante_idx` o mismo `l10n_latam_document_number`.
- **Perfil Odoo**: siempre pasar por `odoo_profile_context` en rutas que toquen Odoo o catálogo.
- **Caches**: padrón Postgres, padrón Odoo, catálogo Odoo e impuestos tienen cache en memoria; invalidar en tests con helpers `reset_*` / `invalidate_catalog_cache`.
- **Paridad fiscal**: cambios en `comprobante_tax.py` suelen requerir el espejo en `static/js/comprobanteTax/` y fixtures compartidos.
