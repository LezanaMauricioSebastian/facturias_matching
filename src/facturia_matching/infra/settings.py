"""Configuración tipada por área, leída de variables de entorno.

Cada ``*_settings()`` arma un dataclass inmutable en el momento de la llamada: es
barato y respeta cambios de entorno (tests, ``.env`` cargado por ``infra.config``).
Un número inválido cae a su default; ``check_settings()`` lo informa al arrancar.

Quedan afuera a propósito: conexiones y padrón (``infra.config``, constantes de
proceso) y credenciales Odoo por tenant (``odoo.env``, dependen del perfil).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from facturia_matching.infra.env import env_strip

_TRUE = ("1", "true", "yes", "on")
_FALSE = ("0", "false", "no", "off")
_BEARER_OFF = ("off", "none", "0", "false")

DEEPSEEK_DEFAULT_BASE_URL = "https://api.deepseek.com"
DEEPSEEK_DEFAULT_MODEL = "deepseek-flash"
DEFAULT_GCS_BUCKET = "facturias-sudata"
DEFAULT_HOLISTOR_PLAN_CACHE_TTL = 300.0
DEFAULT_PADRON_TAX_LIMIT = 50000

# Variables numéricas de este módulo y su default (también las valida check_settings).
_NUMBERS: Dict[str, float] = {
    "MIGUITAS_TIMEOUT": 30.0,
    "MIGUITAS_CATALOG_TTL": 300.0,
    "HOLISTOR_PLAN_CACHE_TTL": DEFAULT_HOLISTOR_PLAN_CACHE_TTL,
    "PADRON_TAX_LIMIT": DEFAULT_PADRON_TAX_LIMIT,
    "FACTURIA_MCP_PORT": 8081,
}


def _flag(name: str, default: bool = False) -> bool:
    raw = env_strip(name).lower()
    if default:
        return raw not in _FALSE
    return raw in _TRUE


def _number(name: str) -> float:
    try:
        return float(env_strip(name) or _NUMBERS[name])
    except ValueError:
        return float(_NUMBERS[name])


@dataclass(frozen=True)
class McpSettings:
    http: bool
    oauth: bool
    transport: str
    host: str
    port: int
    path: str
    matching_url: str
    public_bases: Tuple[str, ...]
    secret: str = field(repr=False)
    oauth_secret: str = field(repr=False)
    bearer: str = field(repr=False)


def mcp_settings() -> McpSettings:
    bearer = env_strip("FACTURIA_MCP_BEARER")
    bases: List[str] = []
    # PUBLIC_BASE_URL gana sobre el alias legado.
    for name in ("PUBLIC_BASE_URL", "FACTURIA_MCP_PUBLIC_URL"):
        base = env_strip(name).rstrip("/")
        if base and base not in bases:
            bases.append(base)
    port = env_strip("FACTURIA_MCP_PORT") or env_strip("PORT")
    secret = env_strip("FACTURIA_MCP_SECRET")
    return McpSettings(
        http=_flag("FACTURIA_MCP_HTTP"),
        oauth=_flag("FACTURIA_MCP_OAUTH"),
        transport=env_strip("FACTURIA_MCP_TRANSPORT").lower() or "stdio",
        host=env_strip("FACTURIA_MCP_HOST") or "0.0.0.0",
        port=int(port) if port.isdigit() else int(_NUMBERS["FACTURIA_MCP_PORT"]),
        path=env_strip("FACTURIA_MCP_PATH") or "/mcp",
        matching_url=env_strip("FACTURIA_MATCHING_URL").rstrip("/"),
        public_bases=tuple(bases),
        secret=secret,
        oauth_secret=env_strip("FACTURIA_MCP_OAUTH_SECRET") or secret,
        bearer="" if bearer.lower() in _BEARER_OFF else bearer,
    )


@dataclass(frozen=True)
class FirebaseSettings:
    """Vacío = usar el cliente web por defecto; ``off`` en cualquiera apaga el botón."""

    api_key: str
    auth_domain: str
    project_id: str
    app_id: str


def firebase_settings() -> FirebaseSettings:
    return FirebaseSettings(
        api_key=env_strip("FACTURIA_FIREBASE_API_KEY"),
        auth_domain=env_strip("FACTURIA_FIREBASE_AUTH_DOMAIN"),
        project_id=env_strip("FACTURIA_FIREBASE_PROJECT_ID"),
        app_id=env_strip("FACTURIA_FIREBASE_APP_ID"),
    )


@dataclass(frozen=True)
class FacturiaSettings:
    base_url: str
    erp_webhook_url: str
    file_url_template: str
    gcs_bucket: str
    api_token: str = field(repr=False)
    api_cookie: str = field(repr=False)


def facturia_settings() -> FacturiaSettings:
    return FacturiaSettings(
        base_url=env_strip("FACTURIA_BASE_URL").rstrip("/"),
        erp_webhook_url=env_strip("FACTURIA_ERP_WEBHOOK_URL"),
        file_url_template=env_strip("FACTURIA_FILE_URL_TEMPLATE"),
        gcs_bucket=env_strip("FACTURIA_GCS_BUCKET") or DEFAULT_GCS_BUCKET,
        api_token=env_strip("FACTURIA_API_TOKEN"),
        api_cookie=env_strip("FACTURIA_API_COOKIE"),
    )


@dataclass(frozen=True)
class AiSettings:
    """DeepSeek y los flags que lo usan. Sin API key, todo queda apagado."""

    base_url: str
    uom_enabled: bool
    uom_model: str
    concept_enabled: bool
    concept_model: str
    miguitas_category_enabled: bool
    miguitas_category_model: str
    api_key: str = field(repr=False)


def ai_settings() -> AiSettings:
    key = env_strip("DEEPSEEK_API_KEY")
    uom_model = env_strip("FACTURIA_UOM_AI_MODEL") or DEEPSEEK_DEFAULT_MODEL
    return AiSettings(
        base_url=(env_strip("DEEPSEEK_BASE_URL") or DEEPSEEK_DEFAULT_BASE_URL).rstrip("/"),
        uom_enabled=bool(key) and _flag("FACTURIA_UOM_AI_ENABLED"),
        uom_model=uom_model,
        concept_enabled=bool(key) and _flag("FACTURIA_CONCEPT_AI_ENABLED"),
        concept_model=env_strip("FACTURIA_CONCEPT_AI_MODEL") or uom_model,
        miguitas_category_enabled=bool(key) and _flag("MIGUITAS_CATEGORY_AI_ENABLED", default=True),
        miguitas_category_model=env_strip("DEEPSEEK_MODEL") or DEEPSEEK_DEFAULT_MODEL,
        api_key=key,
    )


@dataclass(frozen=True)
class MiguitasSettings:
    base_url: str
    email: str
    empresas: str
    timeout: float
    catalog_ttl: float
    password: str = field(repr=False)


def miguitas_settings() -> MiguitasSettings:
    return MiguitasSettings(
        base_url=env_strip("MIGUITAS_BASE_URL"),
        email=env_strip("MIGUITAS_EMAIL"),
        empresas=env_strip("MIGUITAS_EMPRESAS"),
        timeout=_number("MIGUITAS_TIMEOUT"),
        catalog_ttl=_number("MIGUITAS_CATALOG_TTL"),
        password=env_strip("MIGUITAS_PASSWORD"),
    )


@dataclass(frozen=True)
class HolistorSettings:
    proveedores_cuenta: str
    iva_cuenta: str
    mercaderia_cuenta: str
    tipo_asiento: str
    plan_dir: str
    plan_exclude: Tuple[str, ...]
    plan_skip_remote: bool
    plan_cache_ttl: float


def holistor_settings() -> HolistorSettings:
    exclude = (part.strip() for part in env_strip("HOLISTOR_PLAN_EXCLUDE").split(","))
    return HolistorSettings(
        proveedores_cuenta=env_strip("HOLISTOR_PROVEEDORES_CUENTA"),
        iva_cuenta=env_strip("HOLISTOR_IVA_CUENTA"),
        mercaderia_cuenta=env_strip("HOLISTOR_MERCADERIA_CUENTA"),
        tipo_asiento=env_strip("HOLISTOR_TIPO_ASIENTO") or "HIVC",
        plan_dir=env_strip("HOLISTOR_PLAN_DIR"),
        plan_exclude=tuple(part for part in exclude if part),
        plan_skip_remote=_flag("HOLISTOR_PLAN_SKIP_DRIVE") or _flag("HOLISTOR_PLAN_SKIP_SHEETS"),
        plan_cache_ttl=max(0.0, _number("HOLISTOR_PLAN_CACHE_TTL")),
    )


@dataclass(frozen=True)
class PadronSettings:
    tax_source_profile: str
    tax_limit: int


def padron_settings() -> PadronSettings:
    profile = env_strip("PADRON_TAX_SOURCE_PROFILE").lower()
    return PadronSettings(
        tax_source_profile=profile if profile in ("aliare", "default", "sudata") else "default",
        tax_limit=int(_number("PADRON_TAX_LIMIT")),
    )


def _bad_number(name: str) -> Optional[str]:
    raw = env_strip(name)
    try:
        float(raw or 0)
    except ValueError:
        return f"{name} no es un número: se usa {_NUMBERS[name]:g}"
    return None


def check_settings() -> List[str]:
    """Problemas de configuración, sin valores secretos. No corta el arranque."""
    issues = [msg for msg in map(_bad_number, _NUMBERS) if msg]
    mcp = mcp_settings()
    if mcp.http and mcp.oauth and not mcp.oauth_secret:
        issues.append("FACTURIA_MCP_OAUTH=1 sin FACTURIA_MCP_SECRET: se firma con un secreto inseguro")
    mig = miguitas_settings()
    if bool(mig.email) != bool(mig.password):
        issues.append("MIGUITAS_EMAIL y MIGUITAS_PASSWORD van juntas: falta una")
    if env_strip("PADRON_TAX_SOURCE_PROFILE").lower() not in ("", padron_settings().tax_source_profile):
        issues.append("PADRON_TAX_SOURCE_PROFILE desconocido: se usa default")
    return issues
