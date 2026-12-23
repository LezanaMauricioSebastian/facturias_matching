# Guía de usuario — FacturIA → Odoo

Guía práctica para operadores que cargan procesos, revisan el matching y envían facturas a Odoo.

## URL y perfil Odoo

| Tenant | Parámetros en la URL |
|--------|----------------------|
| **Dinner** (default) | `?empresa=1&proceso=123` |
| **Aliare** | `?empresa=1&proceso=123&odoo_profile_test=aliare` |
| **Sudata** (cloud) | `?empresa=1&proceso=123&odoo_cloud=1` o `odoo_profile_test=sudata` |

**Regla:** si trabajás contra Odoo Aliare, la URL **siempre** debe incluir `odoo_profile_test=aliare`. Sin eso, los impuestos se resuelven contra Dinner y los ids no coinciden con Odoo Aliare (el IVA del pie no se sobreescribe correctamente). El parámetro `odoo_profile` (sin `_test`) ya no tiene efecto.

Ejemplo dev Aliare:

```text
https://odoo-dev-….run.app/?empresa=1&proceso=48&odoo_profile_test=aliare
```

## Flujo habitual

1. Abrí la URL con empresa, proceso y perfil correctos.
2. Revisá el matching (proveedor, rubro, diario, cuenta, OC si aplica). El diario inicial viene del padrón y, si ese proveedor ya se cargó antes, del [aprendizaje](#aprendizaje-diario-cuenta-y-rubro). Si lo corregís y esperás autosave, **F5 ya no lo revierte**.
3. Editá lo necesario en la tabla o en el **pie del comprobante** (IVA, otros impuestos).
4. Esperá el autosave (o guardá explícitamente si la UI lo indica).
5. **Importar a Odoo** — crea o actualiza comprobantes y sincroniza impuestos + OC. En la barra de la vista, **Cargar en Estado** elige **Borrador** (defecto, no publica) o **Registrado** (publica en Odoo solo si el sync de ese comprobante sale bien).

## Pie del comprobante (IVA y otros impuestos)

Cada factura tiene un bloque expandible con:

| Campo | Qué es |
|-------|--------|
| **Base imponible** | Subtotal FacturIA (`__fac_subtotal`) en modos header/mixed; suma de líneas en modo line (solo lectura) |
| **IVA 21 % / 10,5 % / …** | Montos de IVA por alícuota (editables en el pie en todos los modos) |
| **Otros impuestos** | IIBB, percepciones, etc. (editable) |
| **Total** (pie) | Base + IVA + otros (solo lectura) |

### Cuándo editar arriba vs abajo

| Modo | Dónde editar IVA | Pie IVA |
|------|------------------|---------|
| **line** / **header** / **mixed** | Solo el **pie** (montos). En la tabla queda **IVA** (%) | Editable |

Los montos de IVA y de otros impuestos **no** se editan en columnas de la tabla (mismo criterio que Odoo: impuestos en la línea, importes abajo). Si hay varias líneas con la misma alícuota, el pie muestra la suma / el encabezado FacturIA.

Si corregís **IVA** en la línea (p. ej. FacturIA leyó 21 % y era 10,5 %), el pie cambia de etiqueta y **conserva el monto**: no quedan las dos alícuotas y a Odoo va la nueva. Si el monto también estaba mal, editalo en el pie.

Si editás el IVA en el **pie**, esos montos son los que se envían a Odoo al importar (no el cálculo automático por línea cuando marcás override).

### IVA fijo y cambio de Precio

Si el IVA del **pie** ya está fijado (editaste el pie o vino de FacturIA y no es simplemente `precio × %`), al cambiar **Precio** o **Cantidad** el pie **no se recalcula** solo: se mantiene el monto fijo cuando hay override / header.

En modo **line** sin override de pie, al cambiar precio/cantidad se puede realinear el pie desde las líneas (`syncFacIvaMontosFromLines`).

### Formato de números

Los montos de la grilla, el pie y los totales se muestran con el formato de la empresa (Ajustes de FacturIA → Formato de números: separador decimal y de miles). El usuario lo cambia ahí; al recargar el matching se lee el valor nuevo. La UI sigue aceptando montos escritos en formato argentino (`53.515,40`) y en el formato elegido. Al importar, el servidor interpreta esos formatos en el pie y en otros impuestos.

## Otros impuestos (IIBB / percepciones)

- En la tabla ves el **dropdown** “Otros impuestos” (y slots extra con +). Los **montos** se editan en el **pie**, no en columnas de monto.
- El **pie** desglosa otros impuestos **como trae FacturIA** (labels: **IIBB** / **Percepción IVA** / **Impuesto Interno** + montos) mientras no hayas elegido impuesto en las líneas. El campo FacturIA `otros_tributos` se muestra como **Impuesto Interno** (no como “Otros tributos”).
  - En las **líneas**, el usuario asigna los impuestos Odoo a mano (col 2/3 solo si esa línea tiene más de uno con el +).
  - Cuando asignás un impuesto Odoo **del mismo tipo** que el monto FacturIA de ese slot, el pie **pasa a mostrar ese nombre Odoo** (y el monto). Elegir **Impuesto Interno** en la 1ª línea no pisa la fila **IIBB** del pie ni duplica Interno.
  - Si agregás columnas con **+** **o** elegís un impuesto extra en otra línea (p.ej. IVA Adicional 20%) y todavía no hay monto, el pie **igual muestra esa fila** (monto vacío) para que lo cargues ahí.
  - Si FacturIA trajo montos y en las líneas no cubrís todos (p.ej. falta Impuesto Interno), el pie muestra un **aviso**: «No asignaste en las líneas todos los impuestos de la factura…».
- Al editar un monto del pie, se **reparte** entre las filas que tienen ese impuesto asignado (proporcional a cantidad × precio). Si nadie lo tiene, el monto queda guardado en la primera fila para el pie, pero la columna **Total** de la línea **solo suma** los “otros” cuyo impuesto está **asignado en esa fila**.
- Los montos (repartidos en las filas) al importar pisan las líneas tax de Odoo (junto con los `tax_ids` de IIBB del padrón).
- El dropdown se arma **desde Odoo del perfil activo**: **todos** los impuestos del tenant (orden alfabético). La alícuota ya elegida en **Impuesto IVA** de ese comprobante no aparece en Otros Impuestos, en ninguna línea (`IVA 21%` si el IVA es 21; `IVA 10,5%` si es 10,5). El resto de alícuotas, `IVA Adicional` y las percepciones siguen en la lista.

## Solo encabezado / 1 línea

- Si un comprobante tiene **1 sola línea**, se trata como **Encabezado**: **sin pie** (no se muestra Base imponible / IVA / Total abajo). Los montos de IVA y otros van **en la fila**.
- Si tiene **varias líneas**, el **pie** queda visible (montos ahí, como Odoo).
- Un **proceso puede mezclar** comprobantes de Encabezado (1 línea) y con varias líneas. En **Lista**, si hay **≥2** comprobantes y **todos** son de 1 línea, la vista unificada (una sola tabla) se aplica **sola** — ya no hay tilde «Vista unificada».
- El tilde global **Solo encabezado** (barra superior del proceso) colapsa **todas** las facturas multi-línea a una (precio = subtotal FacturIA; IVA y otros del encabezado van a la fila). **Destildar** restaura las líneas originales de cada comprobante; **Restaurar original** sigue siendo el reset completo del proceso. Al quedar 1 línea se oculta el pie (y, con ≥2 facturas, entra la vista unificada). Ya no hay tilde por factura.

La columna **Subtotal** (cantidad × precio, sin impuestos) está **siempre** visible, justo antes de **Total**.

Comprobantes **ARCA** suelen llegar sin ítems (`items: []`). En ese caso la carga arma **una** línea con cantidad `1`:

- **Factura A** (subtotal/neto > 0): Precio = subtotal. El IVA queda en la fila (comprobante de 1 línea). Subtotal = neto; Total ≈ neto + IVA.
- **Factura B** o tique **109** (subtotal e IVA en 0, solo total): Precio = total (IVA no discriminado). Subtotal y Total muestran el total; Monto IVA queda 0.
- **Factura C**: Precio = subtotal (en ARCA/OCR suele coincidir con el total). Impuesto IVA = `IVA No Corresponde`.

No se usa el total como precio en Factura A: la UI sumaría el IVA otra vez. Si el proceso ya tenía conversión guardada con precio vacío, al recargar se completa solo si cantidad y precio siguen vacíos; un precio que hayas editado no se pisa. **Restaurar original** regenera desde FacturIA.

## Aprendizaje (diario, cuenta y rubro)

El diario **sí entra en el aprendizaje**, junto con la cuenta y el rubro. La clave es el **proveedor** (`partner_id`), no el producto.

Al abrir un proceso **nuevo** (sin conversión propia de ese proceso):

1. El padrón sugiere diario, cuenta y rubro a partir del proveedor.
2. Si ese mismo proveedor ya tuvo una conversión guardada en la **misma empresa** (y el mismo template), se usa el último diario, la última cuenta y el último rubro de esa conversión.
3. La conversión más reciente gana. Se miran unas 100 conversiones recientes. No hay tabla aparte: se lee `process_conversions`.
4. El id aprendido solo se aplica si sigue existiendo en el catálogo de Odoo del perfil activo. Si no, queda la sugerencia del padrón.

Si corregís el diario y el autosave guarda la conversión, la próxima factura de ese proveedor en otro proceso reusa ese diario **en todas las líneas del comprobante** (no solo la primera). Recargar **el mismo** proceso no vuelve al padrón: manda la conversión guardada.

Qué **no** hace este aprendizaje:

- No aprende el diario a partir del producto, ni de un mix producto + proveedor.
- No aprende el nombre del producto. Eso es otra memoria: proveedor + etiqueta de la línea → producto y UM. Ver [purchase-oc.md](import-odoo/purchase-oc.md#aprendizaje-de-producto-procesos-pasados).

Detalle técnico: [README § Memoria de diario](README.md#memoria-de-diario--cuenta--rubro). Tests: `test_partner_header_memory.py`.

## Crear proveedor o producto (Central Tickets)

Solo con perfil **Aliare** (`odoo_profile_test=aliare`). Dinner y Sudata no muestran esta opción.

Si en **Proveedor** o **Producto** escribís al menos 2 caracteres y ese nombre no está en Odoo, el desplegable ofrece **Crear «nombre»**. Hay que elegir esa fila: no se crea solo por tipear o por modificar la sugerencia.

| Campo | Qué se crea en Odoo |
|-------|---------------------|
| Proveedor | `res.partner` con el nombre tipeado, `supplier_rank = 1`, y `vat` = CUIT de la fila si existe |
| Producto | `product.product` comprable (`purchase_ok`), unidad **Unidades** del tenant |

El id nuevo queda elegido en la fila y entra al catálogo del combobox.

En Proveedor, **Crear** aparece **después** de la búsqueda en vivo (`GET /api/partners/search`), para no duplicar un contacto que ya existe. Si el nombre coincide exactamente con uno del catálogo, no se ofrece crear. Tras crear, se invalida el catálogo Odoo en cache. Al tipear ≥2 caracteres, la lista la manda la búsqueda live (no el catálogo local): un contacto borrado en Odoo **deja de listarse**.

Endpoints: `POST /api/partners` y `POST /api/products`. En otro perfil responden error. Ver [api.md](api.md#post-apipartners).

## Cargar en Estado

En la barra de la vista, a la izquierda de **Solo encabezado**, hay **Cargar en Estado**. Vale para Dinner, Aliare y Sudata. En el modo Excel (sin Odoo) no se muestra.

| Opción en la UI | Valor enviado | Qué hace |
|-----------------|---------------|----------|
| **Borrador** (defecto) | `target_state: "draft"` | Crea o actualiza el comprobante y no lo publica. Si el payload no trae `target_state`, es esto. |
| **Registrado** | `target_state: "posted"` | Igual que borrador y, si el sync de ese comprobante sale bien, llama `account.move.action_post` |

La etiqueta de la UI es **Registrado** (así está en la captura de Central Tickets). En Odoo ese estado es `posted`.

Orden, siempre:

1. Crear o actualizar el comprobante en borrador.
2. Sincronizar líneas, impuestos y OC.
3. Solo si el paso 2 no falló y elegiste **Registrado**, publicar.

Si el sync falla, el comprobante queda en borrador y el error va en la respuesta. Un comprobante que **ya** está publicado no se re-sincroniza ni se vuelve a postear: el sync solo corre en `draft`.

## Import a Odoo — qué esperar

Al confirmar **Importar a Odoo**:

1. Se crean comprobantes en el estado elegido en [Cargar en Estado](#cargar-en-estado): factura (`in_invoice`) o **nota de crédito** (`in_refund`) según el **Tipo de Documento**, o se actualizan si ya existen (mismo proveedor + número). Con **Borrador** no se publican.
2. Se sincronizan líneas de producto, `tax_ids`, vínculos OC y **montos de impuesto** en las líneas `display_type=tax`.
3. Los montos del **pie** (IVA y otros) **sobreescriben** lo que Odoo calculó por línea — siempre **al final** del sync, después de vincular OC **y** de re-aplicar el precio de la tabla.
4. El **Precio** de la tabla (FacturIA o edición manual) se re-aplica en Odoo después de asignar producto / UM y, si hay **Orden de Compra** vinculada, después del vínculo OC. No se usa el precio de la línea de compra ni el del producto. Luego se aplican los montos de impuesto del pie. En Sudata (Odoo 19, sin purchase) ese restore también corre.
5. En el header de cada factura, **«Buscar OCs similares»** abre las OCs del proveedor. Luego queda «OC: {nombre} ▾»; si elegís no vincular, queda «OC: Sin OC ▾». Al cambiar proveedor, el botón se recalcula dinámicamente.
6. Con producto asignado, la columna **UM** permite elegir otra unidad de la misma categoría del producto (p. ej. Unidades ↔ pack). Al cambiarla se re-escala la cantidad; al importar se envía esa UM a Odoo.
7. Opcional: con OC seleccionada, el checkbox **«Sobreescribir precio de la OC»** (texto arriba, tilde debajo) hace que al importar también se actualice el precio unitario en la orden de compra de Odoo. Sin OC seleccionada, la tilde queda deshabilitada; si el proveedor no tiene OCs, el checkbox no se muestra.

Si el import dice “Actualizadas en Odoo” con “X impuestos”, los montos del pie se aplicaron. Si los montos en Odoo siguen siendo los calculados, revisá la sección [Problemas frecuentes](#problemas-frecuentes).

## Aliare vs Dinner vs Sudata — ids de impuesto

Los **números de id** de `account.tax` no son iguales entre tenants:

| Alícuota | Dinner | Aliare | Sudata |
|----------|--------|--------|--------|
| 21 %     | 63     | 65     | 65     |
| 10,5 %   | 61     | 63     | 63     |
| 27 %     | 65     | 67     | 67     |

No hace falta memorizarlos: la app los resuelve sola **si el perfil en la URL es correcto**.

Sudata no tiene instalado el español de Argentina (`es_AR`) sino el latinoamericano (`es_419`), así que la app pide ese idioma y los impuestos se ven como en Odoo (`IVA 21%`, `Perc IVA`). `Internal taxes` es la excepción: en Odoo no tiene traducción cargada, y el desplegable lo muestra como **Impuestos internos**.

## Variables de entorno relevantes (operaciones / deploy)

| Variable | Uso |
|----------|-----|
| `ODOO_BASE_URL_ALIARE`, `ODOO_USER_ALIARE`, `ODOO_API_KEY_ALIARE` | Credenciales import Aliare |
| `ODOO_BASE_URL_SUDATA`, `ODOO_USER_SUDATA`, `ODOO_API_KEY_SUDATA` / `ODOO_PASSWORD_SUDATA` | Credenciales Odoo Cloud Sudata (`?odoo_cloud=1`). En Cloud Run las públicas van como env; password/API key en Secret Manager |
| `PADRON_TAX_SOURCE_PROFILE` | Tenant del que vienen los ids del padrón Postgres (default `default` = Dinner); se remapean al perfil activo |
| `ODOO_LANG`, `ODOO_LANG_ALIARE`, `ODOO_LANG_SUDATA` | Fuerzan el idioma RPC. Sin setear, la app usa el primer idioma instalado en el tenant: `es_AR` y si no `es_419` |
| `FACTURIA_ODOO_PROFILE` | Perfil por defecto en deploy si la URL no trae `odoo_profile_test` |
| `PROCESS_SCHEMA` | Schema MySQL (`sudataco_staging` / `sudataco_facturia`) para process, conversiones, `product_label_memory` y memoria de diario/cuenta/rubro (desde conversiones) |
| `FACTURIA_UI_ENV` | Opcional: `dev` fuerza pestaña FacturIA; `prod` la oculta. Sin setear, se infiere si `PROCESS_SCHEMA` contiene `staging` |
| `FACTURIA_BASE_URL` | Base FacturIA para el webhook erp-imports (default staging/prod según `PROCESS_SCHEMA`) |
| `FACTURIA_ERP_WEBHOOK_URL` | Override de la URL completa `POST …/api/erp-imports/webhook` |
| `FACTURIA_GCS_BUCKET` | Bucket de PDFs/fotos (default `facturias-sudata`). Prefijos `conversion/` / `conversion-staging/` |
| `FACTURIA_FILE_URL_TEMPLATE` | Fallback HTTP si GCS no tiene el objeto |

Ver `.env.example` para la lista completa.

## Problemas frecuentes

### El IVA en Odoo no coincide con el pie

| Causa | Qué hacer |
|-------|-----------|
| Falta `odoo_profile_test=aliare` en la URL | Agregar el parámetro y recargar |
| No se guardó la edición del pie | Editar de nuevo, esperar autosave, reimportar |
| Factura no está en borrador | Solo se actualizan facturas `draft` |
| Proceso con conversión vieja corrupta | **Restaurar original** y repetir ediciones |
| Elegiste Exento / No Gravado / No Corresponde pero Odoo sigue con IVA 21 % | Con la versión actual el pie se limpia solo; reimportá el borrador `draft`. Si el total en la UI aún incluye 21 %, recargá la página |
| Mandás IVA 21 y en Odoo llega **IVA 10,5 %** (Sudata) | Bug corregido: el catálogo de Sudata está en inglés y la app caía a los ids de Dinner. Con el deploy actual, reimportar el borrador `draft` reemplaza el impuesto. Detalle: [iva-y-import-odoo.md](iva-y-import-odoo.md#iva-21--llega-como-iva-105--en-sudata-nombres-en) |

### El IVA del pie cambia al mover el Precio

Si el **Monto IVA** de la línea está fijo pero el **IVA %** del pie se recalcula al editar **Precio**, recargá la página con la versión actual del servidor. El pie debe respetar el monto fijo (columna IVA monto o valor de FacturIA), no `precio × alícuota`. Detalle técnico: [iva-y-import-odoo.md](iva-y-import-odoo.md#iva-fijo-al-cambiar-precio-o-cantidad).

### Muchas columnas “Otros impuestos” vacías

Versiones anteriores generaban una columna por cada impuesto del padrón. Tras actualizar: recargar proceso o restaurar original. Solo se muestran columnas con monto.

### Error “Valor numérico inválido”

Formatos híbridos raros (ej. `350.0,00`) ya se normalizan. Si persiste, reescribir el monto con formato AR estándar (`350.000,00`).

Si una cantidad tipo litros (`15,175`) o un precio (`1457,256`) aparece como `1` × `1,46`, recargá el proceso o usá **Restaurar original**: era un parseo que tomaba el punto de FacturIA como miles.

### Error “No puedes utilizar el tipo de documento credit_note en una factura”

Odoo no permite un tipo **nota de crédito** sobre un `account.move` de factura. Con la versión actual, si el tipo es NC (p. ej. **NOTAS DE CRÉDITO A**), el import crea `in_refund` (sección de notas de crédito en Odoo), no `in_invoice`. Reimportá el borrador. Si el error sigue, recargá la UI y confirmá que el tipo de documento quedó en NC.

### Error de fecha límite en Odoo

```text
Cualquier apunte contable en una cuenta por pagar debe tener una fecha límite…
```

Completar **fecha de vencimiento** en FacturIA. El import propaga `invoice_date_due` y completa `date_maturity` en apuntes AP/AR. Si sigue fallando, revisar el tipo de cuenta del impuesto IIBB en Odoo.

### Total del proceso mayor que el total en Odoo (falta IIBB / percepción)

**Síntoma (MERITI / 1 línea):** FacturIA trae p.ej. base + IVA 21 % + IIBB → **Total del proceso** correcto, pero Odoo solo queda con base + IVA (falta la percepción).

| Causa | Qué hacer |
|-------|-----------|
| Factura de **1 línea** (sin pie): el aviso de impuestos no asignados antes no se veía | Elegí el impuesto en **Otros impuestos** (p.ej. P. IIBB CABA). El aviso amarillo debajo de la tabla lo pide; el **import se bloquea** hasta asignarlo |
| Monto FacturIA en el total, sin label Odoo en la columna | Mismo: asignar en **Otros impuestos** y reimportar el borrador `draft` |

### Percepción IIBB (CABA, ARBA, …) no coincide al primer import

| Causa | Qué hacer |
|-------|-----------|
| Falta `odoo_profile_test=aliare` en la URL | Agregar el parámetro y recargar |
| Deploy viejo (montos tax antes de re-aplicar precio) | Actualizar servidor y reimportar borrador `draft` |
| No hay línea tax en Odoo (sin etiqueta del impuesto) | Reimportar con versión actual; no debería borrarse el nombre del impuesto |
| Monto solo en pie, sin selección en columna Otros impuestos | Seleccionar el impuesto en la tabla o verificar `otros_impuestos_monto` en el pie |
| IIBB en Odoo Dinner = IIBB+Perc IVA del pie; Perc IVA e Interno quedan en el % de la línea | Varias líneas, cada impuesto en una distinta (no es falta de `odoo_profile`): reimportar el borrador `draft` |
| Pie sin IIBB y dos filas Impuesto Interno; Odoo Interno = IIBB+Interno | Elegiste Interno en la 1ª línea: recargá / reimportá el `draft` (el pie no debe pisar IIBB) |

### El precio en Odoo es el de la OC, no el de la factura

Tras importar con OC vinculada, Odoo puede mostrar el precio negociado en la orden de compra. El import debe restaurar el **Precio** de la tabla (FacturIA). Si ves el precio viejo de la OC: confirmá que el borrador está en `draft`, que la columna Precio en la UI es la correcta, y reimportá con la versión actual del servidor.

### En Sudata el precio llega en 0 o el del producto

Al importar a Sudata (Odoo 19 Enterprise), si la línea tiene producto Odoo puede reemplazar el precio por el del producto (casi siempre 0 en compras). El import actual vuelve a escribir el **Precio** de la tabla después de asignar el producto. Reimportá el borrador `draft`. Sin producto en la línea ese recálculo de Odoo no corre. Detalle: [iva-y-import-odoo.md](iva-y-import-odoo.md#precio-en-odoo-19-al-asignar-producto-sudata).

Si además necesitás que la **orden de compra** quede con el precio de la factura, marcá **«Sobreescribir precio de la OC»** en el header del comprobante e importá de nuevo. El texto está arriba y la tilde debajo; solo aparece si el proveedor tiene OCs y solo se habilita con una OC seleccionada.

Si elegís **Sin OC**, el selector no desaparece: queda **«OC: Sin OC ▾»** para poder abrirlo y elegir otra. Al cambiar proveedor, **«Buscar OCs similares»** y el checkbox **«Sobreescribir precio de la OC»** aparecen o desaparecen según las OCs del nuevo proveedor.

### La OC no aparece en el selector

Se listan **todas** las órdenes de compra **confirmadas** del proveedor (`purchase` / `done`), incluidas las ya recepcionadas y las aún sin recepción. El ranking prioriza el **% de matching** (Score de la tarjeta) y, a igualdad de %, coincidencia de **referencia de pedido** (`partner_ref` ↔ referencia FacturIA, p. ej. `PEDIDO 26.05`); no oculta OCs. Por defecto el modal filtra **Desde** ene-2026 (editable / vaciable). Si ya sabés cuál es, usá también el **buscador** (nombre, ref. proveedor, producto). Si no ves la OC correcta: verificá el filtro de fecha, que el proveedor de la factura sea el mismo partner comercial en Odoo y que la OC no esté en borrador o cancelada. Tras **Buscar OCs similares**, hay que **elegir** la OC en el modal (no se auto-selecciona).

### No encuentro un proveedor que acabo de crear en Odoo

Al **abrir** un proceso, si el catálogo Odoo ya está en memoria (acabás de abrir otro), se reutiliza al instante sin volver a pegarle a Odoo. Solo el primer proceso en frío espera el catálogo completo. Proveedores recién creados: buscá en vivo en el campo Proveedor (≥2 caracteres).

Además, al escribir en Proveedor (≥2 caracteres) la UI **busca en vivo en Odoo**. Usá palabras sueltas o CUIT: `gordo dan alan` / `dan alan` / `20413168091`. El listado del bootstrap sigue cacheado; `?refresh=1` fuerza el listado completo en la UI. En Dinner/Sudata el desplegable lista proveedores (`supplier_rank > 0`) y también contactos con CUIT, aunque Odoo todavía no los haya marcado como proveedor. En **Central Ticket (Aliare)** se listan todos los contactos.

### El CUIT es de un proveedor y la grilla muestra otro

- **Síntoma:** la columna Cuit muestra el documento de la factura (p. ej. `30123456781`) y Proveedor queda en otra empresa (p. ej. `LA MADRID S.R.L.`). Al abrir Proveedor no aparece el proveedor de la factura.
- **Causa:** el contacto existía en Odoo con ese CUIT, pero `supplier_rank = 0`, así que no entraba al catálogo. El matching no encontraba el CUIT y el fuzzy del nombre caía en el único proveedor listado.
- **Qué hacer:** recargá el proceso con el deploy actual. El CUIT de la factura resuelve ese contacto, entra al desplegable y pisa un `partner_id` guardado con otro CUIT. Si el contacto no está en Odoo, Proveedor queda vacío para elegirlo a mano; no se asigna otra empresa.

### Proveedor con id que Odoo rechaza (`res.partner(…)` no existe)

El desplegable **solo** lista contactos del Odoo del perfil activo (`odoo_profile_test` / `odoo_cloud`). Si la conversión guardó un `partner_id` de otro tenant (Dinner vs Sudata), al recargar se **limpia** y hay que elegir el proveedor correcto del catálogo (o crearlo en ese Odoo). No uses ids viejos aunque el nombre se vea familiar.

### En Sudata no aparecen productos (ni UM) en los desplegables

Bug corregido. Sudata corre **Odoo 19**, que eliminó campos que la app pedía (`uom_po_id` en productos, `category_id` / `uom_type` en unidades de medida). Odoo no ignora un campo inexistente: rechaza la consulta entera, así que el catálogo de productos volvía **vacío** y el de UM también. Con el deploy actual ambos cargan y la columna **UM** vuelve a re-escalar cantidades (kg ↔ g, unidades ↔ packs). Detalle: [purchase-oc.md](import-odoo/purchase-oc.md#um-en-odoo-19-sudata).

### Proceso devuelve error 400 al cargar

Algunos procesos tienen `json_data` vacío o corrupto en MySQL. Probar otro número de proceso o pedir corrección del dato en FacturIA.

### Comprobantes ARCA con Subtotal $ 0,00

Si un proceso ARCA muestra Subtotal `$ 0,00` y Total igual solo al IVA (Factura A) o `$ 0,00` (Factura B), recargá el proceso. La carga actual arma una línea con el monto de encabezado. Si había conversión guardada con precios vacíos, recargar completa cantidad/precio solo cuando siguen vacíos. Si ya editaste el precio, no se pisa. **Restaurar original** vuelve a generar desde `json_data`.

### El proceso tarda demasiado en cargar, o dice que no se pudo conectar a MySQL

La carga lee el proceso en MySQL. Si producción no puede abrir una conexión nueva, la pantalla puede quedar vacía. Cuando el servidor alcanza a responder, el mensaje es **«No se pudo conectar a MySQL. Probá de nuevo en unos segundos.»** Si la espera llega a 90 segundos, el mensaje es **«El proceso N tarda demasiado en cargar.»** Con la empresa ya en la URL, ese aviso pide reintentar y no pide elegir empresa.

El servicio reutiliza conexiones MySQL que siguen abiertas, corta un intento de conexión a los 8 segundos y reintenta una vez. Reintentar la carga unos segundos después suele alcanzar cuando el corte es intermitente. Si el error se repite, el bloqueo está entre Cloud Run y el servidor MySQL, no en los datos de la factura.

## Más detalle técnico

- [iva-y-import-odoo.md](iva-y-import-odoo.md) — pipeline de import, modos IVA, regresiones conocidas
- [README.md](README.md) — índice para desarrolladores
- [api.md](api.md) — endpoints REST
