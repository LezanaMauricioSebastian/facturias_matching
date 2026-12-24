# Miguitas Gastos (ERP de gastos / proveedores)

Destino y fuente de maestros para el cliente **Miguitas** (`https://sisp.miguitas.site`). Matchea el proceso FacturIA contra los maestros de Miguitas y **crea la factura por API** (`POST /api/facturas`).

Código: `src/facturia_matching/miguitas/`. Rutas: `api/route_miguitas.py` (`/api/miguitas/*`). UI: `/static/miguitas.html`. MCP: `mcp/tools_miguitas.py`. Tests: `tests/test_miguitas.py`.

## Descubrimiento (Fase 0) y decisión Plan A vs Plan B

Se sondeó la API real y el bundle del front (SPA React, el front usa **la misma API REST** bajo `/api`).

| Cuenta | Rol | `GET /facturas` | maestros + `/proveedores` | `POST /facturas` |
|--------|-----|-----------------|---------------------------|------------------|
| `devops@sudata.co` (la de la doc del cliente) | `Integraciones` | sí | **403** | **403** |
| `devopsf@sudata.co` (login del front) | `Operador` | sí | sí | sí (validado con body vacío: 422, no 403) |

**Decisión: Plan A** con la cuenta **Operador**. La cuenta `Integraciones` es solo lectura de facturas y no sirve para matching ni para escribir. Plan B (escribir vía front) no hace falta: el front es un cliente de esta API y el rol Operador la puede usar.

Las credenciales van **solo** en variables de entorno (ver abajo). No hay doc Swagger del cliente: el contrato salió del bundle del front y de respuestas reales. `scripts/probe_miguitas.py` repite el sondeo (solo lectura, salida en `data/miguitas_probe/`, gitignored y con CUIT/emails enmascarados).

## Endpoints usados (API Miguitas)

Todos bajo `{MIGUITAS_BASE_URL}/api`, con `Authorization: Bearer <access_token>`. El token vence: ante `401` el cliente vuelve a loguear una vez y reintenta.

| Método | Ruta | Uso |
|--------|------|-----|
| POST | `/auth/login` | `{email, password}` → `access_token`, `usuario.rol` |
| GET | `/proveedores?activo=true` | `id, razon_social, nombre_fantasia, cuit, condicion_iva, …` |
| GET | `/maestros/categorias-gasto` | `id, nombre, padre_id, activo` |
| GET | `/maestros/centros-costo` | `id, nombre, activo` |
| GET | `/maestros/tipos-comprobante` | `id, nombre, letra (A/B/C/X), tipo (factura/nota_credito/nota_debito)` |
| GET | `/maestros/alicuotas-iva` | `id, descripcion, porcentaje` (21, 10.5, 27, Exento, No gravado) |
| GET | `/facturas?proveedor_id=&fecha_desde=&fecha_hasta=&estado=` | Listado (sin paginación; ~900 filas, ~300 KB). Trae `proveedor` como texto, **sin** `proveedor_id` |
| GET | `/facturas/{id}` | Detalle: `proveedor_id`, `categorias[]`, `centros_costo[]`, `alicuotas_iva[]`, importes |
| POST | `/facturas` | Alta (ver payload) |

## Payload de `POST /api/facturas`

Requeridos (422 si faltan): `proveedor_id`, `tipo_comprobante_id`, `punto_venta`, `numero`, `fecha_emision`, `importe_neto`, `importe_total`.

El front además valida (lo replicamos en `miguitas/export.py`):

- `punto_venta` 1–5 dígitos, `numero` 1–8 dígitos (el sistema guarda `0001` / `00003202`).
- `fecha_emision` ISO `AAAA-MM-DD`.
- `importe_total > 0`; neto, IVA, percepciones e impuestos internos `>= 0`.
- Con `alicuotas_iva` presente: `|total − (neto + iva + percepciones + internos)| <= 0,02`.
- No repetir alícuota; cada fila de IVA con neto `> 0`.
- `categorias[]` y `centros_costo[]` (opcionales) deben **sumar el total** (±0,01); cada ítem con importe `> 0`.
- `alicuota_iva_id`: el de la fila única si hay una sola alícuota; `null` si hay varias.

