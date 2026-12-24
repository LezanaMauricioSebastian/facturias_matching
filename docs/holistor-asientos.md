# Holistor: asiento resumen de compras

Caso central del estudio Seba (oct 2026): **ARCA / FacturIA → clasificación → Excel Importar asientos → Holistor**.

Flujo acordado:

```text
CSV canónico (proceso FacturIA)
  → Matching plan de cuentas (proveedor + concepto)
  → Gastos clasificados
  → MCP / export → Template Holistor completado
```

## Credenciales (local)

En `.env` (no commitear). Keys legacy con typos y nombres canónicos:

| Legacy (typo) | Canónico |
|---------------|----------|
| `worksspace_holistior` | `HOLISTOR_WORKSPACE` |
| `user_holistior` | `HOLISTOR_USER` |
| `pass_holistior` | `HOLISTOR_PASSWORD` |

Login SaaS: `https://holistorsaas.com.ar/account/login` (Espacios de trabajo).

En Cloud Run se montan desde Secret Manager (`HOLISTOR_WORKSPACE` / `HOLISTOR_USER` / `HOLISTOR_PASSWORD`) vía [`deploy.sh`](../deploy.sh) (prod y `--dev`). Crearlos una vez con `gcloud secrets create` (o agregar versión); el próximo deploy los referencia si existen.

## Plantilla oficial (Útiles → Importar → Asiento)

Fixture: [`fixtures/holistor/importacion_asientos.ods`](fixtures/holistor/importacion_asientos.ods).

### Hoja `Asientos`

| Columna | Obligatorio | Notas |
|---------|-------------|--------|
| Fecha | Sí | Fin de mes del período. En el XLSX exportado va como **fecha Excel** (`DD/MM/YYYY`), no como texto |
| Orden | Sí | En Holistor WEB es el **n° de asiento dentro de la fecha** (UI: Orden 0001). Todas las líneas del resumen mensual llevan el **mismo** valor. El orden de línea es el de las filas del Excel |
| Leyenda | No | Texto del asiento (ej. `Compras ARCA enero 2026`) |
| Número Asiento | Sí | Mismo id de asiento que `Orden` en el export (si `Orden` va 1..N por línea, Holistor parte el asiento y queda desbalanceado) |
| Tipo Cód. | Sí | Ver hoja `Tipos de asiento` |
| Cuenta Cód. | Sí | Código del plan (debe existir e imputable). En el XLSX exportado va **sin puntos** (`11501000`, no `1.1.5.01.000`): Holistor WEB coerce el código con puntos a número y busca la cuenta `1`. El chat muestra el nombre al lado, `1.1.5.01.000 (Mercaderías)`; ese paréntesis no entra al archivo |
| Debe | Condicional | Importe debe (vacío si va al haber). En XLSX: **número ≥ 0**, nunca string `150.000,00` ni signo `-` |
| Haber | Condicional | Importe haber (mismo criterio). NC = monto en el otro lado, no negativo |
| Fecha Alternativa | No | |
| CC Cód. | No | Centro de costo |
| Anticuación | No | |
| Unidades | No | |
| Concepto | No | Concepto de línea |

Cada asiento debe **cuadrar** (suma Debe = suma Haber). Cuentas no imputables o inexistentes fallan el Validar de Holistor.

### Hoja `Tipos de asiento`

| Código | Nombre |
|--------|--------|
| HAPE | Apertura |
| HAUT | Automático |
| HCIE | Cierre |
| HCMV | Costo |
| HIMPO | Importado |
| HIVC | IVA Compras |
| HIVV | IVA Ventas |
| HOTR | Otro |
| HRPG | Refundición de Pérdidas y Ganancias |
| HRT6 | Ajuste por Inflación |
| HSYJ | Sueldos y Jornales |
| HUSR | Manual |

Para el asiento resumen de compras desde FacturIA usamos **`HIVC`** (IVA Compras) por defecto; override con `HOLISTOR_TIPO_ASIENTO`.

## Plan de cuentas por empresa

No es un archivo único. La fuente principal son las integraciones **Google Sheets** configuradas en FacturIA (`https://facturia.sudata.co/client/facturias/integrations`), leídas dinámicamente desde MySQL (`PROCESS_SCHEMA.company_google_sheets_integrations`, activas y sin `deleted_at`) y compartidas como Lector con `facturia-padron@fudo-481618.iam.gserviceaccount.com`.

### Convención de descubrimiento dinámico

