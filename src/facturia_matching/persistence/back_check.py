"""Consulta procesos FacturIA en MySQL (schema configurable vía PROCESS_SCHEMA)."""

from typing import Any, Dict, List, Optional

from facturia_matching.infra.config import (
    PROCESS_SCHEMA,
    _mysql_table_ref,
    get_mysql_connection,
    get_mysql_table_columns,
)

PROCESS_TABLE = "process"
PROCESS_NUMBER_COL = "process_number"
EMPRESA_COL_CANDIDATES = (
    "empresa_id",
    "company_id",
    "nro_empresa",
    "numero_empresa",
    "company_number",
    "empresa",
    "id_empresa",
)


class MySQLUnavailableError(RuntimeError):
    """MySQL inaccesible o sin credenciales configuradas."""


class ProcessTableError(RuntimeError):
    """Tabla/columnas de proceso no encontradas en MySQL."""


class AmbiguousProcessError(RuntimeError):
    """process_number existe en más de una empresa y el request no filtró."""

    def __init__(self, process_number: Any, company_ids: List[Any]):
        self.process_number = process_number
        self.company_ids = list(company_ids)
        ids = ", ".join(str(c) for c in self.company_ids)
        super().__init__(
            f"El proceso {process_number} existe en más de una empresa ({ids}). "
            "Indicá empresa (company_id)."
        )


def _find_empresa_column(cols: List[str]) -> Optional[str]:
    lower_map = {c.lower(): c for c in cols}
    for candidate in EMPRESA_COL_CANDIDATES:
        if candidate in lower_map:
            return lower_map[candidate]
    return None


def _column_named(cols: List[str], name: str) -> Optional[str]:
    for col in cols:
        if col.lower() == name:
            return col
    return None


def _as_match_row(
    row: Dict[str, Any], *, id_col: Optional[str], company_col: Optional[str]
) -> Dict[str, Any]:
    """Normaliza el probe a claves ``id`` / ``company_id`` (el alias real puede variar)."""
    out = dict(row)
    if id_col and id_col != "id":
        out["id"] = row.get(id_col)
    if company_col and "company_id" not in out:
        out["company_id"] = row.get(company_col)
    return out


def _choose_process_match(
    matches: List[Dict[str, Any]],
    process_number: Any,
    *,
    empresa_filtered: bool,
) -> Optional[Dict[str, Any]]:
    """Una fila por empresa (la de id más alto). Sin filtro y varias empresas → error.

    El cursor C de mysql-connector deja ``unread_result`` si ``fetchone`` no
    consume el result set. Varias empresas con el mismo ``process_number``
    hacían fallar ``cursor.close()`` con ``Unread result found`` (HTTP 500).
    """
    if not matches:
        return None
    groups: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for row in matches:
        if "company_id" in row:
            key = "" if row.get("company_id") is None else str(row.get("company_id"))
        else:
            key = str(row.get("id"))
        if key not in groups:
            groups[key] = row
            order.append(key)
    if len(groups) == 1 or empresa_filtered:
        return groups[order[0]]
    company_ids = [
        groups[key].get("company_id") if "company_id" in groups[key] else groups[key].get("id")
        for key in order
    ]
    raise AmbiguousProcessError(process_number, company_ids)


def get_process(
    process_number,
    empresa: Optional[Any] = None,
    table: str = PROCESS_TABLE,
    schema: str = PROCESS_SCHEMA,
) -> Optional[Dict[str, Any]]:
    """Devuelve la fila del proceso como dict (columnas según information_schema)."""
    cols = get_mysql_table_columns(table, schema)
    if not cols:
        try:
            conn = get_mysql_connection()
            conn.close()
        except Exception as e:
            raise MySQLUnavailableError(
                "No se pudo conectar a MySQL. Probá de nuevo en unos segundos."
            ) from e
        raise ProcessTableError(f"No se encontró la tabla {schema}.{table} en MySQL.")
    if PROCESS_NUMBER_COL not in cols:
        raise ProcessTableError(
            f"Columna {PROCESS_NUMBER_COL} no existe en {schema}.{table}: {cols}"
        )

    conditions = [f"`{PROCESS_NUMBER_COL}` = %s"]
    params: List[Any] = [process_number]

    empresa_filtered = False
    if empresa is not None and str(empresa).strip() != "":
        empresa_col = _find_empresa_column(cols)
        if empresa_col:
            conditions.append(f"`{empresa_col}` = %s")
            params.append(empresa)
            empresa_filtered = True

    # Baja lógica FacturIA: no servir procesos soft-deleted.
    if "deleted_at" in {c.lower() for c in cols}:
        # Mantener el nombre real de columna (case según information_schema).
        deleted_col = next(c for c in cols if c.lower() == "deleted_at")
        conditions.append(f"`{deleted_col}` IS NULL")

    table_ref = _mysql_table_ref(schema, table)
    where_sql = " AND ".join(conditions)
    id_col = _column_named(cols, "id")
    company_col = _find_empresa_column(cols)
    try:
        conn = get_mysql_connection()
    except Exception as e:
        raise MySQLUnavailableError(
            "No se pudo conectar a MySQL. Probá de nuevo en unos segundos."
        ) from e
    try:
        # buffered: el C-ext tira InternalError("Unread result found") en close()
        # si queda más de una fila sin consumir (process_number repetido por empresa).
        cur = conn.cursor(dictionary=True, buffered=True)
        try:
            if id_col:
                probe_cols = [f"`{id_col}`"]
                if company_col and company_col.lower() != "id":
                    probe_cols.append(f"`{company_col}`")
                cur.execute(
                    f"SELECT {', '.join(probe_cols)} FROM {table_ref} "
                    f"WHERE {where_sql} ORDER BY `{id_col}` DESC",
                    tuple(params),
                )
                matches = [
                    _as_match_row(row, id_col=id_col, company_col=company_col)
                    for row in (cur.fetchall() or [])
                ]
                chosen = _choose_process_match(
                    matches, process_number, empresa_filtered=empresa_filtered
                )
                if not chosen or chosen.get("id") is None:
                    return None
                cur.execute(
                    f"SELECT * FROM {table_ref} WHERE `{id_col}` = %s",
                    (chosen["id"],),
                )
                row = cur.fetchone()
                return row if row else None

            cur.execute(
                f"SELECT * FROM {table_ref} WHERE {where_sql}",
                tuple(params),
            )
            matches = [
                _as_match_row(row, id_col=None, company_col=company_col)
                for row in (cur.fetchall() or [])
            ]
            return _choose_process_match(
                matches, process_number, empresa_filtered=empresa_filtered
            )
        finally:
            cur.close()
    finally:
        conn.close()


if __name__ == "__main__":
    print(get_process(185))
