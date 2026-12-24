# Padrón Excel / Sheets (clientes sin Odoo)

UI admin: `/static/padron_excel.html`. API: `/api/padron-excel/*`.

Matching de proveedores/productos/conceptos/forma de pago contra un padrón del cliente (sin Odoo).

## UI principal con `?excel_user=1`

Para mostrar al cliente el matching Excel **dentro de la UI de proceso** (misma grilla que Odoo):

```
/static/?excel_user=1&proceso=123&empresa=1
```

Alias de demo (mismo modo; `company_id` del padrón fijado a `0`):

```
/static/?pepe=1&proceso=123
```

Comportamiento:

- `GET /api/proceso/{n}?excel_user=1&empresa=…` regenera filas desde `json_data` con `load_padron` (respeta TTL del Sheet; no fuerza re-lectura en cada F5). `empresa` se envía siempre que haya una activa (URL / proceso); si no viene, el backend usa la del proceso.
- `GET /api/padron-excel/data?empresa=&company_id=` también acepta `empresa` (default de `company_id` si este se omite).
- Match proveedor (CUIT / fuzzy), producto (+ UoM) y **concepto** si el Sheet trae conceptos (best-effort).
- Sin import Odoo, sin columnas/OC de purchase matching. También se ocultan Rubros, Diario y Cuenta (solo Odoo).
- Badge «Padrón Excel»; botones **Restaurar original** (descarta conversión y regenera desde FacturIA) y **Re-matchear** (vuelve a leer el Sheet).
- Los combobox **Proveedor** / **Producto** / **Concepto** listan el padrón del Sheet (no Odoo). FacturIA no trae concepto aparte: el match inicial es fuzzy sobre la descripción de línea; el desplegable sirve para corregir a mano.
- **Copiar / Descargar CSV** exportan la **grilla visible** (labels y valores de preview: proveedor/producto matcheados, Concepto, montos). No usan el CSV de import Odoo (`POST /api/csv`), que sigue siendo el de modo Odoo.
- Con **`?pepe=1`**: la **grilla** muestra las 12 columnas Gastos (editables). **Mes** / **Sucursal** / **Mes de pago** listan valores únicos de la pestaña Config del Sheet. **Estado de Deuda** default **Pagado**. Copiar/Descargar CSV usa los valores de esa grilla. **Enviar al Sheet** (tras revisar) + selector de **pestaña**: `POST /api/padron-excel/sheets/append` con `sheet_title`/`sheet_gid` elegidos (hace falta share **Editor**); Copiar/Descargar quedan como fallback.
- Si el Sheet no está compartido a la SA, `excel_padron.sheet_error` en la respuesta y mensaje en status.
- La UI admin (`padron_excel.html`) sigue para configurar fuentes; no reemplaza este deep link.

## Fuentes (prioridad)

1. **Google Sheets privado + service account** (recomendado): el cliente comparte el Sheet en Viewer a la cuenta de servicio; no hace falta “Publicar en la web”.
2. **Excel subido a Drive** (mismo `spreadsheet_id`, sin convertir a Hoja de Google): la Sheets API responde 400 `must not be an Office file`. El backend baja el `.xlsx` con la Drive API y lee cada pestaña. El `gid` en ese caso es el índice de la pestaña (`0`, `1`, …). Compartir como Lector al SA alcanza para leer. **Enviar al Sheet** escribe en ese mismo archivo: agrega las filas en la pestaña elegida y vuelve a subir el libro (`files.update`). El link, el nombre y el id no cambian. Hace falta share **Editor**. `.xls` y `.ods` siguen sin servir.
3. Google Sheets publicado (`pub?output=csv`) — compatibilidad con el setup anterior.
4. Upload `.csv` / `.xlsx` por tipo: proveedores, productos, formas de pago, conceptos (sin auto-refresh).

Config y archivos en `data/padrones/` (JSON + `files/`). El matching en UI principal (`?excel_user=1`) **reusa el Sheet en caché** según `refresh_minutes` (default 2) para evitar HTTP 429 de Google; si el export falla y hay caché previa, se usa stale. El iframe admin / `force_refresh=1` sí puede forzar re-lectura. El export CSV de Google reintenta con backoff ante 429.