Una integración Sheets se reconoce como plan de cuentas **únicamente** si su nombre sigue la convención `plan_cuentas_{empresa}` o `plan_cuentas_{empresa}_{sufijo}` (permite varios planes por empresa, p. ej. `plan_cuentas_tambo` y `plan_cuentas_tambo_inversiones`). Las hojas cuyo nombre no sigue este prefijo (p. ej. `Asiento_tipo` o `Plan_Cluentas_imputables`) no aparecen como planes aunque compartan columnas.

Exclusiones:

- Se descartan slugs genéricos que no representan una empresa (`demo`, `imputables`) y por defecto `plan_cuentas_imputables` / `Plan_Cluentas_imputables`.
- Variable de entorno opcional `HOLISTOR_PLAN_EXCLUDE` (nombres o slugs separados por comas) para excluir integraciones adicionales sin borrarlas en FacturIA.
- Si una sesión MCP tenía seleccionado un plan que pasó a estar excluido, se limpia automáticamente.

Cualquier integración nueva que cumpla la convención aparece automáticamente en el MCP sin tocar código ni JSON. `plan_cuentas_demo.csv` queda fuera del menú. Si se pide una empresa sin plan (o no hay ninguno configurado), el MCP y `/holistor/planes` devuelven `configure_url` apuntando a `{FACTURIA_BASE_URL}/client/facturias/integrations` (default `https://facturia.sudata.co/client/facturias/integrations`, staging si `PROCESS_SCHEMA` contiene `staging`) indicando crear la integración con nombre obligatorio `plan_cuentas_{slug}`.

| Fallback offline / tests | Uso |
|--------------------------|-----|
| [`integrations.json`](../src/facturia_matching/padron/holistor/data/integrations.json) + CSV locales | Se usa solo si `HOLISTOR_PLAN_SKIP_DRIVE=1` / `HOLISTOR_PLAN_SKIP_SHEETS=1` o si MySQL no devuelve integraciones. Sus `aliases` / `label` también enriquecen planes con el mismo slug. |

Si al armar el asiento no se indica empresa/plan, la API y el MCP responden `needs_empresa`; si hay más de un plan para la misma empresa sin selección activa, responden `needs_plan` con la lista. Las dos respuestas traen `decir`: esa frase es la que ve el contador (en español, sin el nombre del flag). Desde el MCP se puede listar planes (`list_holistor_planes`) y fijar el plan activo por empresa en la sesión (`select_holistor_plan`), o pasar `plan=<nombre>` explícitamente (precedencia: `plan` > selección activa > `empresa`).

IVA, Mercaderías y Proveedores se leen de ese plan (descripción `IVA Crédito Fiscal`, alias `MERC` o `Mercaderías`, `Proveedor 1` imputable). `HOLISTOR_IVA_CUENTA`, `HOLISTOR_MERCADERIA_CUENTA` y `HOLISTOR_PROVEEDORES_CUENTA` siguen siendo un override. Si el plan no tiene la cuenta, el asiento avisa y no inventa el código de Tambo.

`HOLISTOR_PLAN_CUENTAS` sigue apuntando a un solo CSV (compat). `HOLISTOR_PLAN_SKIP_DRIVE=1` (o `HOLISTOR_PLAN_SKIP_SHEETS=1`) omite MySQL/Sheets/Drive y usa los CSV locales.

Las integraciones y planes materializados se cachean en memoria (`HOLISTOR_PLAN_CACHE_TTL`, default `300` segundos) para que las búsquedas de cuentas sean instantáneas sin re-leer MySQL ni Google Sheets; `select_holistor_plan` invalida el cache del plan elegido y devuelve `cuentas_sistema_detalle`, `cuentas_frecuentes` y `capitulos` en la misma respuesta. `search_holistor_cuenta` acepta `queries=[...]` para resolver varios términos en una sola llamada (insensible a mayúsculas y tildes).

## Plan de cuentas piloto (Tambo)

Empresa: **TAMBO PANIFICADOS Y FIAMBRES SAS**, ejercicio 6 (`01/02/25`–`31/01/26`).

- PDF origen: `Plan_de_Cuentas_EmpELTPF_Ej6_010225_310126.pdf`
- CSV parseado: [`fixtures/holistor/plan_cuentas_tambo.csv`](fixtures/holistor/plan_cuentas_tambo.csv)

## Plan de cuentas testing (GRUCA)

Empresa: **GRUPO CITMAT S.A.S. (GRUCA)**, ejercicio 2 (`01/01/26`–`31/12/26`).

- PDF: `Plan_de_Cuentas_EmpGRUCA_Ej2_010126_311226.pdf`
- CSV: [`fixtures/holistor/plan_cuentas_gruca.csv`](fixtures/holistor/plan_cuentas_gruca.csv)
- Demo import: [`demo_asiento_gruca_enero_2026.xlsx`](fixtures/holistor/demo_asiento_gruca_enero_2026.xlsx) / [`.ods`](fixtures/holistor/demo_asiento_gruca_enero_2026.ods)

