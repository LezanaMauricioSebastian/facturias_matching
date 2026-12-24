# MCP FacturIA Matching (contadores)

Servidor MCP que orquesta el matching UI desde ChatGPT / Claude / Cursor: **foto → OCR FacturIA → preview → confirmación → cierre** (mismos destinos que la página original).

No reemplaza OCR de FacturIA ni el pipeline de impuestos. Llama la API REST de este proyecto y `POST /api/process` de FacturIA.

## Destinos (paridad con la UI)

| `destination` | Cierre tras confirm | API |
|---------------|---------------------|-----|
| `odoo` | `import_odoo_draft` | `POST /api/odoo/import` draft |
| `csv`, `excel`, `pepe` | `export_csv` | CSV Pepe. Mismo id interno `excel` |
| `planilla`, `sheet`, `sheets` | `append_gastos_sheet` | `POST /api/padron-excel/gastos/append`. Mismo id interno `excel` |
| `holistor` | `armar_asiento_holistor` | `POST /api/padron-excel/holistor/asientos` (arma el Excel y deja el link) |
| `miguitas` | `import_miguitas` | `POST /api/miguitas/import` (alta por API en Miguitas Gastos). Flujo propio, ver abajo |

Si `destination` viene vacío, `preview_invoice_match` no crea `preview_id` de cierre: trae una **tabla de datos reales** (`summary.tabla_markdown`: fecha, proveedor, tipo, neto, IVA, total, cuenta) más las cuatro opciones (Odoo, CSV, planilla, Holistor). Los montos de esa tabla, y las líneas Debe/Haber del asiento Holistor, usan el formato de números de la empresa (Ajustes de FacturIA; tabla `settings`). Default `vista=mes` (secciones Enero/Febrero… con filas dentro de cada mes). `vista=plano` = tabla estilo CSV de todos juntos. PROHIBIDO reemplazar por un conteo por mes. Mostrá la tabla y preguntá destino. No asumas Odoo ni Holistor, tampoco en ARCA. Si el contador ya dijo el destino en el pedido, pasalo directo (igual mostrá la tabla antes de cerrar). Miguitas no pasa por `preview_invoice_match`: se usa solo cuando el contador lo pide.

### Miguitas Gastos

Flujo propio, sin `confirm_invoice_preview`: `preview_miguitas(process_number)` → mostrar el resumen y pedir OK → `import_miguitas(process_number, confirm=true, overrides=[…])`. El preview no escribe y trae por comprobante `importable`, `issues`, `warnings`, `duplicate` y las listas de categorías / centros de costo para elegir. El gate es `confirm=true` más la revalidación y el dedupe del lado del servidor; no usa token firmado. Detalle y mapeos: [miguitas.md](miguitas.md).

## Flujo

```mermaid
sequenceDiagram
  participant User as Contador
  participant Chat as ChatGPT_o_Claude
  participant MCP as facturia_mcp
  participant Fact as FacturIA
  participant API as Matching_UI

  User->>Chat: foto, ARCA o process_number
  opt Factura en foto o PDF
    Chat->>MCP: prepare_invoice_upload
    MCP-->>Chat: link FacturIA /client/facturias
    Chat->>User: Abrí FacturIA, subí y pegame el process_number
    User->>Fact: sube factura en UI
    User->>Chat: process_number
    Chat->>MCP: wait_process_ready
    MCP->>Fact: GET /api/process
  end
  opt Comprobantes ARCA
    Chat->>MCP: start_arca_process fechas
    MCP->>Fact: GET /api/arca
    Note over MCP: Si hay una conexión validada, completa cuit_delegado
    MCP->>Fact: POST /api/process/arca
    Fact-->>MCP: process_number
    Note over Chat,MCP: No espera el OCR. No pregunta destino todavía.
    opt Todavía no listo
      Chat->>MCP: wait_process_ready
    end
  end
  alt Destino aún no dicho
    Chat->>MCP: preview_invoice_match sin destination
    MCP-->>Chat: tabla por mes (o plano) + menú
    Chat->>User: Tabla de comprobantes; Odoo CSV planilla u Holistor?
    User->>Chat: elige destino
  end
  Chat->>MCP: preview_invoice_match destination
  MCP->>Fact: GET /api/process
  alt El listado no trae el proceso
    MCP->>API: GET /api/proceso/N
  end
  alt destination holistor
    Note over Chat,MCP: Mostrar tabla; clasificar opcional; sin confirm. Un solo Excel.
    opt Reclasificar
      Chat->>MCP: assign_comprobante_cuenta
    end
    Chat->>MCP: armar_asiento_holistor preview_id
  else odoo / csv / planilla
    Chat->>User: Datos correctos?
    User->>Chat: Si
    Chat->>MCP: confirm_invoice_preview
    alt odoo
      Chat->>MCP: import_odoo_draft
      MCP->>API: POST /api/odoo/import draft
    else csv
      Chat->>MCP: export_csv
    else planilla
      Chat->>MCP: append_gastos_sheet
    end
  end
```

