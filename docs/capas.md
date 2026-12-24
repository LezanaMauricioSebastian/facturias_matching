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
     │  infra: settings, cache, bases de datos │
     └─────────────────────────────────────────┘
```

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
                 domain  (nuevo) montos, reglas de impuestos, formato de números
                    ▼
                  infra          settings, cache, bases de datos
```

`domain` es cálculo puro: sin base de datos ni red. El orden del medio puede ajustarse al mover el código.

## Qué falta

Al 23/12/2026 quedan 23 imports hacia arriba, listados en `KNOWN_UPWARD` (`tests/test_layers.py`):

| Import | Cantidad | Cómo sale |
|--------|----------|-----------|
| `odoo`, `padron` y `persistence` → `core.amounts`, `core.comprobante_tax`, `core.number_format` | 11 | Mover esos módulos a `domain`. `amounts` usa las opciones de IVA de `core/constants.py`, que importa `odoo.env`: separar esas constantes primero. |
| `persistence` → `odoo.env` | 4 | Recibir el perfil o la plantilla por argumento. |
| `persistence` → `odoo.catalog`, `odoo.purchase_matching`, `padron` | 4 | `saved_row_remap` coordina catálogo y OC: va en `core`. `template_sheet_memory` recibe por argumento lo que usa de `concept_ai`. |
| `odoo` → `padron.fiscal` | 3 | Recibir los impuestos por argumento o bajar el catálogo de impuestos a `odoo`. |
| `persistence` → `core.load_session` | 1 | `load_process_rows` pasa a `core`. |

Conviene empezar por `domain`: saca casi la mitad y es lo de menor riesgo. En cada paso, comparar la salida vieja y la nueva con los mismos datos.

## Si el test falla

- **Import nuevo hacia arriba:** pasar el dato por argumento, o mover la función a la capa que la usa. No agregarlo a `KNOWN_UPWARD`.
- **Sobra una entrada en `KNOWN_UPWARD`:** se arregló un import; borrar la línea.
- **Paquete sin capa:** agregarlo a `LAYERS` y a este documento.