Las cuentas clave del asiento de compras (IVA `1.1.4.02.001`, Mercaderías `1.1.5.01.000`, Proveedor 1 `2.1.1.01.001`, Embalaje `4.2.2.03.000`, Gastos admin `4.2.3.05.000`) **coinciden** con Tambo y figuran Imputable en el PDF GRUCA. El diálogo «Agregar archivo» de Importar asientos acepta **xls/xlsx**, no `.ods` (el ODS es solo la plantilla de referencia). Si Holistor igual dice «la cuenta no existe» con esos códigos, verificar ejercicio 2 activo y que el explorador de cuentas del ejercicio liste esos códigos.

Cuentas clave del asiento de compras:

| Rol | Código | Descripción |
|-----|--------|-------------|
| IVA crédito | `1.1.4.02.001` | IVA Crédito Fiscal |
| Mercadería (activo) | `1.1.5.01.000` | Mercaderías (`MERC`) |
| Proveedores (imputable) | `2.1.1.01.001` | Proveedor 1 (padre `2.1.1.01.000` no imputable) |
| Embalaje / fletes | `4.2.2.03.000` | Gastos de Embalaje y Fletes |
| Gastos varios comercialización | `4.2.2.10.000` | |
| Gastos varios administración | `4.2.3.05.000` | |
| Luz / agua / servicios | `4.2.2.13.000` | |

Defaults de env: `HOLISTOR_IVA_CUENTA`, `HOLISTOR_MERCADERIA_CUENTA`, `HOLISTOR_PROVEEDORES_CUENTA`.

## Asiento resumen mensual (regla de negocio)

No es un asiento por factura. Se **agrega por mes**:

1. **Haber** Proveedores = total de facturas del mes (deuda).
2. **Debe** IVA Crédito Fiscal = suma de IVA de compras (NCs restan).
3. **Debe** cuentas de gasto / mercadería = neto por cuenta (según padrón proveedor→cuenta o concepto).
4. **Notas de crédito**: invierten signos (bajan proveedores / IVA / cuentas).
   Detección: `tipo_comprobante` (`NC`, `NC A`, `NC B`, `nota de crédito`) / `credit_note` / `es_nc` / códigos AFIP (3, 8, 13…)
   **o** importes ya negativos. Los montos se normalizan a absoluto y se aplica
   el signo **una sola vez** (evitar doble negativo si Claude manda NC tipada + montos &lt; 0).

Si el preview cubre varios meses, `build_asiento_resumen_compras` (sin `year_month`) arma **un asiento por mes** (fecha = fin de mes, `Número Asiento` / `Orden` 1..N) y los concatena en **un solo XLSX** (un `download_url`; el `decir` dice “un solo Excel con los N asientos; Holistor los separa”). Holistor Importar → Asiento los separa. Con `year_month=YYYY-MM` se filtra a un mes — el MCP no debe llamar el tool una vez por mes.

Cuentas de sistema: las del plan de la empresa elegida (en Tambo y GRUCA hoy coinciden: IVA `1.1.4.02.001`, Proveedores `2.1.1.01.001`). Override por request o env.

Costo de ventas (margen 25–30%) queda **fuera** (siempre manual).

## Padrón proveedor → cuenta (por estudio)

**No es una plantilla FacturIA.** Es el mapeo del estudio (cualquier cliente Holistor):

`cuit | razon_social | cuenta_cod | cuenta_nombre | concepto_default`

Prioridad de carga:

1. **`padron_rows`** inline en API/MCP (recomendado; portable en Cloud Run).
2. `padron_path` / env `HOLISTOR_PADRON_CUENTAS`.
3. Package data / fixture demo (solo ejemplos).

Matching: cuenta explícita en la fila → CUIT exacto (`cuit` o `cuit_proveedor`) → nombre (substring). Si no hay match y hay `default_cuenta` / `HOLISTOR_MERCADERIA_CUENTA`, se imputa ahí y la fila va a `unclassified`. El preview MCP de Holistor no frena por esa cuenta: muestra Mercaderías y sigue al asiento. No le pide al contador un código por proveedor.

Montos que manda ARCA: `total`, `iva`, `subtotal` (neto). En factura **B** ARCA suele traer `subtotal` e `iva` en 0 y solo `total`: ese total va entero a la cuenta de gasto y no hay línea de IVA crédito. En factura **A**, Debe gasto = `subtotal`, Debe IVA = `iva`, Haber proveedores = `total`.

