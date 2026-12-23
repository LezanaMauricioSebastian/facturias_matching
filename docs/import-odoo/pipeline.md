# Pipeline de import

Secuencia temporal desde filas UI hasta factura sincronizada en Odoo.

Ver también: [iva-y-import-odoo.md](../iva-y-import-odoo.md) (reglas fiscales), [purchase-oc.md](purchase-oc.md), [impuestos.md](impuestos.md).

---

## Vista general

```mermaid
sequenceDiagram
  participant UI as Filas UI
  participant Entry as import_rows_to_odoo
  participant Prep as _prepare_rows_for_import
  participant Create as account.move.create
  participant Sync as sync_move_taxes_from_group
  participant Odoo as Odoo XML-RPC

  UI->>Entry: List[dict]
  Entry->>Entry: validate_rows_for_import
  Entry->>Prep: config, rows
  Prep->>Prep: refresh OC, group, reconcile IVA
  loop Por comprobante
    alt Duplicado skip_duplicates
      Entry->>Odoo: search_read ref
      Entry->>Sync: move existente
    else Nuevo
      Entry->>Create: _build_move_vals
      Create->>Odoo: create in_invoice / in_refund
      Entry->>Sync: move_id nuevo
    end
    Sync->>Odoo: writes líneas y encabezado
  end
  Entry-->>UI: ok, created, updated_taxes, errors
```

---

## `import_rows_to_odoo`

**Archivo:** `create.py`

### 1. Configuración y autenticación

```python
config = get_odoo_import_config()
uid = get_odoo_uid_from_config(config)
```

Si faltan variables o falla auth → `{"ok": False, "error": "…"}`.

### 2. Validación

`validate_rows_for_import(rows)` — sin llamadas Odoo. Agrupa internamente con `propagate_invoice_headers` para validar cabecera por comprobante.

### 3. Preparación global

```python
groups, import_warnings = _prepare_rows_for_import(config, rows)
```

