"""Rubros del catálogo: Odoo primero; si no tiene el modelo, el padrón Postgres."""

import unittest
from unittest.mock import patch

from facturia_matching.core import catalog as core_catalog
from facturia_matching.odoo import catalog as odoo_catalog
from facturia_matching.padron.fiscal.postgres import padron_rubro_options

PADRON = [{"rubro": " bebidas "}, {"rubro": "Alimentos"}, {"rubro": "ALIMENTOS"}, {"rubro": None}]
OPTIONS = [{"id": "ALIMENTOS", "name": "ALIMENTOS"}, {"id": "BEBIDAS", "name": "BEBIDAS"}]


class CatalogRubrosTests(unittest.TestCase):
    def test_padron_options_are_unique_sorted_and_uppercase(self):
        with patch("facturia_matching.padron.fiscal.postgres.get_padron_cached", return_value=PADRON):
            self.assertEqual(padron_rubro_options(), OPTIONS)

    def test_fallback_only_when_odoo_has_none(self):
        with patch.object(odoo_catalog, "odoo_search_read", side_effect=RuntimeError("sin modelo")):
            self.assertEqual(odoo_catalog._fetch_rubros_for_catalog({}, lambda: OPTIONS), OPTIONS)
        with patch.object(odoo_catalog, "odoo_search_read", return_value=[{"id": 7, "x_name": "Varios"}]):
            rubros = odoo_catalog._fetch_rubros_for_catalog({}, lambda: self.fail("no hacía falta"))
        self.assertEqual(rubros, [{"id": 7, "name": "Varios"}])

    def test_core_catalog_always_passes_the_padron(self):
        with patch.object(odoo_catalog, "get_catalog", return_value=({}, True)) as get:
            core_catalog.get_catalog(force=True)
        get.assert_called_once_with(True, None, rubro_fallback=padron_rubro_options)


if __name__ == "__main__":
    unittest.main()
