"""Resolución de variables Odoo según perfil (default/Dinner, aliare, sudata)."""

import logging
import xmlrpc.client
from contextvars import ContextVar
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests

from facturia_matching.infra.cache import registered_cache
from facturia_matching.infra.env import env_strip as _env_strip
from facturia_matching.odoo.request_context import (
    get_request_empresa,
    get_request_odoo_profile,
)
from facturia_matching.persistence.conversion_template import ConversionTemplate

logger = logging.getLogger(__name__)

FACTURIA_ODOO_PROFILE = _env_strip("FACTURIA_ODOO_PROFILE").lower()


def _normalize_odoo_profile(raw: Optional[Any]) -> str:
    p = str(raw or "").strip().lower()
    if p in ("aliare", "default", "sudata"):
        return p
    return ""


def is_odoo_cloud_flag(raw: Optional[Any]) -> bool:
    """True si odoo_cloud=1 / true / yes (query o body)."""
    p = str(raw or "").strip().lower()
    return p in ("1", "true", "yes", "on")


def resolve_odoo_profile(odoo_profile: Optional[Any] = None) -> str:
    """
    odoo_profile=sudata → tenant Odoo Cloud Sudata.
    odoo_profile=aliare → tenant Aliare.
    odoo_profile=default u omitido → Dinner (salvo FACTURIA_ODOO_PROFILE en deploy).
    """
    if odoo_profile is None:
        odoo_profile = get_request_odoo_profile()
    explicit = _normalize_odoo_profile(odoo_profile)
    if explicit == "sudata":
        return "sudata"
    if explicit == "aliare":
        return "aliare"
    if explicit == "default":
        return "default"
    if FACTURIA_ODOO_PROFILE == "sudata":
        return "sudata"
    if FACTURIA_ODOO_PROFILE == "aliare":
        return "aliare"
    return "default"


def is_odoo_aliare_profile(odoo_profile: Optional[Any] = None) -> bool:
    return resolve_odoo_profile(odoo_profile) == "aliare"


def supports_rubro_field(odoo_profile: Optional[Any] = None) -> bool:
    """x_rubros / x_studio_category es custom de Dinner; otros tenants no lo usan."""
    return resolve_odoo_profile(odoo_profile) == "default"


def is_odoo_sudata_profile(odoo_profile: Optional[Any] = None) -> bool:
    return resolve_odoo_profile(odoo_profile) == "sudata"


def uses_odoo_padron_first(odoo_profile: Optional[Any] = None) -> bool:
    """Padrón: Odoo histórico antes que Postgres (Aliare y Sudata)."""
    profile = resolve_odoo_profile(odoo_profile)
    return profile in ("aliare", "sudata")


def current_odoo_profile(odoo_profile: Optional[Any] = None) -> str:
    return resolve_odoo_profile(odoo_profile)


def _odoo_db_from_url(base_url: str) -> str:
    raw = (base_url or "").strip().rstrip("/")
    if not raw:
        return ""
    if "://" not in raw:
        raw = f"https://{raw}"
    host = (urlparse(raw).hostname or "").strip()
    return host


def list_odoo_databases_web(base_url: str) -> Optional[List[str]]:
    """Fallback HTTP (Odoo.sh expone /web/database/list cuando xmlrpc db.list está denegado)."""
    base = (base_url or "").rstrip("/")
    if not base:
        return None
    try:
        resp = requests.get(f"{base}/web/database/list", timeout=20)
        resp.raise_for_status()
        data = resp.json()
        result = data.get("result")
        if isinstance(result, list):
            names = [str(x).strip() for x in result if x]
            return names or None
    except Exception as e:
        logger.debug("web/database/list falló en %s: %s", base, e)
    return None


def list_odoo_databases(base_url: str) -> Optional[List[str]]:
    base = (base_url or "").rstrip("/")
    if not base:
        return None
    try:
        dbsvc = xmlrpc.client.ServerProxy(f"{base}/xmlrpc/2/db", allow_none=True)
        rows = dbsvc.list()
        if rows:
            return list(rows)
    except Exception as e:
        logger.debug("db.list() falló en %s: %s", base, e)
    return list_odoo_databases_web(base)