Una sola vez por request. Ver [\_prepare_rows_for_import](#_prepare_rows_for_import).

### 4. Por cada grupo (comprobante)

| Paso | Condición | Acción |
|------|-----------|--------|
| Buscar duplicado | `skip_duplicates` y hay partner + doc | `_find_existing_move` |
| Ya existe + `update_taxes_if_exists` | encontrado | `sync_move_taxes_from_group` → `updated_taxes` |
| Ya existe sin update | encontrado | `skipped` reason `already_exists` |
| Nuevo | no encontrado | `_build_move_vals` → `account.move.create` |
| Post-create | siempre (nuevo) | `sync_move_taxes_from_group` |
| Error en sync | excepción | factura creada pero `errors` con detalle; no se publica |
| Publicar | `target_state=posted` y sync ok | `account.move.action_post` **después** del sync (no reordena los pasos 1–8 de impuestos). Etiqueta UI: **Registrado**. Default y cualquier otro valor: no publica. Si `action_post` falla, queda en borrador y entra en `errors` |

### 5. Respuesta

```python
{
    "ok": bool,
    "db": str,
    "base_url": str,
    "created": [...],
    "updated_taxes": [...],  # _tax_sync_summary por comprobante
    "skipped": [...],
    "errors": [...],
}
```

`ok` es **false** si hubo errores mezclados con trabajo exitoso, si solo hubo errores, o si no se hizo nada. No se fuerza `ok=true` solo porque `created`/`updated_taxes` no estén vacíos.

### Fallo parcial (borrador creado + error de sync)

Si `account.move.create` OK pero `sync_move_taxes_from_group` falla:

- El comprobante queda en Odoo en **draft**.
- Entra en `errors[]` con mensaje *“Factura creada pero falló sync…”* y `move_id`.
- `ok` es **false** aunque haya otros comprobantes OK en `created`/`updated_taxes`.

**Qué hacer el operador:** abrir el borrador en Odoo, corregir impuestos/OC, o re-importar con `update_taxes_if_exists` tras arreglar la UI. No asumir que “ok en UI” = sync completo si el status muestra errores.

---

## `_prepare_rows_for_import`

**Archivo:** `purchase.py`

Orden fijo:

1. **Refresh OC** (si `_move_line_supports_purchase_link` y `_should_refresh_purchase_links`)
   - Llama `purchase_matching.enrich_rows_with_purchase_data`
   - Rellena `__oc_line_id` frescos
2. **Agrupar** — `group_rows_into_invoices` + `propagate_invoice_headers` por grupo
3. **Reconcile IVA** — `reconcile_fac_iva_for_import(group)` en cada grupo (no pisa pie en header/mixed)
4. **Sanitize OC** — si purchase soportado: `sanitize_group_purchase_lines` (quita ids inexistentes)
5. **Re-refresh** — si hubo sanitize, vuelve a matchear OC y re-agrupa
6. **Dedupe** — `_dedupe_group_oc_line_ids` por grupo

Devuelve `(groups, warnings)`; los warnings del primer grupo se adjuntan al resultado de sync de ese comprobante.

---

## `sync_move_taxes_from_group`

**Archivo:** `sync.py`

**Precondición:** factura en estado `draft` (si no → `ValueError`).

### Paso 1 — Encabezado

- `plan_move_header_updates` → `invoice_date`, `invoice_date_due`
- `plan_invoice_origin_update` → `invoice_origin`
- Un solo `account.move.write` si hay cambios

### Paso 2 — Fecha límite (primera pasada)

`_ensure_move_line_maturity` si hay `due_date_iso`

### Paso 3 — Líneas de producto (contenido + tax_ids)

- `plan_product_line_content_updates`
- `plan_line_tax_updates`
- **Merge** writes por `line_id` (contenido + `tax_ids` en un batch)
- `_batch_write_move_lines`
- Re-lee `product_lines`

### Paso 4 — Fecha límite (segunda pasada)

Si se completaron apuntes → warning con cantidad

### Paso 5 — Vínculos OC

Solo si `_move_line_supports_purchase_link`:

- `plan_purchase_line_updates`
- Por cada update: `_po_link_write_vals` (OC + price + qty + product + UM)
- `_batch_write_move_lines_with_fallback` (context `"OC"`)
- Re-lee `product_lines` si hubo cambios

### Paso 6 — Re-aplicar precio, cantidad y UM

Siempre, también si el tenant **no** tiene `purchase_line_id` (Sudata / Odoo 19):

- `plan_product_price_quantity_reapply` (empareja por OC o orden; incluye `product_uom_id` si hay `__um_empresa_id`)
- `_batch_write_move_lines`

**Por qué antes de montos tax:** Odoo puede resetear `price_unit` / UM al vincular OC. En **Odoo 19**, `price_unit` es computed stored y depende de `product_id` y `product_uom_id`: al asignar producto en el paso 3, Odoo pisa el precio con el del producto (casi siempre 0 en compras). Sin producto ese compute no corre. El restore tiene que ocurrir aunque no haya módulo purchase; si no, Sudata deja el precio del producto.

### Paso 6b — Sobreescribir precio en la OC (opcional)

Solo si purchase soportado **y** el comprobante tiene `__overwrite_oc_price`:

- El opt-in viene del checkbox por comprobante (`__overwrite_oc_price=1`; deshabilitado sin OC).
- `apply_purchase_order_price_overwrites` escribe `price_unit` en cada `purchase.order.line` vinculada con el precio de la tabla UI.
- Solo escribe diferencias > 0.001; no modifica `account.move`; errores de permisos/estado de PO → warnings sin abortar el import.

### Paso 7 — Re-aplicar tax_ids (post OC / precio)

Odoo puede volver a pisar `tax_ids` al vincular `purchase_line_id` o al tocar precio. Tras el reapply de precio:

1. Releer líneas de producto
2. `plan_line_tax_updates` otra vez (`_tax_ids_for_odoo_line`: otros **por línea**; header-only → 1ª)
3. Batch write `tax_ids` (`context=tax_ids`)

### Paso 7b — Re-aplicar precio otra vez (post tax_ids)

Siempre, también sin purchase. Escribir `tax_ids` en una línea vinculada a OC puede **restomp** `price_unit` al de la PO (CT 121). En Odoo 19 el compute de producto también puede volver a pisar el precio. Tras el paso 7:

1. Releer líneas de producto
2. `plan_product_price_quantity_reapply` otra vez
3. Batch write (`context=precio`) si hace falta

El primer reapply (paso 6) sigue siendo necesario para que el recálculo de impuestos no parta del precio PO ni del precio del producto.

### Paso 8 — Montos en líneas tax (último paso)

`_apply_tax_line_amount_overwrites`:

- `collect_expected_tax_amounts_from_group`
- `_ensure_missing_tax_lines_on_move` si faltan líneas tax (sin borrar `tax_ids`)
- `plan_tax_line_amount_overwrites` + batch write
- `_ensure_move_line_maturity` otra vez

**Por qué al final:** Odoo recalcula impuestos al vincular OC, al tocar `tax_ids` y al re-aplicar precio. Los montos del pie (IVA y otros impuestos / IIBB CABA) deben **sobreescribir** ese recálculo.

### Retorno

Dict con contadores (`product_lines_updated`, `tax_lines_updated`, …), listas de updates, `expected_tax_amounts`, `warnings`.

---

## `_build_move_vals` (create inicial)

**Archivo:** `create.py`

- `move_type`: `in_invoice`, o `in_refund` si el tipo LATAM es nota de crédito (`internal_type=credit_note` o nombre NC). Las facturas FCE (MiPyMEs) siguen siendo `in_invoice`.
- `partner_id`, `journal_id`, `invoice_date`, `invoice_date_due`
- `l10n_latam_document_number` + **`ref`** (mismo número — searchable en Odoo 19)
- `l10n_latam_document_type_id`, `x_studio_category` (si perfil soporta rubro)
- `invoice_origin` si hay OC
- `invoice_line_ids`: comandos `(0, 0, vals)` **sin** `purchase_line_id` ni `product_id` en create inicial (el sync los aplica después)

---

## `_find_existing_move`

**Archivo:** `create.py`

1. Domain: `move_type` esperado (`in_invoice` o `in_refund`), `partner_id`, opcionalmente `ref=doc_number`
2. Si no hay match, reintenta el otro `move_type` (evita duplicar NC vs factura con el mismo número)
3. `search_read` hasta 50/200 candidatos
4. Filtro Python: `_move_matches_document_number` (latam doc, ref, name con sufijos)

No filtra por `l10n_latam_document_number` en domain (campo computed sin store en Odoo 19+).

---

## Orden crítico (no reordenar sin tests)

| # | Operación | Motivo |
|---|-----------|--------|
| 1 | Contenido + tax_ids en producto | Base antes de tax lines |
| 2 | Vínculo OC | Odoo recalcula taxes y precio |
| 3 | Price/qty reapply | Pisa precio PO post-OC y precio de producto en Odoo 19 (también sin purchase) |
| 4 | Re-aplicar tax_ids | Pisa stomp de impuestos post-OC/precio (otros **por línea** + header-only → 1ª) |
| 5 | Price/qty reapply otra vez | Pisa restomp de precio PO / producto tras write `tax_ids` |
| 6 | Montos líneas tax | Pisa recálculo de Odoo (IVA + IIBB); **último paso** |

Tests de regresión: `test_plan_product_price_quantity_reapply_*` en `tests/test_odoo_import_purchase.py`; `test_tax_ids_otros_respected_per_line`, `test_plan_line_tax_updates_salta_stomped_restores_otros_per_line`, `test_sync_applies_tax_amounts_after_all_line_writes`, `test_sync_reapplies_price_without_purchase_link` en `tests/test_odoo_import_taxes.py`.

---

## Errores frecuentes en runtime

| Síntoma | Revisar |
|---------|---------|
| "no está en borrador" | Factura ya publicada; sync solo en draft. **Registrado** llama `action_post` recién después del sync, no antes |
| Quedó en borrador con **Registrado** | El sync o `action_post` falló; el error está en `errors` |
| "falta proveedor / diario" | `validate_rows_for_import` |
| OC no vincula | `__oc_line_id`, `sanitize_*`, Sudata sin purchase |
| IVA distinto al pie | `collect_expected_*`, [impuestos.md](impuestos.md) |
| IIBB / CABA no se sobreescribe al primer import | Orden sync: montos tax deben ir **después** de re-aplicar precio; ver paso 8 |
| Precio = precio PO | Falta paso 6 / 7b o `plan_product_price_quantity_reapply` (también tras reapply `tax_ids`) |
| Precio 0 o precio del producto (Sudata / Odoo 19) | Al escribir `product_id` / UM, Odoo 19 recomputa `price_unit`. El reapply de los pasos 6 y 7b tiene que correr **también sin** `purchase_line_id`. Reimportar el borrador `draft` |
| Otros impuestos mal en Odoo (stomp post-OC o no respetan fila) | Paso 7 (reapply tax_ids); otros van **por línea** |
| Fecha límite AP/AR | `_ensure_move_line_maturity`, [impuestos.md](impuestos.md#fecha-límite-date_maturity) |
