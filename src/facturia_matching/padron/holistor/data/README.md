# Holistor package data

CSV que viajan con la imagen Docker (`COPY src/`).

| Archivo | Rol |
|---------|-----|
| `padron_proveedores_cuentas.csv` | Padrón **demo** (fallback). En producción preferí `padron_rows` por estudio. |
| `plan_cuentas_demo.csv` | Plan de ejemplo. No entra al menú de empresas. Override legado: `HOLISTOR_PLAN_CUENTAS`. |
| `plan_cuentas_tambo.csv` / `plan_cuentas_gruca.csv` | Copia local si Drive no responde. |
| `integrations.json` | Empresas conectadas (id de Drive de cada `plan_cuentas_{empresa}.csv`). |
