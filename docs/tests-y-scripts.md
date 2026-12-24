# Tests y scripts

## Tests Python

Ejecutar todo:

```bash
pip install -r requirements.txt     # = pip install -e '.[mcp,dev]'
python -m pytest -q --ignore=tests/integration
```

`tests/conftest.py` hace que los unitarios no lean `.env` ni salgan a la red: corren igual que en CI. Para paralelizar, repartir los archivos entre varios procesos de pytest.

Integración (requieren credenciales reales):

```bash
python -m pytest -q tests/integration   # FACTURIA_IT_EMPRESA / FACTURIA_IT_PROCESS_NUMBERS opcionales
```

En CI: workflow manual **Integration (staging)** (secrets `STAGING_*`). El job `secrets` de cada push corre gitleaks; excepciones en `.gitleaks.toml`.

Se omiten o fallan gracefully si no hay `.env` con BDs.

### Mapa de tests unitarios

| Archivo | Qué cubre |
|---------|-----------|
| `test_fac_amounts.py` | `domain/amounts.py` — parseo montos FacturIA, híbridos `350.0,00`, decimales US vs miles, `format_fac_amount_for_ui` |
| `test_arca_empty_items.py` | ARCA/`items: []`: Factura A precio = subtotal; B y tique 109 precio = total; ítems reales no se pisan; backfill de conversión solo si qty/precio vacíos |
| `test_comprobante_tax.py` | `domain/comprobante_tax.py` — modos, totales, JSON es-AR en `__fac_iva_montos` |
| `test_tax_pipeline.py` | Pipeline fiscal end-to-end en Python |
| `test_iva_tax_resolve.py` | Resolución IVA → tax id; remapeo padrón Dinner → Aliare |
| `test_js_python_parity.py` | Mismos escenarios que JS en fixtures |
| `test_amounts_js_parity.py` | Paridad `parse_amount_loose` / `toNumberLoose`, `missing_fac_otros_assignments` y total de fila (`line_base` vs `computeRowTotal`). JS: `tests/js/amountsParity.test.mjs` |
| `test_process_conversions.py` | Guardar/cargar conversiones; `infer_otro_impuesto_indices`; strip slots otros impuestos legacy |
| `test_soft_delete.py` | `get_process` ignora `deleted_at`; mismo `process_number` en varias empresas → `AmbiguousProcessError` / HTTP 409 |
| `test_saved_row_remap.py` | Remap de IDs al recargar conversión; CUIT de factura pisa partner guardado con otro CUIT |
| `test_partner_cuit_match.py` | CUIT Odoo gana; fuzzy no cruza a otro CUIT; lookup live suma el contacto al catálogo |
| `test_odoo_catalog.py` | Maps de catálogo, resolve por nombre |
| `test_odoo_cold_path.py` | Single-flight `get_catalog`, stale-while-revalidate tras TTL, cache fresco + `force` sin probe/refresh (regresión 262 tras 269), Context copiado por worker del fetch paralelo (evita `already entered`), cache taxes por profile, uid auth cache, tope OCs en enrich |
| `test_odoo_api.py` | Helpers XML-RPC (mock) |
| `test_odoo_import_grouping.py` | Agrupación, validación, `build_move_vals`, NC → `in_refund`, due date. Ver [import-odoo/testing.md](import-odoo/testing.md). |
| `test_odoo_import_taxes.py` | tax_ids, IIBB, montos esperados, reapply tax amounts, reapply de precio sin purchase (Sudata / Odoo 19) |
| `test_odoo_import_purchase.py` | Vínculo OC, reapply precio/cantidad, overwrite precio OC, batch write |
| `test_purchase_matching_uom.py` | Qty/UM, scaling, aliases, modelo Odoo 19 |
| `test_purchase_matching_oc.py` | Matching OC, búsqueda bajo demanda, enrich/select/rematch, Sin OC |
| `test_purchase_matching_match.py` | Scoring línea / fuzzy / Dinner / OCR / sugerencia producto |
| `test_purchase_matching_package.py` | Humo del paquete `odoo/purchase_matching/` (imports, caches, sin monolito) |
| `test_product_label_memory.py` | Aprendizaje producto + UM |
| `test_padron_taxes_iibb.py` | Impuestos padrón, IIBB, percepciones |
| `test_concept_ai.py` | Concepto/Categoría Excel vía DeepSeek + parse historial Gastos |
| `test_holistor_asientos.py` | Asiento resumen Holistor (balance Debe/Haber, padrón, XLSX Validar: fecha Excel / cuenta sin puntos / montos ≥ 0; roundtrip link descarga) |
| `test_number_format.py` | Formato de números FacturIA (`settings` por empresa) en Holistor: separadores, lectura MySQL, preview de asiento. JS: `tests/js/numberFormat.test.mjs` (grilla matching) |
| `test_template_sheet_memory.py` | Forma de pago por producto desde conversiones de plantilla (130→143 Panificados/Mercado Pago) |
| `test_template_entrega.py` | Entrega por template: una fila por factura en Gastos, Coincidir con, CUIT de la factura gana al nombre OCR |
| `test_options_otros_impuestos.py` | Opciones otros impuestos desde Odoo (filtro + extras dinámicos purchase incl. IVA; alias Perc Gananc/IVA) |
| `test_db_resolve.py` / `test_infra_db_resolve.py` | Resolución nombre DB Postgres/MySQL; `connection_timeout` en el connect |
| `test_mysql_pool.py` | Reuso de conexión MySQL, descarte si murió, reintento de timeout, corte corto tras fallo, y 503 si `get_process` no conecta |
| `test_routes_odoo_cloud.py` | Rutas con perfil sudata / odoo_cloud |
| `test_rubro_profile.py` | Columnas rubro según perfil |
| `test_mcp_confirm.py` | MCP: preview Odoo = `validate_rows_for_import` (IIBB sin asignar, fecha ISO) + gate `confirmation_token` (firma y filas del preview); import con `ok: false` no se reporta como éxito |
| `test_mcp_destinations.py` | MCP: destination odoo/excel/holistor — gaps (Odoo no exige producto), next_step, Holistor baja con `preview_id` sin confirm, CSV/Sheet/XLSX |
| `test_miguitas.py` | Miguitas Gastos (HTTP mockeado): login/re-login/`403`, match proveedor seguro, alícuotas (neto inflado vs total, No gravado), categoría/centro (memoria → historial → fuzzy → AI), upsert `miguitas_gasto_memory` al importar, validaciones, dedupe, `confirm`, `MIGUITAS_EMPRESAS`, callback FacturIA |
| `test_miguitas_iva.py` | Miguitas: desglose de IVA editado (`alicuotas_iva`): recálculo, varias alícuotas, validación y lo que se envía al alta |
| `test_mcp_edit_lines.py` | MCP: asignar producto/cuenta y `otros_impuestos` del catálogo en una línea del preview |
| `test_mcp_oauth.py` | OAuth MCP: PKCE, login FacturIA, `PUBLIC_BASE_URL`, audience dual Cloud Run / dominio público, logs 401, `resource_name` FacturIA MCP |

