"""Una empresa de Miguitas sin Odoo propio no debe caer al Odoo por defecto."""

from __future__ import annotations

import unittest
from unittest import mock

from fastapi import HTTPException

from facturia_matching.api.profile import _with_odoo_profile

_CREDS = "facturia_matching.miguitas.access.fetch_company_odoo_credential_map"


@mock.patch.dict("os.environ", {"MIGUITAS_EMPRESAS": "41", "EMPRESA_ODOO_PROFILE_MAP": "1=default"})
class MiguitasOdooBlockTest(unittest.TestCase):
    def test_miguitas_company_is_rejected(self):
        fn = mock.Mock()
        with mock.patch(_CREDS, return_value=None), self.assertRaises(HTTPException) as ctx:
            _with_odoo_profile(None, fn, empresa="41")
        self.assertEqual(ctx.exception.status_code, 403)
        fn.assert_not_called()

    def test_miguitas_company_with_own_odoo_passes(self):
        with mock.patch(_CREDS, return_value={"ODOO_BASE_URL": "https://example.test"}):
            self.assertEqual(_with_odoo_profile(None, lambda: "ok", empresa="41"), "ok")

    def test_other_companies_are_not_affected(self):
        with mock.patch(_CREDS, return_value=None):
            for empresa in ("1", "99", None):
                self.assertEqual(_with_odoo_profile(None, lambda: "ok", empresa=empresa), "ok")


if __name__ == "__main__":
    unittest.main()
