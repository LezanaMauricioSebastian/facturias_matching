#!/usr/bin/env python3
"""
Sync Pepe QA export-template rows into sudataco_staging (odoo-dev PROCESS_SCHEMA).

One-shot / rerunnable upsert for FacturIAs local Previsualizar matching:
  GET .../api/padron-excel/entrega?id_cliente=1&proceso=1&id_template=3

FacturIAs Docker guarda plantillas en MySQL local (`facturias`); odoo-dev /
matching-ui con PROCESS_SCHEMA=sudataco_staging lee staging, no ese Docker.
Editar la tilde Sugerir en local no alcanza: hay que sync o UPDATE en staging
(p. ej. Sucursal lookup_suggest=0).

Usage:
  python scripts/sync_pepe_local_to_staging.py
  python scripts/sync_pepe_local_to_staging.py --dry-run

Credentials from env (required) (DB_HOST_MYSQL / DB_USER_MYSQL / DB_PASSWORD_MYSQL)
or the staging values below if unset. Always targets schema sudataco_staging.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any, Iterable, Sequence

import mysql.connector


SCHEMA = "sudataco_staging"

DEFAULT_PORT = 3306

# Concepto Pepe llega vacío a matching-ui: sin descripcion_linea_1 ni texto de ítem
# sintético (evita «Servicio QA FacturIAs» → Servicios/Otros).
PROCESS_JSON = (
    '{"facturas": [{"json": {"items": [{"cantidad": 1, "subtotal": 1000, '
    '"descripcion": "", "alicuota_iva": 21, "precio_unitario": 1000}], '
    '"cabecera": {"fecha": "2026-03-01", "total": 1210, '
    '"cliente": {"razon_social": "Cliente QA"}, "subtotal": 1000, '
    '"file_name": "qa.pdf", "iva_total": 210, '
    '"proveedor": {"cuit": "30-12345678-9", "razon_social": "LA ALEMANA S.R.L."}, '
    '"numero_factura": "A-0001-00001234", "numero_proceso": "1", '
    '"descripcion_linea_1": ""}}}], '
    '"estadisticas": {"status": "completed", "exitosas": 1, '
    '"con_warnings": 0, "total_imagenes": 1}}'
)


def _connect():
    return mysql.connector.connect(
        host=os.environ["DB_HOST_MYSQL"],
        port=int(os.environ.get("DB_PORT_MYSQL") or DEFAULT_PORT),
        user=os.environ["DB_USER_MYSQL"],
        password=os.environ["DB_PASSWORD_MYSQL"],
        database=SCHEMA,
        autocommit=False,
    )


def _cols(cur, table: str) -> set[str]:
    cur.execute(f"SHOW COLUMNS FROM `{SCHEMA}`.`{table}`")
    return {row[0] for row in cur.fetchall()}


def _exec(cur, sql: str, params: Sequence[Any] | None = None, *, dry_run: bool) -> None:
    print(f"SQL: {sql}" + (f" | params={params}" if params else ""))
    if dry_run:
        return
    cur.execute(sql, params or ())


def ensure_schema(cur, *, dry_run: bool) -> None:
    integ_cols = _cols(cur, "company_google_sheets_integrations")
    if "access_mode" not in integ_cols:
        _exec(
            cur,
            "ALTER TABLE `company_google_sheets_integrations` "
            "ADD COLUMN `access_mode` VARCHAR(20) NOT NULL DEFAULT 'read' "
            "AFTER `is_active`",
            dry_run=dry_run,
        )

    tpl_cols = _cols(cur, "export_templates")
    if "destination_integration_id" not in tpl_cols:
        _exec(
            cur,
            "ALTER TABLE `export_templates` "
            "ADD COLUMN `destination_integration_id` INT(11) UNSIGNED NULL "
            "AFTER `export_format`",
            dry_run=dry_run,
        )
        # FK optional — skip if already present or privilege/engine issues.
        if not dry_run:
            cur.execute(
                """
                SELECT CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS
                WHERE TABLE_SCHEMA=%s AND TABLE_NAME='export_templates'
                  AND CONSTRAINT_NAME='exp_tpl_destination_integration_fk'
                """,
                (SCHEMA,),
            )
            if not cur.fetchone():
                try:
                    cur.execute(
                        "ALTER TABLE `export_templates` "
                        "ADD CONSTRAINT `exp_tpl_destination_integration_fk` "
                        "FOREIGN KEY (`destination_integration_id`) "
                        "REFERENCES `company_google_sheets_integrations`(`id`) "
                        "ON DELETE SET NULL ON UPDATE CASCADE"
                    )
                    print("Added FK exp_tpl_destination_integration_fk")
                except mysql.connector.Error as exc:
                    print(f"WARN: could not add destination FK: {exc}")


def detach_reclaimed_sheets(cur, *, dry_run: bool) -> None:
    """Templates 2/3 are reclaimed for Pepe; drop leftover sheets 9/50 for those ids."""
    _exec(
        cur,
        "DELETE FROM `export_template_columns` WHERE `sheet_id` IN (9, 50)",
        dry_run=dry_run,
    )
    _exec(
        cur,
        "DELETE FROM `export_template_sheets` WHERE `id` IN (9, 50)",
        dry_run=dry_run,
    )


def upsert_integrations(cur, *, dry_run: bool) -> None:
    cols = _cols(cur, "company_google_sheets_integrations")
    has_access = "access_mode" in cols
    sql = """
        INSERT INTO `company_google_sheets_integrations` (
            `id`, `company_id`, `name`, `spreadsheet_url`, `spreadsheet_id`,
            `sheet_title`, `sheet_gid`, `selected_columns`, `mapping`,
            `refresh_minutes`, `is_active`{access}, `created_at`, `updated_at`, `deleted_at`
        ) VALUES
        (1,1,'Pepe — Lectura (Config / matching)',
         'https://docs.google.com/spreadsheets/d/1klqwF-8c-xnXvHB1GJ2f8x9vOoJi4-PB-HavIh1wULA/edit?usp=sharing',
         '1klqwF-8c-xnXvHB1GJ2f8x9vOoJi4-PB-HavIh1wULA','Config','1583130206',
         '["Mes","Sucursal","Proveedores","Conceptos","Forma de Pago","Estado de Deuda","Tipo Comprobante","Categoria de Gasto"]',
         NULL,5,1{access_read},'2026-12-08 13:25:48','2026-12-08 16:55:49',NULL),
        (2,1,'Mi salida — Escritura (Gastos Pepe)',
         'https://docs.google.com/spreadsheets/d/1f2pvbUr0bIzNfip_VzxCPg_MtEF5UZC9ctvus34SERk/edit?usp=sharing',
         '1f2pvbUr0bIzNfip_VzxCPg_MtEF5UZC9ctvus34SERk','Hoja 1','0','[]',
         NULL,5,1{access_write},'2026-12-08 13:25:55','2026-12-08 16:55:49',NULL)
        ON DUPLICATE KEY UPDATE
            `company_id`=VALUES(`company_id`),
            `name`=VALUES(`name`),
            `spreadsheet_url`=VALUES(`spreadsheet_url`),
            `spreadsheet_id`=VALUES(`spreadsheet_id`),
            `sheet_title`=VALUES(`sheet_title`),
            `sheet_gid`=VALUES(`sheet_gid`),
            `selected_columns`=VALUES(`selected_columns`),
            `mapping`=VALUES(`mapping`),
            `refresh_minutes`=VALUES(`refresh_minutes`),
            `is_active`=VALUES(`is_active`),
            {access_upd}
            `updated_at`=VALUES(`updated_at`),
            `deleted_at`=VALUES(`deleted_at`)
    """.format(
        access=", `access_mode`" if has_access else "",
        access_read=",'read'" if has_access else "",
        access_write=",'write'" if has_access else "",
        access_upd="`access_mode`=VALUES(`access_mode`)," if has_access else "",
    )
    _exec(cur, sql, dry_run=dry_run)


def upsert_templates(cur, *, dry_run: bool) -> None:
    cols = _cols(cur, "export_templates")
    has_dest = "destination_integration_id" in cols
    sql = """
        INSERT INTO `export_templates` (
            `id`, `company_id`, `name`, `export_format`{dest},
            `is_active`, `created_at`, `updated_at`, `deleted_at`
        ) VALUES
        (2,1,'QA External Output','google_sheets'{dest2},0,
         '2026-12-08 13:26:45','2026-12-08 16:55:50',NULL),
        (3,1,'Gastos Pepe','google_sheets'{dest3},1,
         '2026-12-08 16:55:50','2026-12-08 16:55:50',NULL)
        ON DUPLICATE KEY UPDATE
            `company_id`=VALUES(`company_id`),
            `name`=VALUES(`name`),
            `export_format`=VALUES(`export_format`),
            {dest_upd}
            `is_active`=VALUES(`is_active`),
            `updated_at`=VALUES(`updated_at`),
            `deleted_at`=VALUES(`deleted_at`)
    """.format(
        dest=", `destination_integration_id`" if has_dest else "",
        dest2=",2" if has_dest else "",
        dest3=",2" if has_dest else "",
        dest_upd=(
            "`destination_integration_id`=VALUES(`destination_integration_id`),"
            if has_dest
            else ""
        ),
    )
    _exec(cur, sql, dry_run=dry_run)


def upsert_sheets(cur, *, dry_run: bool) -> None:
    _exec(
        cur,
        """
        INSERT INTO `export_template_sheets` (
            `id`, `template_id`, `name`, `sort_order`, `external_lookup_enabled`,
            `created_at`, `updated_at`
        ) VALUES
        (2,2,'Hoja 1',0,0,'2026-12-08 13:26:45','2026-12-08 13:26:45'),
        (3,3,'Gastos',0,1,'2026-12-08 16:55:50','2026-12-08 16:55:50')
        ON DUPLICATE KEY UPDATE
            `template_id`=VALUES(`template_id`),
            `name`=VALUES(`name`),
            `sort_order`=VALUES(`sort_order`),
            `external_lookup_enabled`=VALUES(`external_lookup_enabled`),
            `updated_at`=VALUES(`updated_at`)
        """,
        dry_run=dry_run,
    )


def upsert_columns(cur, *, dry_run: bool) -> None:
    _exec(
        cur,
        """
        INSERT INTO `export_template_columns` (
            `id`, `sheet_id`, `header_label`, `source_type`, `source_value`,
            `should_repeat`, `lookup_integration_id`, `lookup_sheet_title`,
            `lookup_match_column`, `lookup_return_column`, `lookup_suggest`,
            `sort_order`, `created_at`, `updated_at`
        ) VALUES
        (1,2,'nro','canonical','cabecera.numero_factura',0,NULL,NULL,NULL,NULL,1,0,'2026-12-08 13:26:45','2026-12-08 13:26:45'),
        (2,2,'descripcion','canonical','cabecera.descripcion_linea_1',0,NULL,NULL,NULL,NULL,1,1,'2026-12-08 13:26:45','2026-12-08 13:26:45'),
        (3,2,'categoria gasto','static','',0,NULL,NULL,NULL,NULL,1,2,'2026-12-08 13:26:45','2026-12-08 13:26:45'),
        (4,2,'subtotal','canonical','cabecera.subtotal',0,NULL,NULL,NULL,NULL,1,3,'2026-12-08 13:26:45','2026-12-08 13:26:45'),
        (5,2,'impuestos','canonical','cabecera.iva_total',0,NULL,NULL,NULL,NULL,1,4,'2026-12-08 13:26:45','2026-12-08 13:26:45'),
        (6,2,'total','canonical','cabecera.total',0,NULL,NULL,NULL,NULL,1,5,'2026-12-08 13:26:45','2026-12-08 13:26:45'),
        (7,3,'Mes','static','',0,1,'Config','Mes',NULL,1,0,'2026-12-08 16:55:50','2026-12-08 16:55:50'),
        (8,3,'Sucursal','static','',0,1,'Config','Sucursal',NULL,0,0,'2026-12-08 16:55:50','2026-12-08 16:55:50'),
        (9,3,'Proveedor','canonical','cabecera.proveedor.razon_social',0,1,'Config','Proveedores',NULL,1,0,'2026-12-08 16:55:50','2026-12-08 16:55:50'),
        (10,3,'Concepto','static','',0,1,'Config','Conceptos',NULL,1,0,'2026-12-08 16:55:50','2026-12-08 16:55:50'),
        (11,3,'Fecha','canonical','cabecera.fecha',0,NULL,NULL,NULL,NULL,1,0,'2026-12-08 16:55:50','2026-12-08 16:55:50'),
        (12,3,'Monto','canonical','cabecera.total',0,NULL,NULL,NULL,NULL,1,0,'2026-12-08 16:55:50','2026-12-08 16:55:50'),
        (13,3,'Fecha de pago','static','',0,NULL,NULL,NULL,NULL,1,0,'2026-12-08 16:55:50','2026-12-08 16:55:50'),
        (14,3,'Mes de pago','static','',0,1,'Config','Mes',NULL,1,0,'2026-12-08 16:55:50','2026-12-08 16:55:50'),
        (15,3,'Forma de pago','canonical','cabecera.forma_de_pago',0,1,'Config','Forma de Pago',NULL,1,0,'2026-12-08 16:55:50','2026-12-08 16:55:50'),
        (16,3,'Categoría gasto','static','',0,1,'Config','Categoria de Gasto',NULL,1,0,'2026-12-08 16:55:50','2026-12-08 16:55:50'),
        (17,3,'Observación','static','',0,NULL,NULL,NULL,NULL,1,0,'2026-12-08 16:55:50','2026-12-08 16:55:50'),
        (18,3,'Estado de Deuda','static','Pagado',0,1,'Config','Estado de Deuda',NULL,1,0,'2026-12-08 16:55:50','2026-12-08 16:55:50')
        ON DUPLICATE KEY UPDATE
            `sheet_id`=VALUES(`sheet_id`),
            `header_label`=VALUES(`header_label`),
            `source_type`=VALUES(`source_type`),
            `source_value`=VALUES(`source_value`),
            `should_repeat`=VALUES(`should_repeat`),
            `lookup_integration_id`=VALUES(`lookup_integration_id`),
            `lookup_sheet_title`=VALUES(`lookup_sheet_title`),
            `lookup_match_column`=VALUES(`lookup_match_column`),
            `lookup_return_column`=VALUES(`lookup_return_column`),
            `lookup_suggest`=VALUES(`lookup_suggest`),
            `sort_order`=VALUES(`sort_order`),
            `updated_at`=VALUES(`updated_at`)
        """,
        dry_run=dry_run,
    )


def upsert_process(cur, *, dry_run: bool) -> None:
    cur.execute(
        "SELECT `id` FROM `process` WHERE `process_number`=%s AND `company_id`=%s "
        "AND `deleted_at` IS NULL ORDER BY `id` DESC LIMIT 1",
        (1, 1),
    )
    row = cur.fetchone()
    if row:
        _exec(
            cur,
            """
            UPDATE `process`
            SET `json_data`=%s,
                `description`='QA local sheets',
                `status`='success',
                `user_id`=2,
                `updated_at`='2026-12-08 16:27:58',
                `deleted_at`=NULL
            WHERE `id`=%s
            """,
            (PROCESS_JSON, row[0]),
            dry_run=dry_run,
        )
        print(f"Updated process id={row[0]} (process_number=1, company_id=1)")
        return

    _exec(
        cur,
        """
        INSERT INTO `process` (
            `process_number`, `created_at`, `updated_at`, `deleted_at`,
            `created_by`, `updated_by`, `deleted_by`, `json_data`,
            `description`, `status`, `user_id`, `company_id`
        ) VALUES (
            1,'2026-12-08 16:27:31','2026-12-08 16:27:58',NULL,
            NULL,NULL,NULL,%s,'QA local sheets','success',2,1
        )
        """,
        (PROCESS_JSON,),
        dry_run=dry_run,
    )
    print("Inserted new process_number=1 company_id=1")


def inspect_before(cur) -> None:
    print("=== BEFORE / safety ===")
    cur.execute("SELECT id,name FROM companies WHERE id=1")
    print("company:", cur.fetchall())
    cur.execute("SELECT COUNT(*) FROM process WHERE company_id=1")
    print("process_count company1:", cur.fetchone()[0])
    cur.execute(
        "SELECT id,name,is_active,deleted_at FROM export_templates WHERE id IN (2,3)"
    )
    print("templates 2/3:", cur.fetchall())
    cur.execute(
        "SELECT id,company_id,name FROM company_google_sheets_integrations WHERE id IN (1,2)"
    )
    print("integrations 1/2:", cur.fetchall())
    cur.execute(
        "SELECT id,template_id,name FROM export_template_sheets "
        "WHERE id IN (2,3) OR template_id IN (2,3)"
    )
    print("sheets for tpl 2/3:", cur.fetchall())
    cur.execute(
        "SELECT id,process_number,company_id,status,CHAR_LENGTH(json_data) "
        "FROM process WHERE process_number=1 AND company_id=1"
    )
    print("process 1/1:", cur.fetchall())


def inspect_after(cur) -> None:
    print("=== AFTER ===")
    for table, sql in (
        (
            "integrations",
            "SELECT id,company_id,name,access_mode,sheet_title,deleted_at "
            "FROM company_google_sheets_integrations WHERE id IN (1,2)",
        ),
        (
            "templates",
            "SELECT id,name,export_format,destination_integration_id,is_active,deleted_at "
            "FROM export_templates WHERE id IN (2,3)",
        ),
        (
            "sheets",
            "SELECT id,template_id,name,external_lookup_enabled "
            "FROM export_template_sheets WHERE template_id IN (2,3) ORDER BY id",
        ),
        (
            "columns",
            "SELECT id,sheet_id,header_label,lookup_integration_id,lookup_match_column "
            "FROM export_template_columns WHERE id BETWEEN 1 AND 18 ORDER BY id",
        ),
        (
            "process",
            "SELECT id,process_number,company_id,status,description,CHAR_LENGTH(json_data) "
            "FROM process WHERE process_number=1 AND company_id=1",
        ),
    ):
        try:
            cur.execute(sql)
            print(f"{table}:", cur.fetchall())
        except mysql.connector.Error as exc:
            print(f"{table}: ERROR {exc}")


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(list(argv) if argv is not None else None)

    conn = _connect()
    cur = conn.cursor()
    try:
        inspect_before(cur)
        company = None
        cur.execute("SELECT id,name FROM companies WHERE id=1")
        company = cur.fetchone()
        if not company:
            print("STOP: company id=1 missing")
            return 2
        cur.execute("SELECT COUNT(*) FROM process WHERE company_id=1")
        pcount = cur.fetchone()[0]
        # Staging Dinner tenant is expected; refuse only if absurdly huge.
        if pcount > 5000:
            print(f"STOP: company 1 looks like heavy live data ({pcount} processes)")
            return 2

        ensure_schema(cur, dry_run=args.dry_run)
        if not args.dry_run:
            # refresh column cache after ALTER
            pass
        detach_reclaimed_sheets(cur, dry_run=args.dry_run)
        upsert_integrations(cur, dry_run=args.dry_run)
        upsert_templates(cur, dry_run=args.dry_run)
        upsert_sheets(cur, dry_run=args.dry_run)
        upsert_columns(cur, dry_run=args.dry_run)
        upsert_process(cur, dry_run=args.dry_run)

        if args.dry_run:
            print("Dry-run only; rolling back")
            conn.rollback()
        else:
            conn.commit()
            print("Committed")
            inspect_after(cur)
        return 0
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
