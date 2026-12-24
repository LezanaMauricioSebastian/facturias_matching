# Propuesta de arquitectura (diciembre 2026)

Diagnóstico del repo, lo hecho en `refactor/architecture-cleanup` (en dos etapas) y lo que queda pendiente. El estado actual de capas está en [arquitectura.md](arquitectura.md).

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

## Segunda etapa (23/12/2026)

| Paso | Resultado |
|------|-----------|
| Módulos de más de 1.000 líneas | Partidos los seis, moviendo el código sin cambiarlo. `route_padron_excel` → `route_padron_config` / `_sheets` / `_facturas` + `route_holistor`. `holistor_plan` → `plan_integrations` / `_selection` / `_source` / `_rows` / `_search` / `_summary`. `holistor_asientos` → dominio + `asientos_export`. `mcp/preview` → `preview_table` / `_gaps` / `_otros` / `_destinations` / `_catalog`. `mcp/tools_preview` → `tools_assign`, `tools_confirm`, `preview_store`. `miguitas/app.js` → `state`, `render`, `api`, `dom`, `providerCombobox`. |
| Configuración tipada | `infra/settings.py`, con aviso en el log al arrancar. Un test exige que toda variable figure en `.env.example`. Siguen aparte `infra/config.py` (BD) y `odoo/env.py` (credenciales por perfil). |
| Caches | `infra/cache.py`: `TtlCache` + registro con `reset_all_caches()`. Los que tienen forma propia conservan su implementación y se registran. `/invalidate-cache` sigue limitado a la empresa. |
| `core` sin I/O | `core/process_rows.py` arma las filas a partir de `ProcessSources`; `process.py` queda como borde. |
| Seguridad y operación | gitleaks en CI sobre toda la historia. Estáticos con `no-cache` + ETag. Workflow manual de integración. |
| Tests | Los unitarios no leen `.env` ni salen a la red: antes abrían conexiones reales con las credenciales locales. |

## Tercera etapa: dirección de los imports

- `infra` ya no importa `odoo`, y `persistence` ya no importa `mcp`.
- Paquete `domain`: montos, IVA y formato de números, sin I/O.
- `persistence` ya no importa `odoo`, `padron` ni `core`: la plantilla de la conversión entra por argumento, y `saved_row_remap` y `load_process_rows` pasaron a `core`.
- `odoo` ya no importa `padron`: `tax_catalog` y `row_tax_ids` viven en `odoo`, y los rubros de respaldo entran por argumento desde `core/catalog.py`.
- No queda ningún import hacia arriba, y `tests/test_layers.py` falla si aparece uno. Ver [capas.md](capas.md).

## Pendiente

- Funciones largas: `build_process_rows` (334 líneas), `build_asiento_resumen_compras` (323), `build_lookup_decisions` (270).
- Cargar los secrets `STAGING_*` en GitHub para poder usar el workflow **Integration (staging)**, y confirmar que las BDs aceptan conexiones desde GitHub.
- `core/options.py` y `core/load_session.py` todavía leen catálogo, padrón y MySQL: mismo tratamiento que `process.py`.
- `feature/amount-footer-only` tiene 2 commits sin mergear: revisar si siguen haciendo falta.
- Varios venvs locales (`venv/`, `.venv/`, `.venv311/`): quedarse con uno. `venv/` es el que tiene las dependencias de test.
