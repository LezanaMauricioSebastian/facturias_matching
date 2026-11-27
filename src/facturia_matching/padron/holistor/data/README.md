# Holistor package data

CSV que viajan con la imagen Docker (`COPY src/`).

| Archivo | Rol |
|---------|-----|
| `padron_proveedores_cuentas.csv` | Padrón **demo** (fallback). En producción preferí `padron_rows` por estudio. |
| `plan_cuentas_demo.csv` | Plan de cuentas ejemplo (imputables). Override: `HOLISTOR_PLAN_CUENTAS`. |