Mapa FacturIA → Miguitas (`miguitas/export.py`):

| Miguitas | FacturIA (`json.factura`) |
|----------|---------------------------|
| `proveedor_id` | CUIT exacto contra un único proveedor → seguro. Si no, `padron.excel.match_proveedor_excel` (nombre fuerte → CUIT → fuzzy) y solo es **seguro** con nombre ≥ 90 (CUIT distinto → warning). La comparación ignora S.R.L. / S.A. / S.A.S. ([detalle](match-proveedor-sin-tipo-societario.md)). Un fuzzy menor (ej. 74%) **no se asigna**: queda como `proveedor_sugerido`, bloquea el import y el operador lo confirma en el selector |
| `tipo_comprobante_id` | letra A/B/C (M→A) + tipo (factura / nota de crédito / débito) de `tipo_comprobante` |
| `punto_venta` / `numero` | `numero_factura` (`00001-00000001`) |
| `fecha_emision` / `fecha_vencimiento` | `fecha` / `fecha_de_vencimiento` (DD/MM/AAAA → ISO) |
| `importe_neto` | `subtotal`, `importe_neto`, … (`_FAC_SUBTOTAL_KEYS`) |
| `alicuotas_iva[]` | `iva_21`, `iva_10_5`, `iva_27` → neto = IVA / tasa. IVA 0 → alícuota «No gravado». Si el neto FacturIA es mayor que las bases pero el **total** ya cierra con esas bases + IVA + percepciones + internos, **no** se inventa «No gravado»: se ajusta `importe_neto` a la base que cierra. Sin desglose: tasa inferida de IVA/neto |
| `importe_percepciones` | `percepcion_iibb` + `percepcion_iva` |
| `importe_impuestos_internos` | `otros_tributos` |
| `categorias[]` / `centros_costo[]` | Orden: **1)** override UI → **2)** `miguitas_gasto_memory` (empresa+CUIT) → **3)** historial API Miguitas → **4)** fuzzy ítems↔categorías → **5)** DeepSeek (categoría **y** centro; ON por defecto con `DEEPSEEK_API_KEY`, apagar con `MIGUITAS_CATEGORY_AI_ENABLED=0`). Si el modelo no responde (p. ej. se queda en `reasoning_content`), hay heurística por palabras clave (Gaseosas/Bebidas/…) y fallback de centro (Administración/Depósito). El operador puede corregir en UI |

## Integración con FacturIA (igual que Odoo)

Miguitas se integra como un ERP más: FacturIA abre nuestra página en un `iframe`, el operador revisa y confirma, y al terminar avisamos a FacturIA.

```
FacturIA GET /api/process/{id}/erp-import/init  → import_id + token
FacturIA iframe → /static/miguitas.html?embed=1&proceso=N&empresa=E&import_id=…&token=…
operador revisa / corrige → Importar a Miguitas
matching-ui POST /api/miguitas/import {…, import_id, token}
   → crea facturas en Miguitas
   → POST FacturIA /api/erp-imports/webhook {import_id, token, status, comprobantes_importados}
```

