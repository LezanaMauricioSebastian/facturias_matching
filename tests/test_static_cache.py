"""Los estáticos se revalidan por ETag: nunca viejos, sin volver a bajarlos."""

import unittest

from fastapi.testclient import TestClient

from facturia_matching.main import app


class StaticCacheTests(unittest.TestCase):
    def test_revalidates_and_returns_304(self):
        client = TestClient(app)
        for path in ("/js/main.js", "/css/styles.css", "/static/miguitas.html"):
            with self.subTest(path=path):
                first = client.get(path)
                self.assertEqual(first.status_code, 200)
                self.assertEqual(first.headers["cache-control"], "no-cache")
                again = client.get(path, headers={"If-None-Match": first.headers["etag"]})
                self.assertEqual(again.status_code, 304)
                self.assertEqual(again.headers["cache-control"], "no-cache")

    def test_index_is_revalidated(self):
        resp = TestClient(app).get("/")
        self.assertEqual(resp.headers["cache-control"], "no-cache")
        self.assertIn('src="/js/main.js"', resp.text)


if __name__ == "__main__":
    unittest.main()
