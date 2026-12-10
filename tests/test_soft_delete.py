"""Tests for process lookup and soft-delete (baja lógica)."""

import unittest
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from facturia_matching.api.proceso_response import _handle_process_load_errors
from facturia_matching.persistence.back_check import AmbiguousProcessError, get_process


def _conn_with(cur):
    conn = MagicMock()
    conn.cursor.return_value = cur
    return conn


class TestGetProcessSoftDelete(unittest.TestCase):
    @patch("facturia_matching.persistence.back_check.get_mysql_connection")
    @patch("facturia_matching.persistence.back_check.get_mysql_table_columns")
    def test_get_process_excludes_deleted_at(self, mock_cols, mock_conn):
        mock_cols.return_value = [
            "id",
            "process_number",
            "company_id",
            "deleted_at",
            "json_data",
        ]
        cur = MagicMock()
        cur.fetchall.return_value = []
        mock_conn.return_value = _conn_with(cur)

        out = get_process(123, empresa=1)
        self.assertIsNone(out)
        conn = mock_conn.return_value
        conn.cursor.assert_called_with(dictionary=True, buffered=True)
        sql = cur.execute.call_args[0][0]
        self.assertIn("deleted_at", sql)
        self.assertIn("IS NULL", sql)
        self.assertIn("process_number", sql)
        self.assertIn("company_id", sql)
        self.assertEqual(cur.execute.call_count, 1)

    @patch("facturia_matching.persistence.back_check.get_mysql_connection")
    @patch("facturia_matching.persistence.back_check.get_mysql_table_columns")
    def test_get_process_without_deleted_at_column(self, mock_cols, mock_conn):
        mock_cols.return_value = ["id", "process_number", "company_id", "json_data"]
        cur = MagicMock()
        cur.fetchall.return_value = [{"id": 1, "company_id": 4}]
        cur.fetchone.return_value = {"id": 1, "process_number": 9, "company_id": 4}
        mock_conn.return_value = _conn_with(cur)

        out = get_process(9)
        self.assertEqual(out["process_number"], 9)
        sql = cur.execute.call_args_list[0][0][0]
        self.assertNotIn("deleted_at", sql)
        full_sql = cur.execute.call_args_list[1][0][0]
        self.assertIn("SELECT *", full_sql)
        self.assertEqual(cur.execute.call_args_list[1][0][1], (1,))

    @patch("facturia_matching.persistence.back_check.get_mysql_connection")
    @patch("facturia_matching.persistence.back_check.get_mysql_table_columns")
    def test_same_number_in_several_companies_is_ambiguous(self, mock_cols, mock_conn):
        mock_cols.return_value = ["id", "process_number", "company_id", "deleted_at"]
        cur = MagicMock()
        cur.fetchall.return_value = [
            {"id": 900, "company_id": 5},
            {"id": 100, "company_id": 2},
        ]
        mock_conn.return_value = _conn_with(cur)

        with self.assertRaises(AmbiguousProcessError) as ctx:
            get_process(201)
        self.assertEqual(ctx.exception.company_ids, [5, 2])
        self.assertIn("201", str(ctx.exception))
        self.assertEqual(cur.execute.call_count, 1)
        cur.fetchone.assert_not_called()

    @patch("facturia_matching.persistence.back_check.get_mysql_connection")
    @patch("facturia_matching.persistence.back_check.get_mysql_table_columns")
    def test_empresa_filter_picks_latest_id_of_that_company(self, mock_cols, mock_conn):
        mock_cols.return_value = ["id", "process_number", "company_id", "deleted_at"]
        cur = MagicMock()
        cur.fetchall.return_value = [
            {"id": 50, "company_id": 5},
            {"id": 40, "company_id": 5},
        ]
        cur.fetchone.return_value = {"id": 50, "process_number": 176, "json_data": "{}"}
        mock_conn.return_value = _conn_with(cur)

        out = get_process(176, empresa="5")
        self.assertEqual(out["id"], 50)
        probe_sql, probe_params = cur.execute.call_args_list[0][0]
        self.assertIn("company_id", probe_sql)
        self.assertEqual(probe_params, (176, "5"))
        self.assertEqual(cur.execute.call_args_list[1][0][1], (50,))

    def test_ambiguous_process_is_http_409(self):
        def _boom():
            raise AmbiguousProcessError(201, [5, 2])

        with self.assertRaises(HTTPException) as ctx:
            _handle_process_load_errors(_boom)
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertIn("empresa", str(ctx.exception.detail))


class TestFetchRecentExcludesSoftDeleted(unittest.TestCase):
    @patch("facturia_matching.persistence.product_label_memory.get_mysql_connection")
    @patch(
        "facturia_matching.persistence.product_label_memory.get_conversion_template_id",
        return_value=99,
    )
    def test_sql_joins_process_and_filters_deleted_at(self, _mock_tid, mock_conn):
        from facturia_matching.persistence.product_label_memory import (
            fetch_recent_conversion_row_lists,
        )

        cur = MagicMock()
        cur.fetchall.return_value = []
        conn = MagicMock()
        conn.cursor.return_value = cur
        mock_conn.return_value = conn

        fetch_recent_conversion_row_lists(1, template_id=99, limit=10)
        sql = cur.execute.call_args[0][0]
        self.assertIn("INNER JOIN", sql)
        self.assertIn("process", sql.lower())
        self.assertIn("deleted_at IS NULL", sql)


if __name__ == "__main__":
    unittest.main()
