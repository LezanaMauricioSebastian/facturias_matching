# Propuesta de arquitectura (diciembre 2026)

Diagnóstico del repo y hoja de ruta. La primera parte es lo que ya se hizo en `refactor/architecture-cleanup`. La segunda son los próximos pasos, en orden de impacto / riesgo. El estado actual de capas está en [arquitectura.md](arquitectura.md).

## Hecho en esta rama

| Cambio | Por qué |
|--------|---------|
| Se borraron los 19 shims `padron/<nombre>.py` (proxies con `__getattribute__` / `__setattr__`). Todo importa `padron.fiscal`, `padron.excel` o `padron.holistor`. `concept_ai` pasó a `padron/excel/`. | Dos rutas para el mismo módulo; un `patch()` podía apuntar a cualquiera de las dos. La raíz de `padron/` queda vacía. |
| `padron/fiscal/taxes.py` importa explícitamente los 16 nombres de `tax_catalog` que usa. Antes copiaba **todo** el namespace en runtime. | 12 «nombres indefinidos» para linters y lectores. |
| 103 imports sin uso y 3 variables muertas, fuera. Las reexportaciones intencionales llevan `# noqa: F401 (re-export)`. | Lectura y grafo de dependencias reales. |
| `pyproject.toml` es la única fuente de dependencias (extras `mcp`, `dev`). `requirements.txt` = `-e .[mcp,dev]`. Docker instala `/app[mcp]`. Se quitó `anthropic` (no se usaba). | Las dos listas habían divergido. |
| CI: instala `.[mcp,dev]`, corre `ruff` + `pytest` y también se dispara en `refactor/**`. | CI estaba rojo en `main` desde el PR #1 (faltaba `httpx2` para `TestClient`). |
| Tests: smoke de `get_proceso` vía `TestClient`. Dos tests de `test_empresa_odoo_profile` tenían el mismo nombre (uno nunca corría). El de integración toma `FACTURIA_IT_EMPRESA` y se saltea si el proceso es ambiguo. | Tests que mentían o fallaban por el entorno. |
| Miguitas: el combobox de proveedor reusa `static/js/combobox/dropdown.js`. | Copia de ~130 líneas que, además, sumaba 2 listeners globales (`scroll`/`resize`) en **cada** re-render, y un blur tardío cerraba la lista recién reabierta. |
| `.dockerignore` excluye `.env.*`. Un script nuevo traía host / usuario / password de MySQL hardcodeados: se pasó a variables de entorno antes del primer commit. | Secretos fuera del contexto de build y de git. |

## Próximos pasos

### 1. Partir los módulos de más de 1.000 líneas (impacto alto, riesgo medio)

Concentran casi todos los cambios recientes y los conflictos de merge.

| Módulo | Líneas | Corte sugerido |
|--------|--------|----------------|
| `api/route_padron_excel.py` | ~1.190 | Un router por recurso: `route_padron_config.py` (`/config`, `/upload`, `/data`), `route_padron_facturas.py` (`/facturas*`, `/match`, `/preview`), `route_padron_sheets.py` (`/sheets*`, `/gastos/append`, `/entrega`), `route_holistor.py` (`/holistor/*`). Mismo prefijo, `routes.py` los compone. |
| `padron/holistor/holistor_plan.py` | ~1.290 | `plan_source.py` (Sheets / `integrations.json` / CSV + cache TTL), `plan_search.py` (`suggest_codes_multi`, normalización), `plan_summary.py` (capítulos, cuentas frecuentes y de sistema). |
| `mcp/preview.py` | ~1.140 | `preview_table.py` (tabla markdown mes/plano, formato de montos), `preview_gaps.py` (gaps por destino), `preview_otros.py` (otros impuestos). |
| `padron/holistor/holistor_asientos.py` | ~1.130 | Armado del asiento (dominio) separado de la serialización XLSX/CSV. |
| `mcp/tools_preview.py` | ~1.100 | Una tool por archivo o por familia (assign, confirm, import). |
| `static/js/miguitas/app.js` | ~1.050 | `miguitas/render.js` (cards Lista/Carrusel), `miguitas/state.js` (comps, overrides), `miguitas/api.js`. Mismo patrón que `static/js/` de la UI principal. |

Regla: mover sin cambiar comportamiento, un módulo por PR, con los tests existentes como red. Cada corte actualiza [modulos-python.md](modulos-python.md) / [modulos-frontend.md](modulos-frontend.md).

### 2. Configuración tipada en un solo lugar (impacto alto, riesgo bajo)

Hay ~40 variables de entorno distintas leídas con `os.getenv` fuera de `infra/` (10 solo en `mcp/server.py`). Propuesta: un `infra/settings.py` con dataclasses por área (`McpSettings`, `MiguitasSettings`, `HolistorSettings`, …), leídas una vez y validadas al arrancar. `.env.example` se puede generar o validar desde ahí con un test, para que no vuelva a divergir.

### 3. Caches con un solo mecanismo (impacto medio, riesgo bajo)

13 caches a nivel módulo, cada uno con su `reset_*` / `clear_*` / `invalidate_*`. Propuesta: un helper `infra/cache.py` (TTL + clave por perfil/empresa) con registro central y un `reset_all_caches()` para tests y para `/invalidate-cache`. Deja explícito qué cache es por instancia de Cloud Run (hoy todas lo son).

### 4. `core` sin I/O (impacto medio, riesgo medio)

`core/process.py` todavía llama a padrón, catálogo Odoo y MySQL dentro del loop de `parse_process_json`. Siguiente paso natural después de `load_session`: pasarle un objeto «proveedor de datos» (catálogo, padrón, memoria) como argumento. Así el armado de filas se testea con fakes simples, sin `patch` sobre rutas de módulo, y se cierra la regla «el perfil Odoo entra por argumento; el ContextVar queda en el borde».

### 5. Seguridad y operación (riesgo bajo)

- Escaneo de secretos en CI (p. ej. `gitleaks`): ya apareció un password en un script.
- Cache-busting de estáticos: hoy es `?v=mtime` manual en `index.html`. Un hash por archivo al build (o `ETag` + `Cache-Control: no-cache` en `/js`) evita sesiones con JS viejo después de un deploy.
- Integración: un job manual (`workflow_dispatch`) con credenciales de staging que corra `tests/integration`.

### 6. Higiene

- Ramas en `origin` ya mergeadas en `main` que se pueden borrar: `cursor/product-label-memory-table`, `feature/escritura-sheets-excel`, `feature/excel-user-flag`, `feature/mcp-accountants`, `feature/sheets-header-row-next-row`, `feature/tax-amounts-footer-only`, `fix/project-hardening`. `feature/amount-footer-only` **no** está mergeada: revisar antes.
- Varios venvs locales (`venv/`, `.venv/`, `.venv311/`): quedarse con uno.
