"""FacturIA staging abre el panel de producción: se redirige a odoo-dev."""

import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from facturia_matching.api.staging_redirect import STAGING_UI_BASE
from facturia_matching.main import app

STAGING = "https://facturia-staging.sudata.co/"
QUERY = "empresa=11&proceso=2&import_id=26&token=a%2Bb%3D&embed=1"


class StagingRedirectTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app, follow_redirects=False)

    def get(self, path, referer=STAGING, staging=False, method="GET"):
        headers = {"referer": referer} if referer else {}
        with patch("facturia_matching.api.staging_redirect.is_dev_ui", return_value=staging):
            return self.client.request(method, path, headers=headers)

    def test_staging_pages_go_to_odoo_dev_with_same_query(self):
        for path in ("/", "/static/miguitas.html", "/static/padron_excel.html"):
            with self.subTest(path=path):
                res = self.get(f"{path}?{QUERY}")
                self.assertEqual(res.status_code, 307)
                self.assertEqual(res.headers["location"], f"{STAGING_UI_BASE}{path}?{QUERY}")
                self.assertEqual(res.headers["cache-control"], "no-store")

    def test_everyone_else_stays(self):
        for referer in (
            None,
            "https://facturia.sudata.co/",
            "http://localhost:8082/",
            "https://facturia-staging.sudata.co.example.com/",
            "https://example.com/?u=facturia-staging.sudata.co",
            "http://[roto",
        ):
            with self.subTest(referer=referer):
                self.assertEqual(self.get(f"/static/miguitas.html?{QUERY}", referer).status_code, 200)

    def test_odoo_dev_does_not_loop(self):
        self.assertEqual(self.get("/", staging=True).status_code, 200)

    def test_api_and_assets_are_not_redirected(self):
        self.assertEqual(self.get("/js/main.js").status_code, 200)
        self.assertEqual(self.get("/api/metadata").status_code, 200)
        self.assertNotEqual(self.get("/", method="POST").status_code, 307)


if __name__ == "__main__":
    unittest.main()