- `embed=1` oculta el título y el selector de proceso/empresa y carga el preview solo. En embed **no** se usa `window.confirm` (Importar / Borrar línea): el iframe de FacturIA suele ir sin `allow-modals` y el confirm falla en silencio.
- El callback es el mismo que el de Odoo (`facturia/erp_import_webhook.py`, ver [api.md § Callback FacturIA](api.md#callback-facturia-erp-imports)). `status` es `completed` si se creó al menos un comprobante (aunque haya errores parciales) y `failed` si no se creó ninguno. Si todos eran duplicados, también sale `failed` (no hubo altas nuevas). El fallo del webhook **no** tumba el import; la respuesta trae `facturia_webhook`.
- Restricción por empresa: `MIGUITAS_EMPRESAS=1,7,12` limita el destino a esas empresas de FacturIA (alineado con `MIGUITAS_COMPANY_IDS` en FacturIAs). Se evalúa con el `company_id` **del proceso en MySQL** (el parámetro `empresa` del request solo es respaldo), y `GET /api/miguitas/catalog` exige `?empresa=` permitida. Sin la variable no hay restricción: usarla siempre en un despliegue compartido con otros clientes, porque el servicio guarda una sola credencial de Miguitas.

### Alcance del MVP

Incluye: maestros por API, matching, preview editable (proveedor, tipo, número, fecha, categoría, centro de costo, IVA), validación, dedupe, alta por API, `embed` + callback FacturIA, restricción por empresa y tools MCP.

**UI:** `/static/miguitas.html` + [`/js/miguitas/app.js`](../src/facturia_matching/static/js/miguitas/app.js) (módulo ES; coordina carga, guardado, import y restaurar). `state.js`: comprobantes y ediciones. `render.js`: tarjetas; avisa los cambios por `connectActions`, sin importar `app.js`. `api.js`, `dom.js` y `providerCombobox.js` son auxiliares. **Hijo Miguitas** del shell preview compartido con Odoo: `styles.css`, `facturia.viewMode` ([`core/state.js`](../src/facturia_matching/static/js/core/state.js)), [`archivoViewer.js`](../src/facturia_matching/static/js/comprobanteView/archivoViewer.js) y [`preview/rowDelete.js`](../src/facturia_matching/static/js/preview/rowDelete.js). Modelos de datos **separados** (Odoo: `state.rows`; Miguitas: `comps[].draft.items` + payload). Botón primario «Importar a Miguitas»; en embed se oculta la búsqueda. El cierre del panel Ver factura lo maneja `archivoViewer` (no hace falta `#btnCloseArchivo` en el HTML; el listener es opcional). Comprobantes con pill **En Miguitas** no cuentan como “listos” ni se reenvían.

**Lista / Carrusel** (mismo toggle y `localStorage` `facturia.viewMode` que Odoo):

- **Lista** (default): tabla por líneas; encabezado solo en la 1ª fila; **cant / p.unit / descripción editables** (sin columna UM: Miguitas no la usa en el alta); header = pill + **No importar/Incluir** + Ver factura; columna **Acciones** = **Borrar** línea (`rowDeleteBtn`, misma semántica que Odoo) + **resizer** del panel. En el pie: Neto, IVA por alícuota (ver «IVA en el pie») y Total; percepciones / imp. internos ocultos si van en $0.
- **Carrusel**: un comprobante a la vez con chrome AFIP + matching debajo + líneas (misma Acciones por fila) + nav `‹ N / M ›` y flechas ←/→.
- **Ampliar / Reducir** (`#btnExpandView`, `▢` / `▣`): mismo `body.view-expanded` y CSS que Odoo (`styles.css`); deja solo las tarjetas (oculta buscador, Lista/Carrusel, nav y Total del proceso). `Esc` reduce, salvo que esté abierto el panel Ver factura (ese `Esc` se cierra primero) o el foco esté en un campo. El stack usa `padding-bottom` generoso (como `#tableWrap` en Odoo) para que el pie Neto/IVA/Total no quede cortado al scrollear al máximo en embed.
- **Borrar (Acciones):** quita **un ítem** de `draft.items`, marca `itemsDirty` y manda `items` en el override de preview/import (el server llama `rebuild_taxes_from_line_iva`). Si era la **última línea**, el comprobante sale de la lista del preview (`removedFromPreview`) y no se envía; el siguiente queda en su lugar. Recalcular lo conserva por `index` y el autosave lo guarda, así que al reabrir sigue borrado (como en Odoo); si se borraron **todos**, eso no se guarda. No borra en FacturIA ni en el ERP Miguitas.
- **No importar / Incluir (header):** saca o vuelve a meter el **comprobante entero** del envío (`only`). La tarjeta sigue visible y **editable** (borde punteado; ninguna tarjeta se bloquea). Independiente de Borrar línea.

No incluye (ideas posteriores): unificar el render de cards/tablas con Odoo, guardar las ediciones como conversión (`process_conversions`), repartir el total entre varias categorías o centros de costo, alta de proveedores desde la página.

**Deploy Cloud Run:** `deploy.sh` (prod y `--dev`) monta los secrets `MIGUITAS_EMAIL` / `MIGUITAS_PASSWORD` si existen en Secret Manager (mismo patrón que Holistor). Crearlos una vez:

```bash
echo -n 'devopsf@sudata.co' | gcloud secrets create MIGUITAS_EMAIL --data-file=- --project=fudo-481618
# o: gcloud secrets versions add MIGUITAS_EMAIL --data-file=- …
echo -n '…clave…' | gcloud secrets create MIGUITAS_PASSWORD --data-file=- --project=fudo-481618
./deploy.sh          # o ./deploy.sh --dev
```

`MIGUITAS_BASE_URL` va como env no sensible (`.env.dinner` o `--set-env-vars`).

`MIGUITAS_EMPRESAS` lo fija `deploy.sh` por entorno y pisa `.env.dinner`: **solo la empresa Miguitas**, que tiene un id distinto en cada schema.

| Servicio | Schema | `company_id` de Miguitas |
|----------|--------|--------------------------|
| `matching-ui-odoo` (prod) | `sudataco_facturia` | 41 |
| `odoo-dev` (`--dev`) | `sudataco_staging` | 11 |

El `company_id` 11 en prod es otra empresa: no copiar la lista de un entorno al otro.

**Miguitas no usa Odoo.** Una empresa de `MIGUITAS_EMPRESAS` que no esté en el mapa empresa → perfil (`odoo/empresa_profile.py`) ni tenga integración Odoo cargada recibe `403` en las rutas Odoo (`miguitas/access.py::odoo_blocked`, aplicado en `api/profile.py`). Sin ese bloqueo caería al Odoo por defecto (`ODOO_BASE_URL`, Dinner). El resto de las empresas sin mapa ni integración **sigue** cayendo ahí. Test: `tests/test_miguitas_odoo_block.py`.

## Flujo

```
GET /api/miguitas/proceso/{n}      → facturas matcheadas + catálogo (preview, no escribe)
POST /api/miguitas/import          → valida, deduplica y POST /facturas (confirm=true obligatorio)
```

1. Preview: proveedor, tipo, alícuotas, categorías y centros de costo propuestos + `issues` por comprobante (campos faltantes o inválidos). Un comprobante con `issues` no se importa.
2. Dedupe: antes de crear se lista `GET /facturas?proveedor_id=` (todas las del proveedor, sin filtrar por fecha para atrapar fechas mal cargadas) y se compara tipo + `punto_venta` + `numero` (como enteros). Las `anulada` no cuentan. Si existe → pill **En Miguitas #id** + warning (no es “otra” factura distinta: suele ser la misma ya cargada). **No** bloquea `importable` en preview. Tras un import OK, la UI **no** hace `load()` crudo (eso descartaba PV/número editados); hace preview con overrides y marca esas filas como importadas: cartel verde arriba, borde verde y pill **✓ Importada · Miguitas #id** si las creó ese import (sin el aviso «Ya está en Miguitas», que sería la misma factura), o **En Miguitas #id** si ya estaban. La tarjeta **no se bloquea**: la marca vale para esa combinación de proveedor + tipo + PV + número (`importedOf`); al cambiar alguno se puede importar como otra, y al volver al valor original la marca reaparece.
3. Import: `POST /facturas` por comprobante importable. Devuelve `created` (ids), `skipped_duplicates`, `errors`. Un error de un comprobante no frena los demás. `ok` es `true` solo si se creó al menos uno y no hubo errores.

El alta real (`POST /facturas`) **no** se ejercitó contra producción durante el desarrollo para no crear datos del cliente: los tests la cubren con HTTP mockeado y el payload replica el del front. La primera carga real conviene hacerla con un comprobante de prueba y revisarlo en el front de Miguitas.

### Autosave (como Odoo)

Las ediciones se guardan solas 1,5 s después del último cambio y también al cerrar el panel (`pagehide` con `keepalive`). Al reabrir el proceso, el preview vuelve con ellas. El resumen muestra «Guardando…» / «Cambios guardados» / «Error al guardar los cambios».

- `PUT /api/miguitas/proceso/{n}/draft` → tabla `miguitas_drafts` (una fila por proceso, se crea sola; `miguitas/drafts.py`). No usa `process_conversions` porque exige una fila en `export_templates`, compartida con FacturIA.
- Se guardan **solo los campos tocados**; el resto se vuelve a matchear al abrir. Cada comprobante lleva una huella (proveedor, CUIT, tipo, número original): si FacturIA reprocesa y cambia, esa edición se descarta.
- La marca **✓ Importada** se restaura solo si Miguitas todavía tiene la factura (una anulada se puede volver a cargar).
- **Restaurar** (`#btnRestore`, flecha redonda junto a Ampliar): vuelve **todo el proceso** a los datos originales, incluidas las líneas y comprobantes borrados o excluidos, y pisa lo guardado. Pide un segundo click («¿Descartar tus cambios?», vence a los 5 s). No toca lo ya cargado en Miguitas.
- `GET /api/miguitas/proceso/{n}?regenerate=true` ignora lo guardado (lo usa Restaurar). Si no se puede leer lo guardado, el preview abre igual, avisa y no autoguarda.
- MCP: `preview_miguitas` muestra las ediciones guardadas e `import_miguitas` las usa; sin `only`, no envía excluidos ni borrados.

### Leyenda de PV y Número

Debajo del campo aparece «Necesita de 1 a 5 números.» (PV) o «Necesita de 1 a 8 números.» (Número) mientras no cumple, y desaparece al tipear un valor válido. El estado de la tarjeta e Importar se actualizan en el momento. Código: `static/js/miguitas/draftSave.js` (`docNumberHint`); los límites son los de `validate_payload`.

### IVA en el pie (editable)

Una fila por alícuota: se elige el porcentaje en un desplegable con `GET /maestros/alicuotas-iva` (hoy 27%, 21%, 10.5%, Exento, No gravado) y **el monto se calcula solo** (neto × alícuota). Viene elegida la alícuota detectada en la factura.

- **El monto no se puede escribir a mano:** Miguitas rechaza el alta con `422 El total no coincide con neto, IVA y otros impuestos […] se admite una diferencia de hasta $0,02` (probado contra el Miguitas real el 2026-12-24 con IVA $1.500,00 en vez de $1.508,94).
- El neto queda fijo. Si el total no coincide con el de la factura (`importe_total_factura`) se avisa debajo del Total, sin bloquear.
- Si el IVA que trae la factura difiere en más de $0,02 de la cuenta, el preview usa el calculado y lo avisa (`matching.align_iva`); hasta $0,02 se respeta el de la factura.
- Con varias alícuotas detectadas cada fila conserva su neto. No se agregan, quitan ni repiten filas.
- Al editar viajan `importe_neto` y `alicuotas_iva: [{alicuota_iva_id, importe_neto}]`, y se guardan con el autosave. Mandan sobre las líneas (`matching.apply_alicuotas_override`); un `importe_iva` por fila se ignora. Un desglose guardado que no cierra con el neto se descarta y vuelve el detectado (`matching.usable_alicuotas`).
- Editar o borrar una línea mueve el neto y el IVA si hay **una** alícuota.
- Código: `static/js/miguitas/iva.js` (cálculo, sin DOM) y `totalsFooter` en `render.js`. El preview devuelve `iva_rows` por comprobante.

### Selector de proveedor (buscable)

En el preview (Lista y Carrusel) el proveedor es un combobox con filtro mientras se escribe: todos los tokens deben aparecer, en cualquier orden, y también matchea dígitos del CUIT (`gordo 20` encuentra `GORDON DAN ALAN · 20-…`). `Enter` elige la primera opción, `Escape` vuelve al valor anterior. El filtrado es local (el catálogo de Miguitas es chico), sin búsqueda remota ni botón «Crear».

Usa las mismas piezas que la tabla Odoo (`static/js/combobox/dropdown.js`: `openComboboxList`, `dismissCombobox`, `installComboboxGlobalListeners`) y `filterOptions` de `utils/options.js`; las opciones van como `{id, name, vat}`. En `miguitas/app.js` solo quedan `combobox()` (arma el DOM) y `attachCombobox()` (eventos). Elegir un proveedor limpia el issue «sin match», recalcula totales y re-renderiza.

### MCP

`preview_miguitas(process_number)` y `import_miguitas(process_number, confirm=true, overrides=[…])` (ver [mcp.md](mcp.md#miguitas-gastos)). Mismo motor que la API; no pasa por `confirm_invoice_preview`.

## Variables de entorno

| Variable | Default | Uso |
|----------|---------|-----|
| `MIGUITAS_BASE_URL` | `https://sisp.miguitas.site` | Base (se agrega `/api` si falta) |
| `MIGUITAS_EMAIL` | — | Cuenta **Operador** |
| `MIGUITAS_PASSWORD` | — | Clave. Solo en `.env` / Secret Manager |
| `MIGUITAS_EMPRESAS` | vacío (sin restricción) | Ids de empresa FacturIA habilitados, separados por coma. Ver «Integración con FacturIA» |
| `MIGUITAS_CATALOG_TTL` | `300` | Segundos de cache de maestros (`invalidate_catalog_cache()` en tests) |
| `MIGUITAS_TIMEOUT` | `30` | Timeout HTTP |
| `MIGUITAS_CATEGORY_AI_ENABLED` | `1` (si hay `DEEPSEEK_API_KEY`) | `0` apaga. Sugiere **categoría y centro de costo** por LLM si memoria/historial/fuzzy no alcanzan |

Las credenciales se compartieron por chat: conviene pedir al cliente que las rote al terminar y guardarlas solo como secretos.

## Síntomas frecuentes

| Síntoma | Causa |
|---------|-------|
| `403 No tenés permisos` en maestros / alta | Se está usando la cuenta `Integraciones` en vez de `Operador` |
| `401` repetido | Credencial inválida o cuenta desactivada (un `401` aislado se resuelve solo con re-login) |
| Proveedor sin match | No está en `/proveedores` activos de Miguitas (el alta de proveedor no se hace desde acá) |
| «Sin match seguro de proveedor. Sugerido: X (74%)» | Solo hubo parecido débil (otro CUIT). Si es el mismo, elegirlo en el selector; si no, falta darlo de alta en Miguitas |
| `403 Miguitas no está habilitado…` | La empresa del proceso no está en `MIGUITAS_EMPRESAS` |
| Desde FacturIA staging: «No se encontró el proceso N» | Se abrió el panel de producción. `matching-ui-odoo` debería redirigir a `odoo-dev`: ver «Staging abre producción» en [api.md](api.md) |
| FacturIA no marca el import como completado | Faltan `import_id`/`token` en la URL del iframe, o el webhook falló (ver `facturia_webhook` en la respuesta) |
| `422` al importar | Algún campo requerido faltó o los importes no cierran (ver `errors[].detail`) |
| Fecha de emisión muy lejana en facturas existentes | Datos de prueba del cliente; el dedupe usa la fecha real del comprobante |
| No se ve la barra para mover un comprobante de izquierda a derecha | `.comprobanteTableMount` la oculta (Odoo usa `#tableHScroll`); `.miguitasLineMount` / `.miguitasItemsMount` la vuelven a mostrar en `styles.css`, después de esa regla. Si se ve gris clara: falta `scrollbar-color: auto` (se hereda de `.tableScroll`) |

## Qué no hace

- No da de alta proveedores ni maestros.
- No edita ni anula facturas existentes (solo crea).
- No usa el endpoint de reemplazo (`/facturas/{id}/reemplazo`).