def _odoo_db_exists(base_url: str, db_name: str) -> Optional[bool]:
    base = (base_url or "").rstrip("/")
    db_name = (db_name or "").strip()
    if not base or not db_name:
        return None
    try:
        dbsvc = xmlrpc.client.ServerProxy(f"{base}/xmlrpc/2/db", allow_none=True)
        try:
            return bool(dbsvc.db_exist(db_name))
        except Exception:
            return bool(dbsvc.exists(db_name))
    except Exception as e:
        logger.debug("db_exist(%s) falló en %s: %s", db_name, base, e)
        return None


def resolve_odoo_db_name(
    base_url: str,
    configured: str,
    *,
    login: str = "",
    password: str = "",
) -> str:
    """
    Nombre explícito (si existe), única base en db.list()/web/database/list,
    auth contra candidatos, o hostname si db_exist / authenticate confirman.
    """
    base = (base_url or "").rstrip("/")
    if not base:
        return ""

    explicit = (configured or "").strip()
    if explicit:
        exists = _odoo_db_exists(base, explicit)
        if exists is not False:
            return explicit
        logger.warning(
            "ODOO_DB=%r no existe en %s; se intenta resolver solo con credenciales",
            explicit,
            base,
        )

    dbs: List[str] = list_odoo_databases(base) or []
    if len(dbs) == 1:
        return dbs[0]
    if dbs and login and password:
        for db in dbs:
            if _odoo_auth_ok(base, db, login, password):
                return db

    host_db = _odoo_db_from_url(base)
    if host_db:
        if _odoo_db_exists(base, host_db) is True:
            return host_db
        if login and password and _odoo_auth_ok(base, host_db, login, password):
            return host_db
    return ""


def _odoo_auth_ok(base_url: str, db_name: str, login: str, password: str) -> bool:
    base = (base_url or "").rstrip("/")
    db_name = (db_name or "").strip()
    login = (login or "").strip()
    if not (base and db_name and login and password):
        return False
    try:
        common = xmlrpc.client.ServerProxy(f"{base}/xmlrpc/2/common", allow_none=True)
        uid = common.authenticate(db_name, login, password, {})
        if uid:
            return True
        uid = common.login(db_name, login, password)
        return bool(uid)
    except Exception as e:
        logger.debug("authenticate(%s) falló en %s: %s", db_name, base, e)
        return False


# template_id en process_conversions: una conversión guardada por proceso y perfil Odoo.
ODOO_TEMPLATE_ID_DEFAULT = 99
ODOO_TEMPLATE_ID_ALIARE = 100
ODOO_TEMPLATE_ID_SUDATA = 101


def get_conversion_template_id(odoo_profile: Optional[Any] = None) -> int:
    profile = resolve_odoo_profile(odoo_profile)
    if profile == "aliare":
        return ODOO_TEMPLATE_ID_ALIARE
    if profile == "sudata":
        return ODOO_TEMPLATE_ID_SUDATA
    return ODOO_TEMPLATE_ID_DEFAULT


_CONVERSION_TEMPLATE_NAMES = {
    ODOO_TEMPLATE_ID_DEFAULT: "Odoo",
    ODOO_TEMPLATE_ID_ALIARE: "Odoo Aliare",
    ODOO_TEMPLATE_ID_SUDATA: "Odoo Cloud Sudata",
}


def conversion_template(odoo_profile: Optional[Any] = None) -> ConversionTemplate:
    """Plantilla con la que se guarda la conversión del perfil (sin argumento: el del request)."""
    profile = resolve_odoo_profile(odoo_profile)
    template_id = get_conversion_template_id(profile)
    return ConversionTemplate(
        id=template_id,
        name=_CONVERSION_TEMPLATE_NAMES[template_id],
        odoo_profile=profile,
    )


def _parse_odoo_uid(raw: str) -> Optional[int]:
    s = (raw or "").strip()
    if not s or "@" in s:
        return None
    try:
        return int(s)
    except ValueError:
        return None