### Integración

| Archivo | Qué cubre |
|---------|-----------|
| `integration/test_padron_process.py` | Flujo padrón + proceso contra DB real |

### Fixtures compartidos

| Archivo | Uso |
|---------|-----|
| `tests/fixtures/tax_scenarios.json` | Casos IVA line/header/mixed |
| `tests/tax_fixtures.py` | Loader Python de fixtures |

---

## Tests JavaScript

```bash
npm run test:js
# equivale a: node --test tests/js/*.test.mjs
```

| Archivo | Qué cubre |
|---------|-----------|
| `tests/js/comprobante_tax.test.mjs` | Paridad lógica tax en browser |
| `tests/js/solo_encabezado.test.mjs` | Flag Solo encabezado, tilde global (`applySoloEncabezadoToAll`), columnas, `hideChromeKeys`, colapso |
| `tests/js/archivoViewer.test.mjs` | Mensajes amigables del panel Ver factura + markup del botón (icono / pushRight) |
| `tests/js/rows_migration.test.mjs` | Migración de filas (cuenta, proveedor) |
| `tests/js/numbers.test.mjs` | Parseo de montos |
| `tests/js/validateRows.test.mjs` | Validación pre-export (partner, journal, IVA por modo, cuenta, fechas) |
| `tests/js/csvCopy.test.mjs` | Copiar (TSV tabs para Sheets/Excel): strip de encabezado (`csvBodyOnly`) + preview excel_user/Odoo + layout Gastos Pepe |
| `tests/js/filterOptions.test.mjs` | Combobox: tokens + CUIT (`gordo dan alan` → `GORDON DAN ALAN`) |
| `tests/js/ivaOtrosExclusion.test.mjs` | Otros Impuestos oculta solo la alícuota ya elegida en Impuesto IVA (`IVA 21%` / `VAT 10.5%`); `IVA Adicional` y percepciones quedan |
| `tests/js/partnersMerge.test.mjs` | Catálogo Proveedor: upsert remoto + poda de fantasmas cuando el search live está completo |
| `tests/js/miguitasPreviewRemove.test.mjs` | Miguitas: al borrar la última línea el comprobante sale del preview y sigue oculto tras recalcular |
| `tests/js/miguitasIva.test.mjs` | Miguitas: IVA del pie (importes, redondeo, alícuota detectada, bloqueo de filas inválidas, diferencia con la factura) |
| `tests/js/loadFixtures.mjs` | Carga `tax_scenarios.json` (helper, no test) |
| `tests/js/exportTotals.mjs` | Script CLI para paridad Python/JS (`node tests/js/exportTotals.mjs`) |