### Compartir Sheet de forma segura

1. En GCP: crear service account + JSON key.
2. En el server: `GOOGLE_SERVICE_ACCOUNT_JSON` = path al JSON **o** el JSON crudo.
3. Pedirle al cliente:
   - **Solo lectura** (matching / CSV): **Compartir → Viewer (Lector)** al mail `…@….iam.gserviceaccount.com` (sin publicar).
   - **Enviar al Sheet** (write-back vía API): **Compartir → Editor** al mismo mail. Viewer no alcanza para escribir.
4. Guardar en config el `spreadsheet_id` (de la URL `/d/<id>/edit`) y opcionalmente `sheet_gid`. Si pegan la URL `/edit`, el backend extrae id/gid.

SA ya creada en proyecto `fudo-481618` (mismo que [`deploy.sh`](../deploy.sh)):

- Email: `facturia-padron@fudo-481618.iam.gserviceaccount.com` — **esta** es la cuenta que lee/escribe Sheets.
- Key local (gitignored): `secrets/facturia-padron-sa.json`
- Env: `GOOGLE_SERVICE_ACCOUNT_JSON` apunta a esa key
- `devops@sudata.co` es solo la cuenta humana de deploy GCP (Cloud Run / Secret Manager); **no** actúa sobre el Sheet.

Sin `GOOGLE_SERVICE_ACCOUNT_JSON`, un Sheet solo compartido (no publicado) **no** se puede leer: el `GET` anónimo falla.

Si el link es válido pero **no** está compartido a la SA, la UI muestra un error claro (`sheet_error`): *«El Sheet existe pero no está compartido como Lector a …»* (antes parecía padrón vacío). Si Enviar al Sheet falla por permisos: *«…no está compartido como Editor a …»*.

## Iframe FacturIA (UI admin Excel)

```
/static/padron_excel.html?embed=1&proceso=123&empresa=1&company_id=0
```

- Oculta panel de fuentes/admin.
- Llama `GET /api/padron-excel/proceso/{n}` (**siempre** baja el Sheet actual salvo `force_refresh=0`).
- Muestra listas del padrón + filas de la IA con fuzzy match (scores).
- Contrato análogo al iframe Odoo (`?embed=1&proceso=`): el cambio en FacturIA es apuntar el iframe a esta URL.

## Padrones y matching

| Tipo | Columnas | Matching |
|------|----------|----------|
| Proveedores | razón social, nombre fantasía, CUIT | Nombre fuerte (sin S.A. / S.R.L. / S.A.S., umbral 90) → CUIT dígitos exactos (100) → fuzzy razón/fantasía, también sin S.A. / S.R.L. / S.A.S. (nombres de menos de 4 caracteres solo si son iguales; [detalle](match-proveedor-sin-tipo-societario.md)). «LA ALEMANA S.R.L» es «La Alemana». Un CUIT de otra empresa no pisa ese nombre. En la entrega por template, si **Coincidir con** es CUIT/CUIL/DNI, el lookup usa el CUIT de la factura y ese hit gana al nombre OCR; si el CUIT no está en la hoja, sigue el nombre |
| Productos | nombre, unidad de medida | Fuzzy nombre; UoM del padrón + aliases (`kg`/`kilos`, `un`/`uds`) |
| Conceptos | nombre, categoría opcional | Fuzzy; categoría por lookup (o columnas 8–9 del sheet de referencia) |
| Forma de pago | nombre | Fuzzy |

Si solo hay una columna de nombre (sheet de referencia), se mapea a razón social / concepto y CUIT/UoM quedan vacíos.

### Coincidir con CUIT en la preview de Gastos

- **Síntoma:** la columna Cuit de la preview muestra el documento de la factura, y Proveedor resuelve otra empresa (p. ej. CUIT de Demo Limpieza y nombre `LA MADRID S.R.L.`).
- **Causa:** Proveedor suele tener origen razón social y **Coincidir con = CUIT**. El lookup usaba el texto de la columna (el nombre), y con tilde el wire por nombre corría antes del CUIT.
- **Comportamiento actual:** la clave es el CUIT de la factura (`proveedor.cuit` / `cuit_proveedor` / `cuit`). Un hit único gana al nombre, al historial y a la IA. Si el CUIT no está en la hoja, se usa el nombre.
- Tests: `test_cuit_match_uses_invoice_cuit_despite_other_razon_social`, `test_cuit_match_beats_listed_name_when_suggest_on`, `test_cuit_miss_falls_back_to_invoice_name` en `tests/test_template_entrega.py`. Tras el deploy, recargar la conversión.

