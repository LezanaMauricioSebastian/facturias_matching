"""Pool MySQL: reuso de conexiones, timeout corto y reintento."""

import time
import unittest
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from facturia_matching.api.proceso_response import _handle_process_load_errors
from facturia_matching.infra import mysql_pool
from facturia_matching.persistence.back_check import MySQLUnavailableError, get_process


class _FakeConn:
    def __init__(self, alive=True):
        self.alive = alive
        self.closed = False
        self.rolled_back = 0
        self.pings = 0

    def ping(self, reconnect=False, attempts=1, delay=0):
        self.pings += 1
        if not self.alive or self.closed:
            raise RuntimeError("server has gone away")

    def rollback(self):
        self.rolled_back += 1
        if not self.alive or self.closed:
            raise RuntimeError("server has gone away")

    def close(self):
        self.closed = True

    def cursor(self, *args, **kwargs):
        return MagicMock()

    def commit(self):
        return None


class _ConnectError(Exception):
    def __init__(self, message, errno):
        super().__init__(message)
        self.errno = errno


class TestMysqlPool(unittest.TestCase):
    def setUp(self):
        mysql_pool.reset_mysql_pool()

    def tearDown(self):
        mysql_pool.reset_mysql_pool()

    def test_close_returns_connection_for_reuse(self):
        created = []

        def fake_connect(**kwargs):
            conn = _FakeConn()
            created.append(conn)
            return conn

        with patch("facturia_matching.infra.mysql_pool.connect_mysql", side_effect=fake_connect):
            first = mysql_pool.checkout_mysql_connection()
            first.close()
            second = mysql_pool.checkout_mysql_connection()
            self.assertIs(second._conn, first._conn)
            second.close()

        self.assertEqual(len(created), 1)
        self.assertFalse(created[0].closed)
        self.assertGreaterEqual(created[0].rolled_back, 1)

    def test_dead_idle_connection_is_replaced(self):
        created = []

        def fake_connect(**kwargs):
            conn = _FakeConn()
            created.append(conn)
            return conn

        with patch("facturia_matching.infra.mysql_pool.connect_mysql", side_effect=fake_connect):
            first = mysql_pool.checkout_mysql_connection()
            first.close()
            created[0].alive = False
            second = mysql_pool.checkout_mysql_connection()
            self.assertIsNot(second._conn, created[0])
            second.close()

        self.assertEqual(len(created), 2)
        self.assertTrue(created[0].closed)

    def test_connect_timeout_retries_once(self):
        calls = {"n": 0}

        def fake_connect(**kwargs):
            calls["n"] += 1
            self.assertEqual(kwargs["connection_timeout"], 8)
            if calls["n"] == 1:
                raise _ConnectError("Can't connect to MySQL server (110)", 2003)
            return _FakeConn()

        with patch("facturia_matching.infra.mysql_pool.connect_mysql", side_effect=fake_connect):
            with patch("facturia_matching.infra.mysql_pool.time.sleep"):
                conn = mysql_pool.checkout_mysql_connection()
                conn.close()

        self.assertEqual(calls["n"], 2)

    def test_failed_connect_cools_down_without_waiting_again(self):
        calls = {"n": 0}

        def fake_connect(**kwargs):
            calls["n"] += 1
            raise _ConnectError("Can't connect to MySQL server (110)", 2003)

        with patch("facturia_matching.infra.mysql_pool.connect_mysql", side_effect=fake_connect):
            with patch("facturia_matching.infra.mysql_pool.time.sleep"):
                with self.assertRaises(_ConnectError):
                    mysql_pool.checkout_mysql_connection()
                started = time.monotonic()
                with self.assertRaises(_ConnectError):
                    mysql_pool.checkout_mysql_connection()
                elapsed = time.monotonic() - started

        self.assertEqual(calls["n"], 2)
        self.assertLess(elapsed, 0.2)

    def test_auth_error_is_not_retried(self):
        calls = {"n": 0}

        def fake_connect(**kwargs):
            calls["n"] += 1
            raise _ConnectError("Access denied", 1045)

        with patch("facturia_matching.infra.mysql_pool.connect_mysql", side_effect=fake_connect):
            with self.assertRaises(_ConnectError):
                mysql_pool.checkout_mysql_connection()

        self.assertEqual(calls["n"], 1)

    def test_pooled_connection_is_used_during_cooldown(self):
        created = []

        def fake_connect(**kwargs):
            conn = _FakeConn()
            created.append(conn)
            return conn

        with patch("facturia_matching.infra.mysql_pool.connect_mysql", side_effect=fake_connect):
            held = mysql_pool.checkout_mysql_connection()
            held.close()
            mysql_pool._mark_failure(_ConnectError("Can't connect to MySQL server (110)", 2003))
            reused = mysql_pool.checkout_mysql_connection()
            self.assertIs(reused._conn, created[0])
            reused.close()

        self.assertEqual(len(created), 1)


class TestProcessLoadMysqlFailure(unittest.TestCase):
    def setUp(self):
        mysql_pool.reset_mysql_pool()

    def tearDown(self):
        mysql_pool.reset_mysql_pool()

    @patch("facturia_matching.persistence.back_check.get_mysql_table_columns", return_value=[])
    @patch("facturia_matching.persistence.back_check.get_mysql_connection")
    def test_connect_failure_becomes_503(self, mock_conn, _cols):
        mock_conn.side_effect = _ConnectError("Can't connect to MySQL server (110)", 2003)

        def load():
            return get_process(7, empresa=35)

        with self.assertRaises(HTTPException) as ctx:
            _handle_process_load_errors(load)
        self.assertEqual(ctx.exception.status_code, 503)
        self.assertIn("No se pudo conectar a MySQL", str(ctx.exception.detail))
        self.assertIsInstance(ctx.exception.__cause__, MySQLUnavailableError)

    @patch(
        "facturia_matching.persistence.back_check.get_mysql_table_columns",
        return_value=["id", "process_number", "company_id"],
    )
    @patch("facturia_matching.persistence.back_check.get_mysql_connection")
    def test_query_connect_failure_becomes_503(self, mock_conn, _cols):
        mock_conn.side_effect = _ConnectError("Can't connect to MySQL server (110)", 2003)

        with self.assertRaises(HTTPException) as ctx:
            _handle_process_load_errors(lambda: get_process(7, empresa=35))
        self.assertEqual(ctx.exception.status_code, 503)
        self.assertIn("Probá de nuevo", str(ctx.exception.detail))


if __name__ == "__main__":
    unittest.main()
