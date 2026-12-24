# Match de proveedor: el tipo societario no cuenta

Cambio del 23/12/2026.

## Problema

En Miguitas una factura mostraba «Sin match seguro de proveedor. Sugerido: Cw S.R.L. (83%)».

El último paso del match (fuzzy) comparaba los nombres completos, incluido el «S.R.L.». Contra `Cw S.R.L.`:

| Nombre en la factura | Antes | Ahora |
|----------------------|-------|-------|
| `ZZ S.R.L.`, `PAN S.R.L.` | 83% (sugerencia) | sin sugerencia |
| `GW S.R.L.` | 91% (**se asignaba solo**) | sin sugerencia |
| `C.W. S.R.L.` | 90% (se asignaba) | 100% (se asigna) |
| `CW SRL`, `Cw` | 100% | 100% |

## Cambio

En `padron/excel/excel.py`, el paso fuzzy de `match_proveedor_excel`:

1. Compara `company_key` de ambos lados (sin S.A., S.R.L., S.A.S., puntos ni acentos).
2. Si son iguales ignorando espacios («C W» y «CW»), puntúa 100.
3. Si no, y alguno de los dos queda con menos de 4 caracteres, no los compara por parecido. Sin esta regla, al sacar el «S.R.L.», `CW` daría 100% contra `CW LOGISTICA` y se asignaría solo.

El umbral de Miguitas para asignar sin confirmación sigue en 90. El match por CUIT no cambió.

## Alcance

`match_proveedor_excel` es compartida: el cambio afecta a **Miguitas** y al **padrón Excel / Sheets**.

No afecta al match de proveedor contra Odoo / Postgres (`padron/fiscal/postgres.py`).

## Qué puede notar el operador

- Menos sugerencias falsas: algunas facturas que antes mostraban «Sugerido: X» ahora solo muestran que falta el proveedor.
- Un nombre muy corto con texto agregado (p. ej. `CW DISTRIBUIDORA` contra `Cw S.R.L.`) ya no se sugiere. Hay que elegirlo en el selector.

## Pendiente (no se tocó)

El primer paso (nombre fuerte) sigue puntuando 100 cuando un nombre de 4 o más caracteres está contenido entero en otro (p. ej. `LA ESPIGA` contra `LA ESPIGA DE ORO`).

## Tests

`tests/test_padron_excel.py`:

- `test_compartir_srl_no_acerca_dos_empresas`
- `test_nombre_corto_no_gana_por_estar_contenido`
- `test_siglas_con_puntos_siguen_siendo_la_misma`

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests
```
