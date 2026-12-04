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
| `proveedor_id` | match proveedor (nombre fuerte → CUIT → fuzzy), `padron.excel.match_proveedor_excel` |
| `tipo_comprobante_id` | letra A/B/C (M→A) + tipo (factura / nota de crédito / débito) de `tipo_comprobante` |
| `punto_venta` / `numero` | `numero_factura` (`00001-00000001`) |
| `fecha_emision` / `fecha_vencimiento` | `fecha` / `fecha_de_vencimiento` (DD/MM/AAAA → ISO) |
| `importe_neto` | `subtotal`, `importe_neto`, … (`_FAC_SUBTOTAL_KEYS`) |
| `alicuotas_iva[]` | `iva_21`, `iva_10_5`, `iva_27` → neto = IVA / tasa. IVA 0 → alícuota «No gravado». Sin desglose: tasa inferida de IVA/neto |
| `importe_percepciones` | `percepcion_iibb` + `percepcion_iva` |
| `importe_impuestos_internos` | `otros_tributos` |
| `categorias[]` / `centros_costo[]` | **Memoria**: la más usada en las últimas facturas del mismo proveedor. Si no hay, fuzzy de la descripción de ítems contra categorías. El operador puede corregir en UI |

## Flujo

```
GET /api/miguitas/proceso/{n}      → facturas matcheadas + catálogo (preview, no escribe)
POST /api/miguitas/import          → valida, deduplica y POST /facturas (confirm=true obligatorio)
```

1. Preview: proveedor, tipo, alícuotas, categorías y centros de costo propuestos + `issues` por comprobante (campos faltantes o inválidos). Un comprobante con `issues` no se importa.
2. Dedupe: antes de crear se lista `GET /facturas?proveedor_id=` (todas las del proveedor, sin filtrar por fecha para atrapar fechas mal cargadas) y se compara tipo + `punto_venta` + `numero` (como enteros). Las `anulada` no cuentan. Si existe → `duplicate`, no se crea.
3. Import: `POST /facturas` por comprobante importable. Devuelve `created` (ids), `skipped_duplicates`, `errors`. Un error de un comprobante no frena los demás. `ok` es `true` solo si se creó al menos uno y no hubo errores.

El alta real (`POST /facturas`) **no** se ejercitó contra producción durante el desarrollo para no crear datos del cliente: los tests la cubren con HTTP mockeado y el payload replica el del front. La primera carga real conviene hacerla con un comprobante de prueba y revisarlo en el front de Miguitas.

### MCP

`preview_miguitas(process_number)` y `import_miguitas(process_number, confirm=true, overrides=[…])` (ver [mcp.md](mcp.md#miguitas-gastos)). Mismo motor que la API; no pasa por `confirm_invoice_preview`.

## Variables de entorno

| Variable | Default | Uso |
|----------|---------|-----|
| `MIGUITAS_BASE_URL` | `https://sisp.miguitas.site` | Base (se agrega `/api` si falta) |
| `MIGUITAS_EMAIL` | — | Cuenta **Operador** |
| `MIGUITAS_PASSWORD` | — | Clave. Solo en `.env` / Secret Manager |
| `MIGUITAS_CATALOG_TTL` | `300` | Segundos de cache de maestros (`invalidate_catalog_cache()` en tests) |
| `MIGUITAS_TIMEOUT` | `30` | Timeout HTTP |

Las credenciales se compartieron por chat: conviene pedir al cliente que las rote al terminar y guardarlas solo como secretos.

## Síntomas frecuentes

| Síntoma | Causa |
|---------|-------|
| `403 No tenés permisos` en maestros / alta | Se está usando la cuenta `Integraciones` en vez de `Operador` |
| `401` repetido | Credencial inválida o cuenta desactivada (un `401` aislado se resuelve solo con re-login) |
| Proveedor sin match | No está en `/proveedores` activos de Miguitas (el alta de proveedor no se hace desde acá) |
| `422` al importar | Algún campo requerido faltó o los importes no cierran (ver `errors[].detail`) |
| Fecha de emisión muy lejana en facturas existentes | Datos de prueba del cliente; el dedupe usa la fecha real del comprobante |

## Qué no hace

- No da de alta proveedores ni maestros.
- No edita ni anula facturas existentes (solo crea).
- No usa el endpoint de reemplazo (`/facturas/{id}/reemplazo`).