def _aliare_login() -> str:
    login = _env_strip("ODOO_USER_ALIARE")
    if login:
        return login
    raw = _env_strip("ODOO_USER_ID_ALIARE")
    if "@" in raw:
        return raw
    return ""


def _aliare_endpoint() -> str:
    """JSON-RPC path; ignorar si copiaron la URL XML-RPC /xmlrpc/2/common por error."""
    ep = _env_strip("ODOO_ENDPOINT_ALIARE") or _env_strip("ODOO_ENDPOINT", "/jsonrpc")
    if "xmlrpc" in ep.lower():
        return "jsonrpc"
    return (ep.lstrip("/") or "jsonrpc")


def _aliare_secret() -> Tuple[str, str]:
    api = _env_strip("ODOO_API_KEY_ALIARE")
    if api:
        return api, "ODOO_API_KEY_ALIARE"
    pwd = _env_strip("ODOO_PASSWORD_ALIARE")
    if pwd:
        return pwd, "ODOO_PASSWORD_ALIARE"
    return "", "none"


def _sudata_base_url() -> str:
    return (_env_strip("ODOO_BASE_URL_SUDATA") or _env_strip("URL_SUDATA")).rstrip("/")


def _sudata_db() -> str:
    return _env_strip("ODOO_DB_SUDATA") or _env_strip("DB_SUDATA")


def _sudata_login() -> str:
    login = _env_strip("ODOO_USER_SUDATA") or _env_strip("USERNAME_SUDATA")
    if login:
        return login
    raw = _env_strip("ODOO_USER_ID_SUDATA")
    if "@" in raw:
        return raw
    return ""


def _sudata_endpoint() -> str:
    ep = _env_strip("ODOO_ENDPOINT_SUDATA") or _env_strip("ODOO_ENDPOINT", "/jsonrpc")
    if "xmlrpc" in ep.lower():
        return "jsonrpc"
    return (ep.lstrip("/") or "jsonrpc")


def _sudata_secret() -> Tuple[str, str]:
    api = _env_strip("ODOO_API_KEY_SUDATA") or _env_strip("API_KEY_SUDATA")
    if api:
        return api, "ODOO_API_KEY_SUDATA"
    pwd = _env_strip("ODOO_PASSWORD_SUDATA") or _env_strip("PASSWORD_SUDATA")
    if pwd:
        return pwd, "ODOO_PASSWORD_SUDATA"
    return "", "none"


def _normalize_endpoint(raw: str) -> str:
    ep = (raw or "").strip() or "/jsonrpc"
    if "xmlrpc" in ep.lower():
        return "jsonrpc"
    return ep.lstrip("/") or "jsonrpc"


def _config_from_credential_map(kv: Dict[str, str], *, company_id: Any) -> Dict[str, Any]:
    """Arma el dict de config Odoo desde keys estilo ODOO_* de company_erp_credential_configs.

    `ODOO_DB` de MySQL se pasa a `resolve_odoo_db_name`: si existe en el host se usa;
    si está stale (típico Odoo.sh) se descarta y se deduce por list / auth / hostname.
    En hosts sin `db.list()` (p. ej. Aliare/CloudPepper) el valor de la tabla es necesario.
    """
    base_url = (kv.get("ODOO_BASE_URL") or "").rstrip("/")
    password = (kv.get("ODOO_PASSWORD") or kv.get("ODOO_API_KEY") or "").strip()
    uid_raw = (kv.get("ODOO_USER_ID") or "").strip()
    uid = _parse_odoo_uid(uid_raw)
    login = (kv.get("ODOO_USER") or "").strip()
    if not login and "@" in uid_raw:
        login = uid_raw
    endpoint = _normalize_endpoint(kv.get("ODOO_ENDPOINT") or "/jsonrpc")
    return {
        "base_url": base_url,
        "endpoint": endpoint,
        "db": resolve_odoo_db_name(
            base_url,
            (kv.get("ODOO_DB") or "").strip(),
            login=login,
            password=password,
        ),
        "uid": uid,
        "login": login,
        "password": password,
        "credential_source": "company_erp_credentials",
        "company_id": int(company_id) if str(company_id).strip().isdigit() else company_id,
    }