## Cuándo está listo

Lo decide FacturIA (`GET /api/process`), no el matching en `127.0.0.1:8080`.

| Estado en FacturIA | Qué hace el MCP |
|--------------------|-----------------|
| `success` o `completed` | `ready: true`. Llamá `preview_invoice_match` **sin** `destination` (resumen + menú) y recién después preguntá el destino. Si el contador ya lo dijo, pasalo. No vuelvas a llamar `wait_process_ready`. |
| `partial`, `pending` o `processing` con facturas en el json | También listo: mismo paso. |
| Esos estados sin facturas en el listado | Se leen las filas del matching una vez. Si ahí están, el proceso está listo. Si no, FacturIA ya respondió: no se vuelve a llamar `wait_process_ready` en el mismo turno. No es un timeout del matching. |
| El listado no trae ese `process_number` | Se vuelve a pedir `GET /api/process?process_number=`. Si tampoco está, se leen las filas del matching. `found: false` es “no está en la empresa de la sesión”, no un OCR pendiente. Si `FACTURIA_MATCHING_URL` es `127.0.0.1` / `localhost`, esa lectura va en el mismo proceso. Un fallo de esa lectura no es FacturIA. |

`preview_invoice_match` lee el mismo listado. Si el estado es `success` (aunque el json no haya venido en la fila), no responde “período vacío” ni pide volver a `wait_process_ready`.

Sin `confirmation_token` válido, los tools de cierre de Odoo/CSV/planilla **no escriben** (gate server-side). La firma del token se verifica antes de leer el destino. Si el cierre cae en otra instancia, recarga las filas y las compara con la firma del preview: si no coinciden, no escribe.

Holistor: el pedido ya es el OK — **no** usa `confirm_invoice_preview`. Tras `preview_invoice_match(destination=holistor)` el cierre es **una sola** `armar_asiento_holistor(preview_id=…)` **sin** `year_month`: todos los meses del preview van en un único XLSX (varios asientos / fechas / números; Holistor los separa al importar) y un solo `download_url` **corto** (`/api/holistor/asientos/d/{short_id}`). `year_month=YYYY-MM` solo si el contador pide un mes explícito. El tool acepta `preview_id` (recomendado) o `confirmation_token` legado. Devuelve las líneas, `decir` y `download_url`. El chat dice que el asiento está armado y muestra **solo** el markdown `[Descargar Excel](url_corta)` — nunca la URL cruda. Regla de lenguaje: la palabra "download" / "descargar" solo aparece al dar ese link; en cualquier otro momento se habla de "armar el asiento". Hay un solo nombre de tool, `armar_asiento_holistor`, sin alias. El click **Importar** en Holistor SaaS sigue siendo manual. Al contador no se le nombran tools ni `needs_empresa` / `needs_plan`: si falta el plan, se le pregunta cuál de la lista (`decir`).

