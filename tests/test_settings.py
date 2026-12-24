"""Configuración tipada (infra/settings.py) y sincronía con los .env*.example."""

import os
import re
import unittest
from pathlib import Path
from unittest.mock import patch

from facturia_matching.infra import settings

ROOT = Path(__file__).resolve().parents[1]
_READ_RE = re.compile(
    r"""(?:env_strip|_flag|_number|getenv|environ\.get)\(\s*["']([A-Z][A-Z0-9_]+)["']"""
)
# Las define la plataforma o son alias legados; no van en los ejemplos.
_NOT_DOCUMENTED = {"PORT", "URL_SUDATA", "DB_SUDATA", "USERNAME_SUDATA", "API_KEY_SUDATA", "PASSWORD_SUDATA"}


def _env(**values):
    return patch.dict(os.environ, values, clear=True)


class SettingsTests(unittest.TestCase):
    def test_defaults(self):
        with _env():
            mcp = settings.mcp_settings()
            self.assertFalse(mcp.http)
            self.assertEqual((mcp.transport, mcp.host, mcp.port, mcp.path), ("stdio", "0.0.0.0", 8081, "/mcp"))
            self.assertEqual(settings.miguitas_settings().timeout, 30.0)
            self.assertEqual(settings.holistor_settings().tipo_asiento, "HIVC")
            self.assertEqual(settings.padron_settings().tax_source_profile, "default")
            self.assertEqual(settings.check_settings(), [])

    def test_ai_needs_api_key(self):
        with _env(FACTURIA_UOM_AI_ENABLED="1", FACTURIA_CONCEPT_AI_ENABLED="1"):
            ai = settings.ai_settings()
            self.assertFalse(ai.uom_enabled or ai.concept_enabled or ai.miguitas_category_enabled)
        with _env(DEEPSEEK_API_KEY="k"):
            ai = settings.ai_settings()
            self.assertFalse(ai.uom_enabled or ai.concept_enabled)
            self.assertTrue(ai.miguitas_category_enabled)

    def test_concept_model_falls_back_to_uom_model(self):
        with _env(FACTURIA_UOM_AI_MODEL="m1"):
            self.assertEqual(settings.ai_settings().concept_model, "m1")

    def test_public_base_wins_over_legacy_alias(self):
        with _env(PUBLIC_BASE_URL="https://a/", FACTURIA_MCP_PUBLIC_URL="https://b"):
            self.assertEqual(settings.mcp_settings().public_bases, ("https://a", "https://b"))

    def test_bearer_off(self):
        with _env(FACTURIA_MCP_BEARER="off"):
            self.assertEqual(settings.mcp_settings().bearer, "")

    def test_port_falls_back_to_platform_port(self):
        with _env(PORT="9000"):
            self.assertEqual(settings.mcp_settings().port, 9000)

    def test_bad_number_uses_default_and_is_reported(self):
        with _env(MIGUITAS_TIMEOUT="treinta"):
            self.assertEqual(settings.miguitas_settings().timeout, 30.0)
            self.assertEqual(len(settings.check_settings()), 1)

    def test_secrets_not_in_repr_or_issues(self):
        with _env(MIGUITAS_PASSWORD="hunter2", FACTURIA_MCP_SECRET="hunter2", DEEPSEEK_API_KEY="hunter2"):
            shown = [settings.miguitas_settings(), settings.mcp_settings(), settings.ai_settings()]
            self.assertNotIn("hunter2", repr(shown) + repr(settings.check_settings()))


class EnvExampleTests(unittest.TestCase):
    def test_every_variable_is_documented(self):
        read = set()
        for path in (ROOT / "src").rglob("*.py"):
            read.update(_READ_RE.findall(path.read_text(encoding="utf-8")))
        documented = set()
        for path in ROOT.glob(".env*.example"):
            documented.update(re.findall(r"[A-Z][A-Z0-9_]+", path.read_text(encoding="utf-8")))
        self.assertEqual(sorted(read - documented - _NOT_DOCUMENTED), [])


if __name__ == "__main__":
    unittest.main()