## Endpoints

Ver [api.md](api.md#padrón-excel).

- **Listar hojas** (SA): `POST /api/padron-excel/sheets` con URL `/edit` compartida al SA.
- **Primera fila (headers)**: `POST /api/padron-excel/sheets/row` (`sheet_gid` / `sheet_title`). Alias: `/sheets/column`.
- **Entrega por template**: `GET /api/padron-excel/entrega?id_cliente=&proceso=&id_template=` — columnas de `export_templates` (MySQL, `PROCESS_SCHEMA`) con `is_dropdown` y match Excel. Ver [api.md](api.md#entrega-por-template).

La preview de FacturIA (**Previsualización de conversión**) es **una fila por factura** cuando la hoja no tiene columnas `items[]`. Coincidir con (Proveedor, Concepto, Forma de pago, Categoría) no multiplica filas. Si la entrega manda una fila por ítem, FacturIA las alinea por posición: Mes muestra una fecha, la fecha no es la de esa factura y un total vacío hereda el monto de la siguiente. Mes es el mes en español; Fecha es `DD/MM/YYYY`; Monto es el total de esa factura o vacío; Forma de pago no se predice con IA (solo un nombre del padrón). La flechita bajo la celda es el texto crudo: si la celda viene vacía, la UI muestra ese crudo. Detalle y tests: [api.md](api.md#preview-facturia-gastos-una-fila-por-factura).
- **Matching proceso FacturIA** (padrón al día): `GET /api/padron-excel/proceso/{n}` (`force_refresh` default true).
- **UI principal**: `GET /api/proceso/{n}?excel_user=1` (o `?pepe=1`) — ver sección arriba.

`facturas_from_json_data` / `parse_process_json_data` aceptan el wrap clásico `json.factura` y el canónico FacturIAs `{cabecera, items}` (sin clave `factura`). Sin eso, la entrega ve factura vacía: Proveedor no cablea (cae a «Otros»), Concepto/Sucursal no tienen contexto JSON para DeepSeek y Restablecer puede inventar Mes/Sucursal con IA.

**Local vs staging:** editar plantillas en FacturIAs Docker escribe en MySQL `facturias` local. odoo-dev / `/entrega` con `PROCESS_SCHEMA=sudataco_staging` lee staging. Si destildás Sugerir en Sucursal en local y la preview sigue llenándola, staging puede tener aún `lookup_suggest=1` — sync con `scripts/sync_pepe_local_to_staging.py` o UPDATE en staging.

Lógica (en `padron/excel/`): `excel.py`, `excel_user.py`, `pepe_schema.py` (layout Gastos Pepe), `template_entrega.py` (proyección `source_value` + `is_dropdown`), `sheet_loader.py`, `sheet_client.py` (auth y HTTP), `drive_xlsx.py` (`.xlsx` en Drive), `google_sheets.py` (pestañas y Enviar al Sheet), `process_to_invoice.py`, `catalog_excel.py`, `persistence/export_template_store.py`, `api/route_padron_config.py` / `route_padron_sheets.py` / `route_padron_facturas.py`, path Excel en `core/process.py`.

## Export Gastos Pepe (`?pepe=1`)

Columnas fijas (mismo orden que la planilla del cliente):

`Mes | Sucursal | Proveedor | Concepto | Fecha | Monto | Fecha de pago | Mes de pago | Forma de pago | Categoría gasto | Observación | Estado de Deuda`

- UI principal: grilla editable (`pepe/gastosUi.js`) + CSV (`buildPepeGastosCsv`) + selector de pestaña + **Enviar al Sheet** (`POST /api/padron-excel/sheets/append`). Estado de Deuda default `Pagado`. **Categoría gasto**: valores únicos de la hoja Gastos (`CMV`, `Gastos Fijos`, `Gastos Var`, `Financieros`, `Impuestos`, `Retiro Socios`, …).
- Admin: `GET /api/padron-excel/facturas/export/csv` → `pepe_gastos_values`.
- Matching sigue leyendo el padrón desde la pestaña Config (`Proveedores` / `Conceptos` / `Forma de Pago`).
- Write-back genérico: el front manda `sheet_title`/`sheet_gid`; opcional `id_template` para el ancho de columnas de la plantilla. Escribe **justo debajo** del bloque contiguo de esa pestaña. Si el archivo es un `.xlsx` de Drive, el reemplazo es el mismo archivo (no se convierte a Hoja). Alias Pepe: `/gastos/append` (si no hay pestaña → `gastos_sheet_gid`). Sin dedupe automático en v1. Tras el envío se invalida la caché del padrón / historial Gastos.
- Scopes SA: `spreadsheets` + `drive` (con solo `spreadsheets` / `drive.readonly` Google puede devolver 403 al escribir aunque el Sheet esté en Editor).

## Concepto + Categoría con IA (memoria = hoja Gastos)

Generalizable a cualquier cliente Excel: **un** DeepSeek genérico + historial del Sheet (no fine-tune por tenant).

| Pieza | Detalle |
|-------|---------|
| Flag | `FACTURIA_CONCEPT_AI_ENABLED=1` + `DEEPSEEK_API_KEY` (mismo key que UM) |
| Modelo | `deepseek-flash` (opcional `FACTURIA_CONCEPT_AI_MODEL`) |
| Cuándo | Cualquier columna del template con **Coincidir con** (una lista del Sheet). Si **Coincidir con** es CUIT/CUIL/DNI, el lookup usa el CUIT de la factura y ese hit gana aunque la razón social OCR esté en la lista; si el CUIT no está en la hoja, sigue el nombre. Si el texto de la factura ya es un valor de esa lista (mismas letras: mayúsculas, acentos, S.A./S.R.L.), se usa ese valor. **Concepto / categoría:** sin tilde **Sugerir** → historial de Gastos + fuzzy; con tilde → IA. **Otras columnas vinculadas (Sucursal, Forma de pago, Proveedor, …):** sin tilde → **no autocompleta** (queda vacío; el dropdown sigue para elegir a mano); con tilde → IA / matching / memoria. Campo vacío + tilde (Concepto `static` `''`, Sucursal, Categoría, …) **igual** llama DeepSeek: el raw del campo queda vacío y los textos de ítem van solo como evidencia. Si la IA está apagada, falla o no deja valor, queda el más parecido de la lista aunque el score sea bajo; «Otros» no gana ese paso si hay otra opción. Sin ningún contexto de factura (sin proveedor ni ítems), la celda queda vacía. **Mes / Mes de pago** no usan IA ni historial: se derivan del `cabecera.fecha` (o fecha de pago; si falta, la misma fecha) → nombre en español minúsculas de la lista Config (`marzo`). **Estado de Deuda** con default estático `Pagado` lo conserva; sin OCR/estático no se inventa `Debe` con IA/historial. La grilla (`?excel_user=1`) no tiene la tilde. «EFECTIVO» es «Efectivo» y «Pan Frances por mayor» es «Pan Francés por mayor», aunque el historial diga otra cosa. Razón social: «La Alemana» y «LA ALEMANA S.R.L» salen «La Alemana»; «MERCADOLIBRE S.R.L» es «Mercado Libre». Si no es esa empresa, queda el nombre más parecido de la lista aunque el score sea bajo; «Otros» no gana si hay otra opción. Una factura sin razón social queda vacía. El historial de otro proveedor (p. ej. Gran Crianza) no se copia a esa factura |
| Memoria | Pestaña Gastos (`gastos_sheet_gid`, default Pepe `541219037`): concepto mayoritario del proveedor + top-K ejemplos |
| Listas | Conceptos de Config; categorías = únicos de «Categoría gasto» en Gastos (no solo Fijos/Var) |
| Categoría sin map Config | Si fuzzy acierta concepto pero no hay categoría → se **infiere** del historial Gastos (mismo concepto/proveedor) |
| Batch | 1 llamada JSON por comprobante; cache `(company_id, proveedor, descripción)` |
| Validación | Con tilde, una respuesta que no es exactamente un valor de la lista se ajusta a la opción más cercana de esa columna. Si la IA no contesta, queda el más parecido aunque el score sea bajo. Un valor de otra lista (un concepto en Categoría gasto) no se deja: se ajusta a la lista de esa columna. |
| Origen compartido | Concepto y Categoría no usan el mismo origen. La preview guarda la edición sobre ese origen: si las dos leen `cabecera.descripcion_linea_1`, Categoría muestra el concepto (`Bebidas`, `Insumos`) y no `CMV` o `Gastos Insumos`. Categoría queda sin origen; el texto del ítem igual se usa para elegir de su lista. |

Aprendizaje sin modelo custom: el operador corrige en la UI, **Enviar al Sheet** (o pega el CSV), y la **próxima** factura ya ve esos ejemplos.

### Forma de pago por producto (conversiones de plantilla)

Además del historial de Gastos **por proveedor**, la entrega reusa la última conversión guardada de **esa misma plantilla** (`process_conversions.converted_data` en formato hojas FacturIA).

| Pieza | Detalle |
|-------|---------|
| Clave | Producto/concepto de la fila (p. ej. `Descripcion linea 1` = `Panificados`), no solo el proveedor |
| Valor | `Forma de pago` confirmada (y otras columnas no-concepto del mismo save) |
| Orden | Texto de la factura si ya es un valor de la lista → **memoria por producto** → IA/fuzzy/historial Gastos |
| Empates | En un mismo save, la **primera** fila con ese concepto gana (proceso 130: `Panificados`→`Mercado Pago` antes que `Efectivo`) |
| Caso | Procesos 130/143 + `test_plantilla1`: tras guardar Mercado Pago para panificados, el 143 debe sugerir Mercado Pago |
| Cabecera vacía | Si la plantilla mapea concepto a `cabecera.descripcion_linea_1` (sin texto en OCR), se usa la descripción del ítem FacturIA para fuzzy/IA y luego la memoria producto→forma |
| Concepto estático vacío | Origen `static` + `''` (p. ej. Gastos Pepe): el **raw del campo** llega vacío (no hereda `descripcion_linea_1` ni la descripción del ítem como si fuera OCR de Concepto). Con tilde **Sugerir**, DeepSeek igual corre y elige de la lista Config usando el JSON FacturIAs (proveedor, textos de ítems, totales) como contexto — no como valor del campo. Sin tilde (solo concepto/categoría): historial/fuzzy; sin contexto de factura puede quedar vacío. Sucursal u otras no-concepto sin tilde quedan vacías |
| OCR ≠ concepto | Si el proveedor tiene **un solo** concepto en memoria (130: La Alemana→Panificados), la forma de pago se reusa aunque el OCR diga otra etiqueta (p. ej. Pan Frances) |

Código: `persistence/template_sheet_memory.py`, hook en `padron/excel/column_suggest.py`. Tests: `tests/test_template_sheet_memory.py`.

Consumo orden de magnitud (flash): ~1 llamada / comprobante, ~1.5–3k tokens → **≪ USD 0.001**; rematch/F5 con cache = 0 llamadas extra.

Código: `padron/excel/excel_concepts.py`, `padron/excel/gastos_history.py`, `padron/excel/concept_ai.py`, hook en `core/process.py`. Tests: `tests/test_concept_ai.py`, `tests/test_template_entrega.py`.

## Holistor (asiento resumen)

Tras clasificar gastos (proveedor → cuenta del plan Holistor), `POST /api/padron-excel/holistor/asientos` agrega el mes y genera el Excel de **Útiles → Importar → Asiento**. La preview de FacturIA (`/entrega`) muestra Debe/Haber con el formato de números de la empresa; el usuario lo cambia en Ajustes → Formato de números.

Detalle de columnas, tipos (`HIVC`), plan Tambo y padrón `proveedor→cuenta`: [holistor-asientos.md](holistor-asientos.md).

Código: `padron/holistor/holistor_asientos.py`, `padron/holistor/plan_*.py`, `padron/holistor/asientos_export.py`. Tests: `tests/test_holistor_asientos.py`.