def _try_mysql_odoo_config(
    company_id: Any,
    profile: str,
) -> Optional[Dict[str, Any]]:
    """
    Preferir MySQL si hay credencial para la empresa y no choca con un perfil
    explícito distinto al mapeado (ej. empresa=1 Dinner + perfil=aliare → .env Aliare).
    """
    if company_id is None or str(company_id).strip() == "":
        return None

    from facturia_matching.odoo.empresa_profile import resolve_odoo_profile_from_empresa
    from facturia_matching.persistence.company_erp_credentials import (
        fetch_company_odoo_credential_map,
    )

    mapped = resolve_odoo_profile_from_empresa(company_id)
    if mapped is not None and mapped != profile:
        logger.debug(
            "Skip MySQL Odoo creds company_id=%s mapped=%s active_profile=%s",
            company_id,
            mapped,
            profile,
        )
        return None
    kv = fetch_company_odoo_credential_map(company_id)
    if not kv:
        return None
    cfg = _config_from_credential_map(kv, company_id=company_id)
    if not (cfg.get("base_url") and cfg.get("password") and (cfg.get("uid") is not None or cfg.get("login"))):
        logger.warning(
            "company_erp_credentials incompletas para company_id=%s (falta url/password/login)",
            company_id,
        )
        return None
    return cfg


def _build_dinner_config() -> Dict[str, Any]:
    uid_raw = _env_strip("ODOO_USER_ID")
    uid = _parse_odoo_uid(uid_raw)
    password = _env_strip("ODOO_PASSWORD") or _env_strip("ODOO_API_KEY")
    base_url = _env_strip("ODOO_BASE_URL", "https://dinner.odoo.com").rstrip("/")
    login = _env_strip("ODOO_USER")
    if not login and "@" in uid_raw:
        login = uid_raw
    return {
        "base_url": base_url,
        "endpoint": _normalize_endpoint(_env_strip("ODOO_ENDPOINT", "/jsonrpc")),
        "db": resolve_odoo_db_name(
            base_url,
            _env_strip("ODOO_DB"),
            login=login,
            password=password,
        ),
        "uid": uid,
        "login": login,
        "password": password,
        "credential_source": "env",
    }


def _build_aliare_config() -> Dict[str, Any]:
    secret, _ = _aliare_secret()
    uid = _parse_odoo_uid(_env_strip("ODOO_USER_ID_ALIARE"))
    base_url = _env_strip("ODOO_BASE_URL_ALIARE").rstrip("/")
    login = _aliare_login()
    return {
        "base_url": base_url,
        "endpoint": _aliare_endpoint(),
        "db": resolve_odoo_db_name(
            base_url,
            _env_strip("ODOO_DB_ALIARE"),
            login=login,
            password=secret,
        ),
        "uid": uid,
        "login": login,
        "password": secret,
        "credential_source": "env",
    }


def _build_sudata_config() -> Dict[str, Any]:
    secret, _ = _sudata_secret()
    uid = _parse_odoo_uid(_env_strip("ODOO_USER_ID_SUDATA"))
    base_url = _sudata_base_url()
    login = _sudata_login()
    return {
        "base_url": base_url,
        "endpoint": _sudata_endpoint(),
        "db": resolve_odoo_db_name(
            base_url,
            _sudata_db(),
            login=login,
            password=secret,
        ),
        "uid": uid,
        "login": login,
        "password": secret,
        "credential_source": "env",
    }


def build_odoo_main_config(
    profile: Optional[str] = None,
    company_id: Optional[Any] = None,
) -> Dict[str, Any]:
    profile = profile or resolve_odoo_profile()
    if company_id is None:
        company_id = get_request_empresa()
    mysql_cfg = _try_mysql_odoo_config(company_id, profile)
    if mysql_cfg:
        return mysql_cfg
    if profile == "aliare":
        return _build_aliare_config()
    if profile == "sudata":
        return _build_sudata_config()
    return _build_dinner_config()