ARCA no manda al link de subida: `start_arca_process` devuelve el `process_number` enseguida (`wait_seconds=0`) y **no** pide el destino todavía. En ese momento el proceso **no** está listo: el OCR puede seguir. Orden: listo/reused → `preview_invoice_match` **sin** `destination` (resumen + menú) → el contador elige → preview con destino → cierre. Si FacturIA ya lo marcó `success`, no hay que esperar: preview sin destino (salvo que el destino ya venga en el pedido). Holistor solo si el contador lo elige; ahí sí, en el mismo turno, preview → **una** `armar_asiento_holistor(preview_id=…)` sin `year_month` (sin confirm). Si ya hay un proceso `success` con facturas para el mismo CUIT y fechas, el tool lo reutiliza y no vuelve a abrir AFIP. Un fallo reciente (login de AFIP por timeout) vuelve `ok: false` con el error: no es un período vacío y no se crea otro proceso. El preview de un proceso fallido devuelve `use_process_number` cuando existe ese success. Con destino Odoo el preview usa las filas del matching (las de la pantalla: proveedor y diario ya resueltos). Si el matching no tiene el proceso, usa el listado de FacturIA. Excel y Holistor siguen con el listado y solo caen al matching si ahí no hay facturas. En Cloud Run `FACTURIA_MATCHING_URL` es `http://127.0.0.1:8080` (el mismo proceso): lectura, conversión, import, CSV, planilla, Holistor y búsquedas van en proceso, no por HTTP, porque un request al propio worker se queda en read timeout y no es FacturIA. Con destino Holistor, el pedido ya es el OK: no se le pregunta por cuentas, CUIT ni tipo. Sin padrón el neto va a Mercaderías. Factura B con subtotal e IVA en 0 no es un error. El listado FacturIA (`rows_from_facturia_record`) sigue armando una fila por factura ARCA con precio = total para la tabla de preview. El preview Odoo usa las filas del matching: si `items` viene vacío, esas filas traen cantidad 1 y precio = subtotal en A (IVA aparte) o precio = total en B, igual que la pantalla.

`csv` y `planilla` son el mismo id interno `excel`, con distinto cierre: `csv` (y `excel` / `pepe`) → `export_csv`; `planilla` (y `sheet` / `sheets`) → `append_gastos_sheet`. El menú muestra las cuatro opciones. `normalize_destination` solo acepta `odoo`, `excel` y `holistor`; `csv` y `planilla` los resuelve `parse_destination_choice`.

La empresa sale de la sesión (`GET /api/users/getuserdata`), la de ese usuario. El modelo no elige `empresa` ni `odoo_profile` y no se reemplaza por la de otro usuario. El Odoo es el del mapa `companies.id` → perfil ([`empresa_profile.py`](../src/facturia_matching/odoo/empresa_profile.py) o `EMPRESA_ODOO_PROFILE_MAP`). Si ese id no está en el mapa, no se importa a Dinner. Al contador no se le nombran variables ni archivos: se le ofrecen CSV, planilla u Holistor. `import_odoo_draft` es `ok: true` solo si Odoo devolvió al menos un id en `created`.

## Tools

