"""Matching de proveedor Odoo: CUIT gana y no se cruza con otro CUIT."""

import unittest
from unittest.mock import patch

from facturia_matching.odoo.catalog import (
    ensure_catalog_partners_for_cuits,
    merge_partners_into_catalog,
)
from facturia_matching.odoo.catalog_resolve import (
    build_partner_cuit_to_id,
    partner_vat_conflicts_with_cuit,
    resolve_partner_id,
)


DEMO = {
    "id": 28509,
    "name": "Proveedor Demo Limpieza S.R.L.",
    "vat": "30123456781",
}
MADRID = {
    "id": 27365,
    "name": "LA MADRID S.R.L.",
    "vat": "30710552602",
}


class TestResolvePartnerCuit(unittest.TestCase):
    def test_cuit_hit_even_if_rank_zero_partner_is_listed(self):
        proveedores = [MADRID, DEMO]
        cuit_map = build_partner_cuit_to_id(proveedores)
        pid, score = resolve_partner_id(
            "PROVEEDOR DEMO LIMPIEZA S.R.L.",
            "30-12345678-1",
            proveedores,
            cuit_map,
        )
        self.assertEqual(pid, "28509")
        self.assertEqual(score, 100.0)

    def test_fuzzy_does_not_assign_other_cuit_when_invoice_cuit_misses_catalog(self):
        proveedores = [MADRID]
        cuit_map = build_partner_cuit_to_id(proveedores)
        pid, _score = resolve_partner_id(
            "PROVEEDOR DEMO LIMPIEZA S.R.L.",
            "30123456781",
            proveedores,
            cuit_map,
        )
        self.assertEqual(pid, "")

    def test_fuzzy_name_still_works_without_invoice_cuit(self):
        proveedores = [MADRID]
        pid, score = resolve_partner_id(
            "LA MADRID SRL",
            "",
            proveedores,
            {},
        )
        self.assertEqual(pid, "27365")
        self.assertGreaterEqual(score, 72.0)

    def test_vat_conflict_helper(self):
        self.assertTrue(
            partner_vat_conflicts_with_cuit("27365", "30123456781", [MADRID, DEMO])
        )
        self.assertFalse(
            partner_vat_conflicts_with_cuit("28509", "30123456781", [MADRID, DEMO])
        )


class TestEnsureCatalogCuits(unittest.TestCase):
    def test_merge_adds_live_partner_and_cuit_map(self):
        catalog = {
            "proveedores": [dict(MADRID)],
            "partner_cuit_to_id": {"30710552602": 27365},
            "proveedores_cuit_map": {"27365": "30710552602"},
            "maps": {},
        }
        merge_partners_into_catalog(catalog, [DEMO])
        ids = {str(p["id"]) for p in catalog["proveedores"]}
        self.assertEqual(ids, {"27365", "28509"})
        self.assertEqual(catalog["partner_cuit_to_id"]["30123456781"], 28509)

    @patch("facturia_matching.odoo.catalog.find_partner_by_cuit", return_value=DEMO)
    def test_ensure_looks_up_missing_invoice_cuit(self, _mock_find):
        catalog = {
            "proveedores": [dict(MADRID)],
            "partner_cuit_to_id": {"30710552602": 27365},
            "proveedores_cuit_map": {"27365": "30710552602"},
            "maps": {},
        }
        ensure_catalog_partners_for_cuits(catalog, ["30123456781"])
        pid, score = resolve_partner_id(
            "PROVEEDOR DEMO LIMPIEZA S.R.L.",
            "30123456781",
            catalog["proveedores"],
            catalog["partner_cuit_to_id"],
        )
        self.assertEqual(pid, "28509")
        self.assertEqual(score, 100.0)


if __name__ == "__main__":
    unittest.main()
