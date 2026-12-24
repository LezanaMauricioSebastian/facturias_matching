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
     ┌──────────┐    ┌───────────┐
     │ miguitas │ ─► │   core    │
     └──────────┘    └─────┬─────┘
                           ▼
                     ┌───────────┐
                     │  padron   │ ◄─┐
                     └─────┬─────┘   │  3 imports al revés:
                           ▼         │  los únicos que quedan
                     ┌───────────┐   │
                     │   odoo    │ ──┘
                     └─────┬─────┘
                           ▼
                     ┌───────────┐
                     │persistence│
                     └─────┬─────┘
                           ▼
                     ┌───────────┐
                     │  domain   │  montos, IVA, formato de números
                     └─────┬─────┘
                           ▼
                     ┌───────────┐
                     │   infra   │  settings, cache, bases de datos
                     └───────────┘
```

Cada capa puede usar cualquiera de las de abajo, no solo la siguiente.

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

Quedan 3 imports hacia arriba, listados en `KNOWN_UPWARD` (`tests/test_layers.py`), todos de `odoo` a `padron`:

| Import | Cómo sale |
|--------|-----------|
| `odoo/import_/taxes.py` y `odoo/request_context.py` → `padron.fiscal.taxes` | Bajar el catálogo de impuestos a `odoo`, o recibirlo por argumento. |
| `odoo/catalog_resolve.py` → `padron.fiscal.postgres` | Recibir la búsqueda por argumento. |

`domain` y `persistence` ya están hechos (sacaron 11 y 9). En cada paso, comparar la salida vieja y la nueva con los mismos datos.

## Si el test falla

- **Import nuevo hacia arriba:** pasar el dato por argumento, o mover la función a la capa que la usa. No agregarlo a `KNOWN_UPWARD`.
- **Sobra una entrada en `KNOWN_UPWARD`:** se arregló un import; borrar la línea.
- **Paquete sin capa:** agregarlo a `LAYERS` y a este documento.