| Tool | Efecto |
|------|--------|
| `odoo_health` | `GET /api/odoo/health` |
| `search_proveedor` | `GET /api/partners/search` |
| `search_producto` | `GET /api/products/search` (nombre / código) |
| `search_cuenta` | `GET /api/accounts/search` (nombre / código / id). Si no hay cuentas, la misma respuesta trae `otros_impuestos` (el desplegable) |
| `search_diario` | Diarios de `GET /api/options` filtrados por nombre o id |
| `search_otros_impuestos` | Desplegable Otros impuestos (`otros_impuestos_options`). IIBB, percepción e interno no salen de `search_cuenta`. `query` filtra; vacío devuelve el principio del catálogo. Si ninguna opción contiene esas palabras, `nombres` es el catálogo completo |
| `search_holistor_cuenta` | `GET /api/padron-excel/holistor/plan-cuentas?empresa=&plan=&queries=`. Acepta `queries=[...]` para buscar varios términos en una sola llamada (además de `query` string) y usa el plan activo en sesión si no se pasa `empresa`. Sin empresa/plan: `needs_empresa` / `needs_plan` |
| `list_holistor_planes` | `GET /api/padron-excel/holistor/planes`: lista planes de cuentas descubiertos dinámicamente desde las integraciones Google Sheets de FacturIA que siguen `plan_cuentas_{empresa}[_{sufijo}]` (descarta genéricos como `demo`/`imputables` y excluidos vía `HOLISTOR_PLAN_EXCLUDE`), con cantidad de cuentas, ejemplos, cuentas de sistema y cuál está activo. Si la empresa no tiene plan o la lista está vacía, devuelve `configure_url` (`{FACTURIA_BASE_URL}/client/facturias/integrations`) y el nombre obligatorio `plan_cuentas_{slug}` |
| `select_holistor_plan` | Fija el plan activo por empresa en la sesión MCP (`empresa`, `plan`), invalida su cache y devuelve `cuentas_sistema_detalle` (IVA, Mercaderías, Proveedores), `cuentas_frecuentes` (Caja, Banco, Tarjeta, Acreedores, Gastos) y `capitulos` para evitar búsquedas repetidas |
| `prepare_invoice_upload` | Link estable a FacturIA `/client/facturias` (solo foto/PDF; no ARCA) |
| `upload_invoice_process` | FacturIA `POST /api/process` vía `file_url` / base64 chico (evitar; preferir UI FacturIA) |
| `start_arca_process` | FacturIA `GET /api/arca` (si falta CUIT) + `POST /api/process/arca`. Una conexión validada se completa sola; varias → `candidates`. Devuelve el número enseguida. No pregunta destino todavía: el siguiente paso es preview sin destination cuando esté listo. No dice que el proceso está listo. `success` previo del mismo período se reutiliza |
| `wait_process_ready` | Una sola lectura. `success` / `completed`: `ready: true`, llamá `preview_invoice_match` sin destination; no lo vuelvas a llamar. `partial` / `pending` / `processing` con facturas en el listado o en el matching: listo. Sin facturas en los dos: FacturIA ya respondió; no espera los 120s adentro y no se vuelve a llamar en el mismo turno. Si el matching dice que el proceso no está en la empresa de la sesión, no es un OCR pendiente |
| `init_erp_import` | FacturIA `GET /api/process/{id}/erp-import/init` → `import_id` + `token` |
| `preview_invoice_match` | Sin `destination`: tabla de datos (`tabla_markdown`) + menú (sin `preview_id`). `vista=mes` (default) o `vista=plano`. Con destino: misma tabla + gaps, `preview_id`. En Odoo usa las filas del matching (pantalla) si existen; si no, el listado. `ready_for_draft_import` solo si pasa `validate_rows_for_import` |
| `assign_line_fields` | Setea `product_id`, `account_id` y/o `otros_impuestos` (nombre de `search_otros_impuestos`, en el slot del monto FacturIA) en una línea (1-based) del preview + guarda conversión. Si el nombre no está, devuelve `candidatos`; si no hay coincidencias, el catálogo completo |
| `assign_comprobante_cuenta` | Clasificación opcional Holistor/Excel: `cuenta_cod` (+ `cuenta_nombre`) en un comprobante o varios (`comprobante_idx` / `comprobante_idxs`). Pisa `invoice_line_ids/account_id` y `cuenta_cod` para el asiento. Si no clasifica, no hace falta |
| `assign_comprobante_header` | Setea `partner_id` y/o `journal_id` (id o nombre del catálogo) en todas las líneas del comprobante, y/o `document_number` (AFIP `00001-00000001`) en la cabecera + guarda conversión. Hay que volver a confirmar |
| `fill_missing_accounts` | Aplica una cuenta a líneas sin cuenta (o a todas) |
| `confirm_invoice_preview` | Contador OK (Odoo/CSV/planilla) → `confirmation_token` + `next_step`. Holistor no lo usa |
| `import_odoo_draft` | Solo `destination=odoo`; normaliza fecha y número como la UI; `target_state=draft` + webhook FacturIA. Si Odoo responde `ok: false` o `errors`, el tool también vuelve `ok: false` |
| `export_csv` | Tras confirm: CSV Odoo (`/api/csv`) o layout Pepe |
| `append_gastos_sheet` | Tras confirm excel: write-back al Sheet o al mismo `.xlsx` de Drive (Enviar al Sheet) |
| `preview_miguitas` | Miguitas: matchea proveedor, tipo, alícuotas, categoría y centro de costo contra los maestros de Miguitas. No escribe |
| `import_miguitas` | Miguitas: `POST /api/facturas` por comprobante importable. Exige `confirm=true`; omite duplicados; `ok: true` solo si creó al menos una y no hubo errores |
| `armar_asiento_holistor` | Holistor: `preview_id` + `empresa` y/o `plan` (precedencia: `plan` > selección activa de sesión > `empresa`) → líneas, `xlsx_base64`, `decir` y un solo `download_url`. Sin `year_month`: todos los meses del preview en un XLSX. Con `year_month=YYYY-MM`: un mes. Sin empresa o ambiguo: `needs_empresa` / `needs_plan` y no arma el XLSX; el chat usa `decir`. El chat muestra `código (cuenta_nombre)`; el XLSX no lleva los paréntesis. Es el único nombre registrado del tool de asiento: no hay alias (`tool_download_holistor_asientos` es solo el nombre interno de la función Python) |
| `export_holistor_asientos` | Asiento Holistor: `rows` + `padron_rows` + `empresa`/`plan` → lines, `xlsx_base64` y un solo `download_url` (mismo criterio multi-mes) |