@lru_cache(maxsize=32)
def _cached_odoo_main_config(profile: str, company_key: str) -> Dict[str, Any]:
    company_id: Optional[str] = company_key or None
    return build_odoo_main_config(profile, company_id=company_id)


registered_cache("odoo.main_config")(_cached_odoo_main_config.cache_clear)


def get_odoo_main_config(profile: str) -> Dict[str, Any]:
    empresa = get_request_empresa()
    company_key = str(empresa).strip() if empresa is not None else ""
    return _cached_odoo_main_config(profile, company_key)


def build_odoo_import_config(profile: Optional[str] = None) -> Dict[str, Any]:
    """Import de facturas: misma instancia Odoo que catálogos/health del perfil activo."""
    return dict(build_odoo_main_config(profile or resolve_odoo_profile()))


# Idioma RPC preferido: es_AR (l10n_ar) y, si no está instalado, es_419 (Sudata Cloud).
ODOO_LANG_CANDIDATES: Tuple[str, ...] = ("es_AR", "es_419")

_ACTIVE_LANG_CACHE: Dict[Tuple[str, str], str] = {}
_probing_odoo_lang: ContextVar[bool] = ContextVar("probing_odoo_lang", default=False)


@registered_cache("odoo.lang")
def clear_odoo_lang_cache() -> None:
    _ACTIVE_LANG_CACHE.clear()


def _env_odoo_lang(profile: str) -> str:
    """Idioma forzado por env (gana sobre la detección en el tenant)."""
    if profile == "sudata":
        return _env_strip("ODOO_LANG_SUDATA")
    if profile == "aliare":
        return _env_strip("ODOO_LANG_ALIARE") or _env_strip("ODOO_LANG")
    return _env_strip("ODOO_LANG")


def _default_odoo_lang(profile: str) -> str:
    """Idioma cuando no se pudo consultar el tenant (Sudata Cloud: sin lang)."""
    return "" if profile == "sudata" else "es_AR"


def _active_lang_codes(profile: str) -> Tuple[str, ...]:
    """Idiomas instalados en el tenant; `search_read` ya excluye los inactivos."""
    token = _probing_odoo_lang.set(True)
    try:
        from facturia_matching.odoo.api import (
            get_odoo_uid_from_config,
            is_odoo_config_ready,
            odoo_execute_kw_with_config,
        )

        cfg = build_odoo_main_config(profile)
        if not is_odoo_config_ready(cfg) or not get_odoo_uid_from_config(cfg):
            return ()
        rows = odoo_execute_kw_with_config(
            cfg,
            "res.lang",
            "search_read",
            [[]],
            {"fields": ["code"], "limit": 200},
        )
        return tuple(str(r.get("code") or "").strip() for r in rows or [] if r.get("code"))
    except Exception as e:
        logger.debug("res.lang no consultable en perfil %s: %s", profile, e)
        return ()
    finally:
        _probing_odoo_lang.reset(token)


def _installed_odoo_lang(profile: str) -> str:
    """Primer candidato de ODOO_LANG_CANDIDATES instalado en el tenant ('' si ninguno)."""
    if _probing_odoo_lang.get():
        return ""
    key = (profile, str(get_request_empresa() or ""))
    if key in _ACTIVE_LANG_CACHE:
        return _ACTIVE_LANG_CACHE[key]
    codes = _active_lang_codes(profile)
    if not codes:
        return ""
    chosen = next((c for c in ODOO_LANG_CANDIDATES if c in codes), "")
    _ACTIVE_LANG_CACHE[key] = chosen
    return chosen


def resolve_odoo_lang(profile: Optional[str] = None) -> str:
    """
    Idioma RPC (context.lang): env → primer idioma instalado (es_AR, luego es_419) → default.

    Pedir un idioma no instalado no falla pero devuelve los nombres fuente en inglés
    (`VAT 21%` en vez de `IVA 21%`), así que se elige entre los que el tenant tiene.
    Override: ODOO_LANG_SUDATA / ODOO_LANG_ALIARE / ODOO_LANG.
    """
    prof = resolve_odoo_profile(profile)
    return _env_odoo_lang(prof) or _installed_odoo_lang(prof) or _default_odoo_lang(prof)
