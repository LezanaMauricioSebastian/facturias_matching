# Capas y dirección de los imports

Quién puede importar a quién, cómo está hoy y a dónde va. Qué hace cada paquete: [arquitectura.md](arquitectura.md).

**Regla:** un paquete usa los de abajo, nunca los de arriba. La controla `tests/test_layers.py` en cada push. También cuentan los imports dentro de funciones: esconden el ciclo, no lo sacan.

## Hoy

```
     Navegador (static/js)      Claude / ChatGPT
             │                         │
             ▼                         ▼
       ┌──────────┐              ┌──────────┐
       │   api    │ ◄─────────── │   mcp    │
       └────┬─────┘              └────┬─────┘
            ├──────────────┬──────────┘
            ▼              ▼
     ┌──────────┐   ┌─────────────────────────┐
     │ miguitas │──►│   core ◄──► persistence │
     └────┬─────┘   │     ▲ ▲       ▲ ▲       │
          │         │     │  \     /  │       │  todavía enredado,
          │         │     │    \ /    │       │  pero no puede
          │         │     │    / \    │       │  empeorar
          │         │     ▼  ▼     ▼  ▼       │
          │         │  padron ◄─────► odoo    │
          │         └────────────┬────────────┘
          ▼                      ▼
     ┌─────────────────────────────────────────┐
     │  domain: montos, IVA, formato de números│
     └───────────────────┬─────────────────────┘
                         ▼
     ┌─────────────────────────────────────────┐
     │  infra: settings, cache, bases de datos │
     └─────────────────────────────────────────┘
```

`domain` es cálculo puro, sin base de datos ni red: de `infra` solo usa la normalización de texto, y el test también controla eso.

Fuera del dibujo, por chicos: `facturia` (puente con la app FacturIA, entre `persistence` y `odoo`) y `export` (CSV, a la altura de `miguitas`).

## Objetivo

Todas las flechas hacia abajo:

```
          api  ◄───────────  mcp
           │                  │
           ├─► miguitas ─┐    │
           ▼             ▼    ▼
     ┌─────────────────────────────┐
     │ core: carga un proceso y    │
     │ coordina todo lo de abajo   │
     └──────────────┬──────────────┘
                    ▼
                 padron          proveedores, impuestos, Excel, Holistor
                    ▼
                  odoo           catálogo, órdenes de compra, import
                    ▼
               persistence       conversiones guardadas, memoria aprendida
                    ▼
                 domain          montos, reglas de impuestos, formato de números
                    ▼
                  infra          settings, cache, bases de datos
```

El orden del medio puede ajustarse al mover el código.

## Qué falta

Quedan 12 imports hacia arriba, listados en `KNOWN_UPWARD` (`tests/test_layers.py`):

| Import | Cantidad | Cómo sale |
|--------|----------|-----------|
| `persistence` → `odoo.env` | 4 | Recibir el perfil o la plantilla por argumento. |
| `persistence` → `odoo.catalog`, `odoo.purchase_matching`, `padron` | 4 | `saved_row_remap` coordina catálogo y OC: va en `core`. `template_sheet_memory` recibe por argumento lo que usa de `concept_ai`. |
| `odoo` → `padron.fiscal` | 3 | Recibir los impuestos por argumento o bajar el catálogo de impuestos a `odoo`. |
| `persistence` → `core.load_session` | 1 | `load_process_rows` pasa a `core`. |

`domain` ya está hecho (sacó 11). Sigue `persistence`, que tiene 9 de los 12. En cada paso, comparar la salida vieja y la nueva con los mismos datos.

## Si el test falla

- **Import nuevo hacia arriba:** pasar el dato por argumento, o mover la función a la capa que la usa. No agregarlo a `KNOWN_UPWARD`.
- **Sobra una entrada en `KNOWN_UPWARD`:** se arregló un import; borrar la línea.
- **Paquete sin capa:** agregarlo a `LAYERS` y a este documento.
