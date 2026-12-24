"""Formato de números FacturIA → Holistor / preview MCP."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from facturia_matching.domain.number_format import (
    DEFAULT_NUMBER_FORMAT,
    format_amount,
    format_money,
    normalize_number_format,
    parse_display_amount,
)
from facturia_matching.padron.holistor.asientos_export import apply_preview_number_format
from facturia_matching.persistence.number_format_settings import (
    clear_number_format_cache,
    load_company_number_format,
)


class TestNumberFormat(unittest.TestCase):
    def test_normalize_defaults_and_rejects_equal_separators(self):
        self.assertEqual(normalize_number_format(None), DEFAULT_NUMBER_FORMAT)
        self.assertEqual(
            normalize_number_format({"decimal": ",", "thousands": ","}),
            {"decimal": ",", "thousands": ""},
        )
        self.assertEqual(
            normalize_number_format({"decimal": "x", "thousands": "."}),
            {"decimal": ".", "thousands": ""},
        )

    def test_format_amount_company_separators(self):
        self.assertEqual(format_amount("1234567.89", {"decimal": ".", "thousands": ""}), "1234567.89")
        self.assertEqual(format_amount("1234567.89", {"decimal": ".", "thousands": ","}), "1,234,567.89")
        self.assertEqual(format_amount("1234567.89", {"decimal": ",", "thousands": "."}), "1.234.567,89")
        self.assertEqual(format_amount("1234567.89", {"decimal": ",", "thousands": " "}), "1 234 567,89")
        self.assertEqual(format_money("1.210,00", {"decimal": ".", "thousands": ","}), "1,210.00")

    def test_parse_display_amount_accepts_both_conventions(self):
        self.assertEqual(str(parse_display_amount("1.234.567,89")), "1234567.89")
        self.assertEqual(str(parse_display_amount("1,234,567.89")), "1234567.89")
        self.assertEqual(str(parse_display_amount("1234567.89")), "1234567.89")

    def test_apply_preview_number_format_rewrites_lines_and_totals(self):
        payload = apply_preview_number_format(
            {
                "lines": [{"Debe": "1.210,00", "Haber": ""}],
                "totals": {"debe": "1.210,00", "haber": "1.210,00", "diferencia": "0,00"},
            },
            {"decimal": ".", "thousands": ","},
        )
        self.assertEqual(payload["lines"][0]["Debe"], "1,210.00")
        self.assertEqual(payload["totals"]["debe"], "1,210.00")
        self.assertEqual(payload["number_format"], {"decimal": ".", "thousands": ","})


class TestNumberFormatSettings(unittest.TestCase):
    def setUp(self):
        clear_number_format_cache()

    def tearDown(self):
        clear_number_format_cache()

    def test_reads_settings_table(self):
        cur = MagicMock()
        cur.fetchall.return_value = [
            {"key": "number_decimal_sep", "value": ","},
            {"key": "number_thousands_sep", "value": "."},
        ]
        conn = MagicMock()
        conn.cursor.return_value = cur
        with patch(
            "facturia_matching.persistence.number_format_settings.get_mysql_connection",
            return_value=conn,
        ):
            fmt = load_company_number_format(7)
        self.assertEqual(fmt, {"decimal": ",", "thousands": "."})
        sql = cur.execute.call_args[0][0]
        self.assertIn("settings", sql)
        self.assertEqual(cur.execute.call_args[0][1][0], 7)

    def test_missing_rows_use_facturia_default(self):
        cur = MagicMock()
        cur.fetchall.return_value = []
        conn = MagicMock()
        conn.cursor.return_value = cur
        with patch(
            "facturia_matching.persistence.number_format_settings.get_mysql_connection",
            return_value=conn,
        ):
            fmt = load_company_number_format(37)
        self.assertEqual(fmt, DEFAULT_NUMBER_FORMAT)

    def test_mysql_error_falls_back_to_default(self):
        with patch(
            "facturia_matching.persistence.number_format_settings.get_mysql_connection",
            side_effect=RuntimeError("mysql down"),
        ):
            fmt = load_company_number_format(1)
        self.assertEqual(fmt, DEFAULT_NUMBER_FORMAT)
