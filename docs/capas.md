# Capas y dirección de los imports

Quién puede importar a quién y cómo se controla. Qué hace cada paquete: [arquitectura.md](arquitectura.md).

**Regla:** un paquete usa los de abajo, nunca los de arriba. La controla `tests/test_layers.py` en cada push. También cuentan los imports dentro de funciones: esconden el ciclo, no lo sacan.

## El gráfico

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
     │ miguitas │ ─► │   core    │  carga un proceso y coordina lo de abajo
     └──────────┘    └─────┬─────┘
                           ▼
                     ┌───────────┐
                     │  padron   │  proveedores, impuestos, Excel, Holistor
                     └─────┬─────┘
                           ▼
                     ┌───────────┐
                     │   odoo    │  catálogo, órdenes de compra, import
                     └─────┬─────┘
                           ▼
                     ┌───────────┐
                     │persistence│  conversiones guardadas, memoria aprendida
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

## Cómo se llegó

Había 23 imports hacia arriba. Salieron en tres pasos: `domain` (11), `persistence` (9) y `odoo` → `padron` (3). Ya no quedan excepciones: el test falla con cualquiera.

## Si el test falla

- **Import hacia arriba:** pasar el dato (o la función) por argumento, o mover el código a la capa que lo usa. Ejemplo: `odoo.catalog.get_catalog` recibe `rubro_fallback`, y `core/catalog.py` le pasa el del padrón.
- **Paquete sin capa:** agregarlo a `LAYERS` y a este documento.
