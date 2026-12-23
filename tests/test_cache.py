"""infra/cache.py: TTL, valor vencido y registro común."""

import importlib
import pkgutil
import unittest
from unittest.mock import patch

import facturia_matching
from facturia_matching.infra import cache


class TtlCacheTests(unittest.TestCase):
    def setUp(self):
        registry = patch.dict(cache._registry, clear=True)
        registry.start()
        self.addCleanup(registry.stop)
        clock = patch.object(cache.time, "monotonic", side_effect=lambda: self.now)
        self.now = 100.0
        clock.start()
        self.addCleanup(clock.stop)

    def test_expires_but_keeps_stale(self):
        c = cache.TtlCache("t", ttl=10)
        c.set("k", 1)
        self.now += 9
        self.assertEqual(c.get("k"), 1)
        self.now += 1
        self.assertIsNone(c.get("k"))
        self.assertEqual(c.get_stale("k"), 1)

    def test_ttl_per_call_and_no_ttl(self):
        c = cache.TtlCache("t")
        c.set("k", 1)
        self.now += 1e6
        self.assertEqual(c.get("k"), 1)
        self.assertIsNone(c.get("k", ttl=0))

    def test_discard(self):
        c = cache.TtlCache("t")
        c.set((1, 1), "a")
        c.set((2, 1), "b")
        c.discard(lambda k: k[0] == 1)
        self.assertIsNone(c.get((1, 1)))
        self.assertEqual(c.get((2, 1)), "b")

    def test_reset_all_and_unique_names(self):
        c = cache.TtlCache("t")
        c.set("k", 1)
        cache.reset_all_caches()
        self.assertIsNone(c.get("k"))
        with self.assertRaises(ValueError):
            cache.TtlCache("t")


class RegistryTests(unittest.TestCase):
    def test_app_caches_reset_without_arguments(self):
        for mod in pkgutil.walk_packages(facturia_matching.__path__, "facturia_matching."):
            if not mod.name.endswith("__main__"):
                importlib.import_module(mod.name)
        self.assertGreaterEqual(len(cache.registered_cache_names()), 20)
        cache.reset_all_caches()


if __name__ == "__main__":
    unittest.main()