Fixture ejemplo: [`fixtures/holistor/padron_proveedores_cuentas.csv`](fixtures/holistor/padron_proveedores_cuentas.csv) (también en `src/facturia_matching/padron/holistor/data/`).

## API / código

| Pieza | Ruta |
|-------|------|
| Schema + agregación + XLSX | `padron/holistor/holistor_asientos.py` |
| Planes: qué hay / cuál aplica | `padron/holistor/plan_integrations.py`, `plan_selection.py` |
| Plan: descarga y cache / filas / búsqueda / resumen | `padron/holistor/plan_source.py`, `plan_rows.py`, `plan_search.py`, `plan_summary.py` |
| XLSX / CSV del asiento | `padron/holistor/asientos_export.py` |
| Catálogo Drive | `padron/holistor/data/integrations.json` |
| Paths (package/env/docs) | `padron/holistor/paths.py` |
| Export HTTP | `POST /api/padron-excel/holistor/asientos` (`padron_rows`, `include_xlsx_base64`) |
| Preview FacturIA | `GET /api/padron-excel/entrega` si la hoja tiene Cuenta Cod + Debe + Haber: mismas líneas del resumen mensual, una por mes. Debe/Haber salen con el **formato de números de la empresa** (Ajustes → Formato de números: tabla `settings`, claves `number_decimal_sep` / `number_thousands_sep`). Si la empresa no guardó el ajuste, punto decimal y sin miles. El usuario cambia cómo ve esos montos en FacturIA; la próxima preview lee el valor nuevo. El XLSX de importar sigue llevando números |
| MCP | `preview_invoice_match` muestra `tabla_markdown` de comprobantes (`vista=mes` default o `vista=plano`) con los montos en el formato de números de la empresa de la sesión. Con `destination=holistor`: tabla → reclasificación opcional (`assign_comprobante_cuenta` pisa `cuenta_cod` / `invoice_line_ids/account_id`) → **una sola** `armar_asiento_holistor(preview_id=…)` sin `year_month` (todos los meses en un XLSX; Holistor separa por fecha/número). Las líneas y totales del chat usan el mismo formato. `year_month=YYYY-MM` solo si el contador pide un mes. Único nombre del tool; un solo link. "download"/"descargar" solo al dar ese link. Atajo `export_holistor_asientos`. Pendiente: asiento aparte por categoría (hoy van como cuentas distintas en el mismo asiento mensual) |
| Link descarga | `publish_xlsx` devuelve URL **corta** `GET /api/holistor/asientos/d/{short_id}` (mapa en memoria short_id→token, TTL ~7 días). Compat: `GET /api/holistor/asientos/{token}` con el JWT largo sigue armando el mismo XLSX. Claude debe mostrar solo markdown `[Descargar Excel](url_corta)`, nunca la URL cruda. Reconstruye con `lines_to_xlsx_bytes` (fecha Excel, cuenta sin puntos, montos ≥ 0). No volcar `as_dict()` crudo: Holistor Validar lo rechaza |

Cuentas de sistema (proveedores / IVA / default) y plan: env `HOLISTOR_*` o parámetros por request. El plan demo en package no es obligatorio si el estudio manda códigos válidos; sin plan cargado no se emiten warnings falsos de “no imputable”.

## Demo piloto (fixture)

`docs/fixtures/holistor/demo_asiento_enero_2026.xlsx` — enero 2026, empresa Tambo, 4 comprobantes de ejemplo (Aguiar/Hardcore→Mercaderías, Bols→Embalaje, NC Posner→Gastos admin).

| Debe | Haber | Diferencia |
|------|-------|------------|
| 192.550,00 | 192.550,00 | 0,00 |

Validar en Holistor: Contabilidad → Útiles → Importar → Asiento → Validar → Importar (**empresa Tambo**, ejercicio 6). Las cuentas del demo son del plan Tambo: en otra empresa (p. ej. GRUCA) Holistor marca «la cuenta no existe». Para un diario ficticio distinto hay que remapear `Cuenta Cód.` al plan de esa empresa.

## Gaps conocidos (demo)

- Proveedores multi-concepto (Freomec): corrección manual o PDF de línea.
- Servicios sin ARCA (Samep/Sechep): agregar a mano a la hoja de trabajo.
- Holistor sin API: el último click (Importar) sigue siendo manual salvo automatización de browser.
- Plan de cuentas: solo se importan códigos **Imputable**.
- Padrón `proveedor→cuenta` del fixture es de ejemplo; hay que completar con el Excel real de Seba.
- Acceso SaaS verificado (`GermanBrocaz` / Contabilidad en tablero); falta mes real de Portal IVA del cliente.