Los módulos bajo test importan desde `src/facturia_matching/static/js/...` vía rutas relativas en los tests.

CI corre `npm run test:js` junto a los unit tests Python (ver `.github/workflows/test.yml`).

---

## Scripts CLI (`scripts/`)

Requieren `pip install -e .` y `.env` configurado.

| Script | Propósito |
|--------|-----------|
| `compare_padron_views.py` | Diff entre `view_padron_facturia` y `view_padron_facturia_actualizado` |
| `consultar_odoo_catalog.py` | Inspeccionar catálogo Odoo (proveedores, cuentas, etc.) |
| `padron_proveedores_diff.py` | Comparar proveedores padrón vs Odoo |
| `build_padron_from_odoo.py` | Generar padrón desde facturas Odoo (sin vista PG) |
| `seed_aliare_proveedores.py` | Seed datos Aliare (entorno específico) |
| `seed_aliare_rubros.py` | Seed rubros Aliare |
| `probe_miguitas.py` | Sondeo **solo lectura** de la API de Miguitas (login, `GET /facturas`, detalle, rutas de maestros). Env `MIGUITAS_EMAIL`/`MIGUITAS_PASSWORD`. Salida enmascarada en `data/miguitas_probe/` (gitignored). Ver [miguitas.md](miguitas.md) |

Uso típico de diagnóstico cuando el matching falla en un proveedor o rubro.

---

## Qué test agregar según el cambio

| Cambiaste… | Agregar/actualizar |
|------------|-------------------|
| Fórmula IVA | `tax_scenarios.json` + test JS (`comprobante_tax.test.mjs`, incl. `header footer IVA fixed when price changes`) + `test_comprobante_tax.py` + `test_js_python_parity.py` |
| Solo encabezado | `tests/js/solo_encabezado.test.mjs` (flag, tilde global aplica a todos, 1 línea sin pie, multi con pie, clasificación mixed sin bloqueo) |
| Nueva columna UI/CSV | `test` de `constants` o snapshot headers en export |
| Import Odoo | `test_odoo_import_*.py` con filas mínimas agrupadas |
| Matching OC | `test_purchase_matching_{uom,oc,match}.py` |
| Nueva ruta API | `test_routes_odoo_cloud.py` o test dedicado con `TestClient` |
| Remap conversión | `test_saved_row_remap.py` |
| Matching proveedor por CUIT (rank 0 / no cruzar empresas) | `test_partner_cuit_match.py`, `test_saved_row_remap.py` |

---

## CI local rápido antes de commit

Lo mismo que corre GitHub Actions (`.github/workflows/test.yml`):

```bash
pip install -r requirements.txt     # = pip install -e '.[mcp,dev]'
ruff check src scripts tests        # pyflakes: nombres indefinidos, imports sin uso
python -m pytest -q --ignore=tests/integration
npm run test:js
```

Una reexportación intencional (otro módulo o un test la importa desde acá) lleva `# noqa: F401 (re-export)` en su línea.

Si solo tocaste Python y no tax JS, el segundo paso es opcional pero recomendado si tocaste `comprobante_tax.py`.