## Endpoints FacturIA (ya documentados / integrados)

Mismo contrato que [api.md § Callback FacturIA](api.md#callback-facturia-erp-imports) y el chat de integración webhook:

| Ambiente | Base | Init | Webhook |
|----------|------|------|---------|
| Staging | `https://facturia-staging.sudata.co` | `GET /api/process/{id}/erp-import/init` | `POST /api/erp-imports/webhook` |
| Prod | `https://facturia.sudata.co` | igual | igual |

Webhook body (matching UI → FacturIA, tras import):

```json
{ "import_id": 12, "token": "…", "status": "completed", "comprobantes_importados": 1 }
```

El MCP **no** pega al webhook directo: pasa `import_id`/`token` a `POST /api/odoo/import` del matching UI, que ya llama `notify_erp_import_webhook` ([`erp_import_webhook.py`](../src/facturia_matching/facturia/erp_import_webhook.py)).

Auth FacturIA (`upload_invoice_process` / `start_arca_process` / `init_erp_import`):

| Fuente | Uso |
|--------|-----|
| OAuth MCP | Cookie `ci_session` del login FacturIA (va en el access token como `sid`) |
| `FACTURIA_API_TOKEN` | `Authorization: Bearer …` (service account / labs) |
| `FACTURIA_API_COOKIE` | Cookie fija (alternativa) |
| `FACTURIA_BASE_URL` | Override base (default según `PROCESS_SCHEMA`) |

Alta por archivo (Ga): `POST /api/process` multipart — `description` + `files[]` (jpg/jpeg/png/pdf ≤ 5 MB). Respuesta: `data.process_number` + `status: pending`.

Alta ARCA: `POST /api/process/arca` JSON — `fecha_desde` y `fecha_hasta` en `YYYY-MM-DD` (el `input type=date` de FacturIA) y `cuit_delegado` (11 dígitos). FacturIA exige el CUIT en el body («Faltan parámetros requeridos» si falta); no completa solo la conexión guardada. El MCP, si el tool no recibió CUIT, consulta `GET /api/arca` y: **1 conexión validada** → la manda; **varias** → `ok: false` + `candidates`; **ninguna** → pide el CUIT una vez. `DD/MM/YYYY` lo rechaza con «Formato de fecha inválido»; el MCP lo convierte a `YYYY-MM-DD` antes de postear. El tool devuelve el `process_number` enseguida y no espera adentro: Claude corta la llamada si el tool se queda polleando. Si el matching local (otra base) no tiene filas, el preview y el asiento salen de `GET /api/process` de FacturIA. Si la respuesta no trae `process_number` de empresa, el tool no inventa el alta.

**Ojo números FacturIA:** en MySQL `process_number` es el correlativo **por empresa** (el de la UI / del usuario); `id` es la PK **global** del ambiente. El MCP usa siempre `process_number` (+ `empresa`/`company_id` cuando viene) y expone el global solo como `process_id_global` informativo.

Sin `empresa`, si ese número existe en más de una compañía, `GET /api/proceso/{n}` responde **409**. El MCP no le pide el id al contador: lo saca de `GET /api/users/getuserdata` (`company_id` de la sesión) y reintenta con esa empresa.

## Requisitos

1. Matching UI corriendo (`uvicorn` / deploy), p.ej. `http://127.0.0.1:8080`.
2. Proceso FacturIA ya existente (`process_number`) con `json_data` (OCR hecho).
3. Dependencia MCP: `pip install 'mcp>=1.2.0'` (o `pip install -e '.[mcp]'`).

Env:

| Variable | Default | Uso |
|----------|---------|-----|
| `FACTURIA_MATCHING_URL` | `http://127.0.0.1:8080` | Base del matching UI (en Cloud Run: URL interna/`http://127.0.0.1:8080` si el MCP va montado en el mismo proceso) |
| `FACTURIA_MCP_SECRET` | el que ya tiene el servicio | Firma HMAC de tokens y del `client_id`. `deploy.sh` lo reutiliza. Uno nuevo invalida la sesión y hay que loguearse otra vez |
| `FACTURIA_MCP_TRANSPORT` | `stdio` | `stdio` \| `streamable-http` |
| `FACTURIA_MCP_HTTP` | off | `1` → monta MCP en el FastAPI en `/mcp` (Claude web / ChatGPT) |
| `FACTURIA_MCP_OAUTH` | off | `1` → OAuth 2.1 + login FacturIA (recomendado para Claude web) |
| `PUBLIC_BASE_URL` | — | Issuer OAuth / CIMD y `WWW-Authenticate` cuando el MCP se ve detrás de un proxy (p. ej. `https://facturia.sudata.co`). Sin barra final. Si falta, se usa `FACTURIA_MCP_PUBLIC_URL` y si no el host del request |
| `FACTURIA_MCP_PUBLIC_URL` | request host | Alias legado del issuer y base de `download_url` (Cloud Run: URL del servicio). Si falta, el link usa `FACTURIA_MATCHING_URL` |
| `FACTURIA_MCP_BEARER` | — | Bearer estático opcional; con OAuth también se acepta como escape |
| `FACTURIA_FIREBASE_API_KEY` | cliente web de FacturIA | Botón Google en `/oauth/authorize`. `off` lo oculta. El resto (`AUTH_DOMAIN`, `PROJECT_ID`, `APP_ID`) usa el mismo proyecto `facturias` si no se setea |
| `FACTURIA_MCP_HOST` / `PORT` / `PATH` | `0.0.0.0` / `8081` / `/mcp` | Solo transporte standalone `streamable-http` |

## Cómo correr

```bash
pip install -e '.[mcp]'   # o pip install -r requirements.txt (mcp + dev)
export FACTURIA_MATCHING_URL=http://127.0.0.1:8080
python -m facturia_matching.mcp
# o: facturia-mcp
```

### Claude Desktop / Cursor (stdio)

```json
{
  "mcpServers": {
    "facturia-matching": {
      "command": "python",
      "args": ["-m", "facturia_matching.mcp"],
      "env": {
        "FACTURIA_MATCHING_URL": "http://127.0.0.1:8080",
        "FACTURIA_MCP_SECRET": "cambiar-en-prod"
      }
    }
  }
}
```

Usá el mismo Python/venv donde está instalado el paquete.

### Claude web / ChatGPT (remoto) — OAuth + login FacturIA

FacturIA (staging/prod) no expone OAuth/OIDC para el conector. El matching-ui actúa como **Authorization Server** propio y cierra con la cookie de sesión de FacturIA:

1. Claude pega a `/mcp` → `401` + `WWW-Authenticate: resource_metadata=…`
2. Descubre `/.well-known/oauth-protected-resource` → AS = este mismo host
3. DCR o CIMD → `/oauth/authorize` pide usuario/clave FacturIA, o Google
4. La contraseña se valida contra `FACTURIA_BASE_URL/login`. Google manda el `idToken` de Firebase a `POST /api/auth/googlePostLogin`: FacturIA verifica el token, hace login y devuelve `ci_session`
5. Emitimos `code` + tokens (PKCE S256)
6. Claude llama `/mcp` con `Authorization: Bearer <access_token>`

El access token dura 12 horas. El refresh dura 30 días y, si el cliente lo manda, renueva la sesión sin volver a pedir usuario y clave. El secreto de firma sale del servicio que ya está desplegado: un deploy no lo rota y no corta el login.

Deploy:

```bash
FACTURIA_MCP_HTTP=1 FACTURIA_MCP_OAUTH=1 \
FACTURIA_MATCHING_URL=http://127.0.0.1:8080 \
FACTURIA_MCP_SECRET=<secreto> \
PUBLIC_BASE_URL=https://facturia.sudata.co \
FACTURIA_MCP_PUBLIC_URL=https://<tu-cloud-run>
```

1. Endpoint del connector: `https://facturia.sudata.co/mcp/` (Streamable HTTP; barra final). Ese host es la app PHP de FacturIA: hay que proxear al Cloud Run del matching-ui estas rutas, sin quitar el resto del sitio:
   - `/mcp`
   - `/.well-known/oauth-protected-resource`
   - `/.well-known/oauth-authorization-server`
   - `/oauth/`
   Hasta que ese proxy exista, Claude sigue usando la URL de Cloud Run. Con `PUBLIC_BASE_URL=https://facturia.sudata.co`, `/.well-known/*`, el metadata de autorización y `WWW-Authenticate` publican ese host **sin** reescritura regex en Cloudflare. `POST /mcp` acepta el `aud` de `PUBLIC_BASE_URL/mcp` y también el de la URL directa `*.run.app/mcp`, para que ambos conectores sigan operativos. Un 401 en `/mcp` deja en el log `mcp oauth 401 reason=…` (`missing_token`, `expired`, `invalid_signature`, `audience_mismatch`, …) sin el token. `deploy.sh` no pisa `FACTURIA_MCP_PUBLIC_URL` si ya viene seteada; `PUBLIC_BASE_URL` hay que pasarla en el deploy (`--set-env-vars` reemplaza el bloque).
2. **Claude.ai** → Customize → Connectors → Add custom connector → URL `https://facturia.sudata.co/mcp/` → **OAuth** (no “sin inicio de sesión”). El nombre publicado del conector es **FacturIA MCP** (`resource_name` en el metadata RFC 9728). Claude a veces autocompleta el campo Name a partir del host (`facturia.sudata.co` → “Sudata MCP”); si pasa, se puede renombrar al agregar o después.
3. Al conectar, Claude abre `/oauth/authorize`. Esa pantalla copia el login de FacturIA (Google, usuario, contraseña, Mostrar, Recordarme). La contraseña se valida contra `POST /login`. Google usa el mismo cliente Firebase que el login de FacturIA y `POST /api/auth/googlePostLogin`. Recordarme manda `remember=1`. El host que abre Claude tiene que estar en los dominios autorizados de Firebase Auth: `facturia.sudata.co` ya lo está. Si el conector entra por la URL de Cloud Run (`*.run.app`), hay que agregar ese dominio en la consola de Firebase; si no, el botón de Google avisa y la contraseña sigue funcionando. Una cuenta de Google sin usuario en FacturIA no abre sesión (`REGISTER_REQUIRED`).

**odoo-dev:** `./deploy.sh --dev` setea `FACTURIA_MCP_OAUTH=1` por defecto.

```
https://odoo-dev-5weh2lz2hq-rj.a.run.app/mcp/
```

Metadata útiles:

- `/.well-known/oauth-protected-resource` (`resource_name`: **FacturIA MCP**)
- `/.well-known/oauth-authorization-server` (`logo_uri` → `/favicon.png`, el ícono del login de FacturIA)
- `/oauth/authorize` · `/oauth/token` · `/oauth/register`

`FACTURIA_MCP_OAUTH=off` + `FACTURIA_MCP_BEARER=off` vuelve al modo authless (solo labs).

Standalone (otro Cloud Run solo MCP, bearer estático):

```bash
FACTURIA_MCP_TRANSPORT=streamable-http \
FACTURIA_MATCHING_URL=https://matching-ui.example \
FACTURIA_MCP_BEARER=secreto \
facturia-mcp
```

## Qué no hace (aún)

- Publicar comprobantes Odoo (`posted`).
- Click final **Importar** en Holistor SaaS (sí entrega el XLSX).
- Paridad visual del pie de la UI. El resumen Odoo sí trae vencimiento, OC, otros impuestos y la misma validación que el import.

## Código

| Módulo | Rol |
|--------|-----|
| `mcp/server.py` | Tools FastMCP + instrucciones del modelo + gate Bearer/OAuth |
| `mcp/tools_upload.py` | Alta ARCA/foto, `wait_process_ready` y el criterio de listo (un `GET /api/process` por poll) |
| `mcp/tools_preview.py`, `tools_assign.py`, `tools_confirm.py` | Preview; assign / fill; confirm e import borrador |
| `mcp/tools_export.py` | CSV, planilla y descarga Holistor tras confirm |
| `mcp/tools_miguitas.py` | `preview_miguitas` / `import_miguitas` (llaman `/api/miguitas/*` en proceso) |
| `mcp/tools_holistor.py` | `export_holistor_asientos` (atajo sin preview) |
| `mcp/tools_search.py` | Salud Odoo y búsqueda de proveedor, producto y cuenta |
| `mcp/session_company.py` | Empresa de la sesión, su formato de números y mapa a perfil Odoo |
| `mcp/api_client.py` | HTTP al matching UI (proceso, Odoo, CSV, Sheets, Holistor). Con base `127.0.0.1` / `localhost`, esas llamadas van en proceso y no se llama a sí mismo |
| `mcp/facturia_client.py` | HTTP a FacturIA (`POST /api/process`, `POST /api/process/arca`, `GET /api/process`, `erp-import/init`) |
| `mcp/upload_routes.py` | Página de subida que abre `prepare_invoice_upload` |
| `mcp/holistor_download.py` | URL corta `GET /api/holistor/asientos/d/{short_id}` (+ compat token largo) arma y descarga el Excel |
| `mcp/auth_context.py` | `ci_session` del OAuth en contextvar por request |
| `mcp/preview.py` (+ `preview_table`, `preview_gaps`, `preview_otros`, `preview_destinations`) | Resumen / gaps. `csv` y `planilla` comparten `destination=excel` y se separan por el tool de cierre |
| `mcp/confirm.py` | Store preview + token de un uso (+ destination + callback erp) |
| `mcp/oauth_as.py` | AS: PKCE, DCR/CIMD, tokens firmados, login FacturIA |
| `mcp/oauth_routes.py` | `/oauth/authorize|token|register` |

Tests: `tests/test_mcp_confirm.py`, `tests/test_mcp_destinations.py`, `tests/test_mcp_edit_lines.py`, `tests/test_mcp_oauth.py` (`PUBLIC_BASE_URL`, audience dual Cloud Run / dominio público, logs 401), `tests/test_mcp_upload.py`.

## Prompt corto (contador)

> Acá va la factura. Somos Holistor / Excel / Odoo. Revisá el matching y cerrá.

Foto o PDF: `prepare_invoice_upload` → link a FacturIA `/client/facturias`; el contador sube ahí y pega el `process_number`.

ARCA: `start_arca_process` → listo → `preview_invoice_match` **sin** destination (tabla por mes + menú; `vista=plano` si pide CSV) → el contador elige → preview con destino (igual mostrar tabla) → reclasificar opcional con `assign_comprobante_cuenta` → cierre. Si ya dijo Holistor: preview holistor (tabla primero) → opcional clasificar → **una** `armar_asiento_holistor` (sin `year_month`; un Excel con todos los meses), con el único link. Al contador: "estoy armando el asiento"; "descargar" solo al dar ese link. Pendiente: asientos 100% separados por categoría (hoy distintas cuentas van en el mismo asiento mensual).
