#!/usr/bin/env python3
"""
Sync a FacturIAs local export template + demo process into sudataco_staging.

Complemento de ``sync_pepe_local_to_staging.py`` (que no se modifica): este script es
parametrizable y NUNCA pisa filas ajenas. Inserta SOLO:

  - export_templates.id = --template-id (+ su hoja y columnas, ids autoincrementales)
  - company_google_sheets_integrations: la integración destino del template (id fijo si
    está libre en staging; si no, id nuevo y se re-apunta el template)
  - process (company --company-id, process_number = --process-number)

Los datos se leen de un JSON exportado de la DB local (--source-json), no hay nada de
contenido hardcodeado. Credenciales: las mismas que usa sync_pepe_local_to_staging
(variables DB_*_MYSQL o defaults del script existente); nunca se imprimen.

Seguridad:
  - STOP si el template id existe en staging con otro nombre (incluso borrado).
  - STOP si el process_number existe en staging con otra descripción.
  - Backup JSON de las filas afectadas antes de escribir (--backup-file).
  - Una transacción; --dry-run imprime el SQL y no escribe nada.

Uso:
  python scripts/sync_demo_template_to_staging.py --template-id 127 --process-number 126 \
      --source-json ~/facturias_backups/demo_source_template127_process126.json \
      --backup-file ~/facturias_backups/staging_backup_pre_127.json --dry-run
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from decimal import Decimal
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sync_pepe_local_to_staging import SCHEMA, _connect  # noqa: E402


def _jsonable(v: Any) -> Any:
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    return v


def _cols(cur, table: str) -> set[str]:
    cur.execute(f"SHOW COLUMNS FROM `{SCHEMA}`.`{table}`")
    return {r[0] for r in cur.fetchall()}


def _fetch(cur, sql: str, params: tuple = ()) -> list[dict]:
    cur.execute(sql, params)
    names = [d[0] for d in cur.description]
    return [{n: _jsonable(v) for n, v in zip(names, row)} for row in cur.fetchall()]


class Runner:
    def __init__(self, cur, dry_run: bool):
        self.cur, self.dry_run = cur, dry_run
        self.lastrowid = None

    def run(self, table: str, row: dict, valid_cols: set[str]) -> int | None:
        row = {k: v for k, v in row.items() if k in valid_cols}
        names = ", ".join(f"`{k}`" for k in row)
        marks = ", ".join(["%s"] * len(row))
        sql = f"INSERT INTO `{table}` ({names}) VALUES ({marks})"
        shown = {k: (v if not isinstance(v, str) or len(v) < 60 else v[:57] + "...") for k, v in row.items()}
        print(f"SQL: {sql}\n     params={shown}")
        if self.dry_run:
            return None
        self.cur.execute(sql, tuple(row.values()))
        return self.cur.lastrowid


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--template-id", type=int, required=True)
    ap.add_argument("--process-number", type=int, required=True)
    ap.add_argument("--company-id", type=int, default=1)
    ap.add_argument("--source-json", required=True)
    ap.add_argument("--backup-file", required=True)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    src = json.load(open(os.path.expanduser(a.source_json), encoding="utf-8"))
    tpl, sheets, cols, integ, proc = (src[k] for k in ("template", "sheets", "columns", "integration", "process"))
    if tpl["id"] != a.template_id or proc["process_number"] != a.process_number:
        print("STOP: el JSON fuente no coincide con --template-id/--process-number")
        return 2

    conn = _connect()
    cur = conn.cursor()
    try:
        # ---- chequeos de colisión ------------------------------------------------
        ex_t = _fetch(cur, "SELECT id,name,deleted_at FROM export_templates WHERE id=%s", (a.template_id,))
        if ex_t and ex_t[0]["name"] != tpl["name"]:
            print(f"STOP: el template {a.template_id} ya existe en staging con otro contenido: {ex_t}")
            return 2
        ex_p = _fetch(
            cur,
            "SELECT id,process_number,company_id,description FROM process WHERE process_number=%s",
            (a.process_number,),
        )
        for r in ex_p:
            if not (r["company_id"] == a.company_id and r["description"] == proc["description"]):
                print(f"STOP: process_number {a.process_number} ya existe en staging: {ex_p}")
                return 2
        ex_i = _fetch(cur, "SELECT id,company_id,name,spreadsheet_id,sheet_title FROM company_google_sheets_integrations WHERE id=%s", (integ["id"],))
        integ_id = integ["id"]
        integ_exists = False
        if ex_i:
            same = (ex_i[0]["name"] == integ["name"] and ex_i[0]["spreadsheet_id"] == integ["spreadsheet_id"]
                    and ex_i[0]["sheet_title"] == integ["sheet_title"])
            if same:
                integ_exists = True
            else:
                integ_id = None  # id ocupado por otra integración: se usa uno nuevo
        lookup_ids = {c["lookup_integration_id"] for c in cols if c.get("lookup_integration_id")}
        for lid in lookup_ids:
            if not _fetch(cur, "SELECT id FROM company_google_sheets_integrations WHERE id=%s AND deleted_at IS NULL", (lid,)):
                print(f"STOP: la integración de lookup {lid} no existe en staging")
                return 2

        # ---- backup de filas afectadas -------------------------------------------
        backup = {
            "schema": SCHEMA,
            "taken_at": dt.datetime.now().isoformat(),
            "export_templates": _fetch(cur, "SELECT * FROM export_templates WHERE id=%s", (a.template_id,)),
            "export_template_sheets": _fetch(cur, "SELECT * FROM export_template_sheets WHERE template_id=%s", (a.template_id,)),
            "export_template_columns": _fetch(
                cur,
                "SELECT * FROM export_template_columns WHERE sheet_id IN "
                "(SELECT id FROM export_template_sheets WHERE template_id=%s)",
                (a.template_id,),
            ),
            "company_google_sheets_integrations": _fetch(cur, "SELECT * FROM company_google_sheets_integrations WHERE id=%s", (integ["id"],)),
            "process": _fetch(cur, "SELECT id,process_number,company_id,status,description,user_id FROM process WHERE process_number=%s", (a.process_number,)),
            "auto_increment": _fetch(
                cur,
                "SELECT table_name,auto_increment FROM information_schema.tables WHERE table_schema=%s "
                "AND table_name IN ('export_templates','export_template_sheets','export_template_columns',"
                "'company_google_sheets_integrations','process')",
                (SCHEMA,),
            ),
        }
        bpath = os.path.expanduser(a.backup_file)
        if not a.dry_run:
            fd = os.open(bpath, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(backup, fh, ensure_ascii=False, indent=1)
            print(f"Backup staging escrito: {bpath} (modo 600)")
        else:
            print("DRY-RUN: backup que se escribiría:", {k: (len(v) if isinstance(v, list) else v) for k, v in backup.items()})

        r = Runner(cur, a.dry_run)
        created: dict[str, list[int]] = {"integration": [], "template": [], "sheets": [], "columns": [], "process": []}

        # ---- integración destino -------------------------------------------------
        if not integ_exists:
            row = dict(integ)
            if integ_id is None:
                row.pop("id")
            new_id = r.run("company_google_sheets_integrations", row, _cols(cur, "company_google_sheets_integrations"))
            if a.dry_run:
                integ_id = row.get("id", -1)
            else:
                integ_id = row.get("id") or new_id
            created["integration"].append(integ_id)
        print(f"integración destino en staging: id={integ_id} ({'existente' if integ_exists else 'nueva'})")

        # ---- template (idempotente: solo si no existe) --------------------------
        if not ex_t:
            trow = dict(tpl)
            trow["destination_integration_id"] = integ_id if integ_id != -1 else None
            r.run("export_templates", trow, _cols(cur, "export_templates"))
            created["template"].append(a.template_id)
        else:
            print("template ya existe con el mismo nombre; no se reinserta")

        # ---- hoja + columnas ------------------------------------------------------
        have_sheet = _fetch(cur, "SELECT id FROM export_template_sheets WHERE template_id=%s", (a.template_id,))
        if not have_sheet:
            sheet_cols = _cols(cur, "export_template_sheets")
            col_cols = _cols(cur, "export_template_columns")
            for sh in sheets:
                srow = {k: v for k, v in sh.items() if k != "id"}
                srow["template_id"] = a.template_id
                sid = r.run("export_template_sheets", srow, sheet_cols)
                created["sheets"].append(sid or -1)
                for c in [c for c in cols if c["sheet_id"] == sh["id"]]:
                    crow = dict(c)
                    crow["sheet_id"] = sid if sid else -1
                    cid = r.run("export_template_columns", crow, col_cols)
                    created["columns"].append(cid or -1)
        else:
            print("el template ya tiene hoja en staging; no se reinsertan hojas/columnas")

        # ---- proceso ----------------------------------------------------------------
        if not ex_p:
            prow = dict(proc)
            prow["company_id"] = a.company_id
            pid = r.run("process", prow, _cols(cur, "process"))
            created["process"].append(pid or -1)
        else:
            print("el proceso ya existe con la misma descripción; no se reinserta")

        if a.dry_run:
            conn.rollback()
            print("DRY-RUN: nada escrito.")
            return 0

        conn.commit()
        print("COMMIT OK. Creado:", created)
        print("--- ROLLBACK (ejecutar en este orden) ---")
        for sid in created["sheets"]:
            print(f"DELETE FROM `{SCHEMA}`.`export_template_columns` WHERE `sheet_id`={sid};")
            print(f"DELETE FROM `{SCHEMA}`.`export_template_sheets` WHERE `id`={sid};")
        for tid in created["template"]:
            print(f"DELETE FROM `{SCHEMA}`.`export_templates` WHERE `id`={tid};")
        for iid in created["integration"]:
            print(f"DELETE FROM `{SCHEMA}`.`company_google_sheets_integrations` WHERE `id`={iid};")
        for pid in created["process"]:
            print(f"DELETE FROM `{SCHEMA}`.`process` WHERE `id`={pid} AND `process_number`={a.process_number} AND `company_id`={a.company_id};")
        return 0
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
