"""Catálogo account.tax e resolución de IVA. El padrón PG queda en taxes.py."""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

from rapidfuzz import fuzz, process as rf_process

def _normalize(s: Any) -> str:
    if s is None:
        return ""
    return " ".join(str(s).strip().split())


def _digits_only(s: str) -> str:
    return "".join(ch for ch in _normalize(s) if ch.isdigit())


IVA_TAX_IDS = frozenset({53, 55, 57, 61, 63})


IVA_TAX_ID_TO_PCT: Dict[int, str] = {
    63: "21",
    61: "10,5",
    65: "27",
    53: "IVA No Corresponde",
    55: "IVA No Gravado",
    57: "IVA Exento",
}


_LEGACY_DINNER_IVA_BY_RATE: Dict[float, int] = {
    21.0: 63,
    10.5: 61,
    27.0: 65,
}


_LEGACY_DINNER_SPECIAL_IVA: Dict[str, int] = {
    "IVA No Corresponde": 53,
    "IVA No Gravado": 55,
    "IVA Exento": 57,
}


_SPECIAL_IVA_LABELS: Dict[str, str] = {
    "IVA NO CORRESPONDE": "IVA No Corresponde",
    "IVA NO GRAVADO": "IVA No Gravado",
    "IVA EXENTO": "IVA Exento",
}


_CANONICAL_SPECIAL_IVA_LABELS = frozenset(_SPECIAL_IVA_LABELS.values())


_ATTACHABLE_ZERO_IVA_LABELS = frozenset(
    {"IVA Exento", "IVA No Gravado", "IVA No Corresponde"}
)


_SPECIAL_IVA_NAME_KEYS: Dict[str, Tuple[str, ...]] = {
    "IVA NO CORRESPONDE": (
        "IVA NO CORRESP",
        "IVA NO CORRESPONDE",
        "0% NA",
        "VAT NA",
        "NOT APPLICABLE",
    ),
    "IVA NO GRAVADO": (
        "IVA NO GRAV",
        "IVA NO GRAVADO",
        "0% NT",
        "VAT NT",
        "NOT TAXED",
        "UNTAXED",
    ),
    "IVA EXENTO": ("IVA EXEN", "IVA EXENTO", "0% EXEMPT", "VAT EXEMPT", "EXEMPT"),
}


_IVA_TAX_NAME_PREFIXES: Tuple[str, ...] = ("IVA ", "VAT ")


_TAX_NAME_BY_ID: Optional[Dict[int, str]] = None


_TAX_ID_BY_NAME: Optional[Dict[str, int]] = None


_PURCHASE_IVA_TAXES_CACHE: Optional[List[Dict[str, Any]]] = None


_IVA_TAX_IDS_CACHE: Optional[frozenset] = None


_PADRON_SOURCE_IVA_SEMANTICS_CACHE: Optional[Dict[int, str]] = None


_PADRON_SOURCE_TAX_NAMES_CACHE: Optional[Dict[int, str]] = None


def clear_odoo_tax_catalog_cache() -> None:
    """Invalida catálogo IVA/nombres Odoo (cambia por perfil tenant)."""
    global _TAX_NAME_BY_ID, _TAX_ID_BY_NAME, _PURCHASE_IVA_TAXES_CACHE, _IVA_TAX_IDS_CACHE
    global _PADRON_SOURCE_IVA_SEMANTICS_CACHE, _PADRON_SOURCE_TAX_NAMES_CACHE
    _TAX_NAME_BY_ID = None
    _TAX_ID_BY_NAME = None
    _PURCHASE_IVA_TAXES_CACHE = None
    _IVA_TAX_IDS_CACHE = None
    _PADRON_SOURCE_IVA_SEMANTICS_CACHE = None
    _PADRON_SOURCE_TAX_NAMES_CACHE = None
    try:
        from facturia_matching.odoo.request_context import reset_tax_cache_scope

        reset_tax_cache_scope()
    except Exception:
        pass


def _label_key(name: str) -> str:
    return _normalize(name).upper()


def _ascii_upper(s: str) -> str:
    repl = str.maketrans("ÁÉÍÓÚÜÑ", "AEIOUUN")
    return s.upper().translate(repl)


_IIBB_JURISDICTION_TO_ODOO_SUFFIX: Dict[str, str] = {
    "CABA": "CABA",
    "ARBA": "BA",
    "CATAMARCA": "CTS",
    "CORDOBA": "CBA",
    "CORRIENTES": "C",
    "ENTRE RIOS": "ER",
    "JUJUY": "J",
    "MENDOZA": "MZA",
    "LA RIOJA": "LR",
    "SALTA": "S",
    "SAN JUAN": "SJ",
    "SAN LUIS": "SL",
    "SANTA FE": "SF",
    "SANTIAGO DEL ESTERO": "SE",
    "TUCUMAN": "T",
    "CHACO": "CHO",
    "CHUBUT": "CHT",
    "FORMOSA": "F",
    "MISIONES": "MS",
    "NEUQUEN": "N",
    "LA PAMPA": "LP",
    "RIO NEGRO": "RN",
    "SANTA CRUZ": "SC",
    "TIERRA DEL FUEGO": "TAIS",
}


_UI_TAX_NAME_ALIASES: Dict[str, Tuple[str, ...]] = {
    "PERCEPCION GANANCIAS SUFRIDA": ("PERC GANANC", "PERCEPCION GANANCIAS", "PERC PROFITS"),
    "PERCEPCION GANANCIAS APLICADA": ("PERC GANANC", "PERCEPCION GANANCIAS", "PERC PROFITS"),
    "PERCEPCION IVA SUFRIDA": ("PERC IVA", "PERCEPCION IVA", "PERC VAT"),
    "PERCEPCION IVA APLICADA": ("PERC IVA", "PERCEPCION IVA", "PERC VAT"),
    "PERC IVA": ("PERC VAT",),
    "PERCEPCION IVA": ("PERC VAT",),
    "PERC GANANC": ("PERC PROFITS",),
    # Etiquetas guardadas cuando el catálogo llegaba en inglés (Sudata antes de es_419).
    "PERC VAT": ("PERC IVA", "PERCEPCION IVA"),
    "PERC PROFITS": ("PERC GANANC", "PERCEPCION GANANCIAS"),
    "OTHER TAXES": ("OTROS IMPUESTOS",),
    "IVA ADICIONAL 20%": ("IVA ADIC 20%", "IVA ADICIONAL 20%"),
    # Nombres EN sin traducción en Odoo Aliare → etiqueta ES en UI.
    "IMPUESTOS INTERNOS": ("INTERNAL TAXES",),
    "IMPUESTO INTERNO": ("INTERNAL TAXES", "IMPUESTOS INTERNOS"),
    "OTROS IMPUESTOS": ("OTHER TAXES",),
}

_ODOO_TAX_DISPLAY_ES: Dict[str, str] = {
    "INTERNAL TAXES": "Impuestos internos",
    "OTHER TAXES": "Otros impuestos",
}


def _extract_iibb_jurisdiction(label_key: str) -> Optional[str]:
    """Extrae jurisdicción de etiquetas UI o abreviadas (ej. IIBB CABA sufrida)."""
    key = _ascii_upper(label_key)
    patterns = (
        r"^PERCEPCION IIBB (.+?) (?:SUFRIDA|APLICADA)$",
        r"^IIBB (.+?) (?:SUFRIDA|APLICADA)$",
        r"^IIBB (.+)$",
    )
    for pattern in patterns:
        m = re.match(pattern, key)
        if m:
            juris = _ascii_upper(_normalize(m.group(1)))
            if juris:
                return juris
    return None


def _resolve_iibb_label_to_id(label: str, by_name: Dict[str, int]) -> Optional[int]:
    key = _label_key(label)
    if "IIBB" not in key:
        return None
    juris = _extract_iibb_jurisdiction(key)
    if not juris:
        return None
    suffix = _IIBB_JURISDICTION_TO_ODOO_SUFFIX.get(juris)
    if not suffix:
        return None
    odoo_key = _label_key(f"P. IIBB {suffix}")
    if odoo_key in by_name:
        return by_name[odoo_key]
    iibb_suffix = f"IIBB {suffix}"
    for tax_key, tid in by_name.items():
        if "IIBB" in tax_key and tax_key.endswith(iibb_suffix):
            return tid
    return None


def get_tax_id_by_name() -> Dict[str, int]:
    global _TAX_ID_BY_NAME
    if _TAX_ID_BY_NAME is not None:
        return _TAX_ID_BY_NAME
    out: Dict[str, int] = {}
    for tid, nm in get_tax_name_by_id().items():
        key = _label_key(nm)
        if key and key not in out:
            out[key] = int(tid)
    _TAX_ID_BY_NAME = out
    return out


def display_otros_impuesto_label(odoo_name: str) -> str:
    """Etiqueta UI para un account.tax purchase (traduce nombres EN sin i18n en Odoo)."""
    name = _normalize(odoo_name)
    if not name:
        return ""
    mapped = _ODOO_TAX_DISPLAY_ES.get(_ascii_upper(name))
    return mapped or name


def _alias_tax_id_for_label(key: str, by_name: Dict[str, int]) -> Optional[int]:
    ascii_key = _ascii_upper(key)
    for alias in _UI_TAX_NAME_ALIASES.get(ascii_key, ()):
        alias_key = _label_key(alias)
        if alias_key in by_name:
            return by_name[alias_key]
        ascii_alias = _ascii_upper(alias_key)
        for tax_key, tid in by_name.items():
            if _ascii_upper(tax_key) == ascii_alias:
                return tid
    return None


def resolve_tax_label_to_id(label: str, *, min_score: float = 96.0) -> Optional[int]:
    """
    Resuelve etiqueta UI (ej. Percepción IIBB CABA Sufrida) a account.tax id.
    Percepciones IIBB: match por jurisdicción contra nombres Odoo (ej. P. IIBB CABA).
    Otras percepciones: alias a nombres cortos de Odoo (Perc Gananc / Perc IVA) y fuzzy.
    """
    key = _label_key(label)
    if not key:
        return None
    by_name = get_tax_id_by_name()
    if key in by_name:
        return by_name[key]

    aliased = _alias_tax_id_for_label(key, by_name)
    if aliased is not None:
        return aliased

    if "IIBB" in key:
        return _resolve_iibb_label_to_id(label, by_name)

    if "PERCEPCI" in key:
        iibb_tid = _resolve_iibb_label_to_id(label, by_name)
        if iibb_tid is not None:
            return iibb_tid

    choices = list(by_name.keys())
    if not choices:
        return None
    best = rf_process.extractOne(key, choices, scorer=fuzz.WRatio)
    if not best or float(best[1]) < min_score:
        return None
    return by_name.get(best[0])


def _special_iva_label_from_name(name: Any) -> Optional[str]:
    """Nombre de account.tax → etiqueta canónica Exento / No Gravado / No Corresponde."""
    key = _ascii_upper(_normalize(name))
    if not key:
        return None
    for canon_key, human in _SPECIAL_IVA_LABELS.items():
        aliases = _SPECIAL_IVA_NAME_KEYS.get(canon_key, (canon_key,))
        if key == canon_key or key in aliases or any(alias in key for alias in aliases):
            return human
    return None


def _is_purchase_iva_tax_name(name: str) -> bool:
    key = _ascii_upper(_normalize(name))
    if not key:
        return False
    if _special_iva_label_from_name(key):
        return True
    return key.startswith(_IVA_TAX_NAME_PREFIXES)


def _iva_pct_to_float(iva_pct: str) -> Optional[float]:
    s = _normalize(iva_pct)
    if not s or s in _CANONICAL_SPECIAL_IVA_LABELS:
        return None
    digits = "".join(ch for ch in s if ch.isdigit() or ch in ".,")
    digits = digits.replace(",", ".").strip()
    if not digits:
        return None
    try:
        return float(digits)
    except ValueError:
        return None


def _format_iva_pct_from_amount(amount: float) -> str:
    rounded = round(amount, 4)
    if abs(rounded - round(rounded)) < 1e-9:
        return str(int(round(rounded)))
    text = f"{rounded:g}"
    return text.replace(".", ",")


def _rate_matches_iva_tax_name(name: str, rate: float) -> bool:
    key = _ascii_upper(_normalize(name))
    if not key.startswith(_IVA_TAX_NAME_PREFIXES):
        return False
    compact = re.sub(r"[^0-9.,]", "", key).replace(",", ".")
    if not compact:
        return False
    try:
        name_rate = float(compact)
    except ValueError:
        return False
    return abs(name_rate - rate) < 1e-6


def _padron_tax_source_profile() -> str:
    """Perfil Odoo del que vienen los tax id del padrón Postgres (default: Dinner)."""
    from facturia_matching.infra.env import env_strip

    p = env_strip("PADRON_TAX_SOURCE_PROFILE", "default").lower()
    if p in ("aliare", "default", "sudata"):
        return p
    return "default"


def _canonical_iva_label_from_tax(tax: Dict[str, Any]) -> Optional[str]:
    """Etiqueta iva_pct canónica (21, 10,5, IVA Exento, …) desde un account.tax Odoo."""
    amount = tax.get("amount")
    try:
        amount_f = float(amount) if amount is not None else 0.0
    except (TypeError, ValueError):
        amount_f = 0.0
    if amount_f > 0:
        return _format_iva_pct_from_amount(amount_f)

    return _special_iva_label_from_name(tax.get("name") or "")


def _parse_odoo_purchase_iva_rows(raw: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for r in raw or []:
        if not r.get("id"):
            continue
        name = _normalize(r.get("name"))
        if not _is_purchase_iva_tax_name(name):
            continue
        amount = r.get("amount")
        try:
            amount_f = float(amount) if amount is not None else 0.0
        except (TypeError, ValueError):
            amount_f = 0.0
        rows.append({"id": int(r["id"]), "name": name, "amount": amount_f})
    return rows


def _fetch_purchase_iva_taxes_for_profile(profile: str) -> List[Dict[str, Any]]:
    """IVA de compra de un perfil Odoo (sin depender del contexto del request)."""
    try:
        from facturia_matching.odoo.api import (
            get_odoo_uid_from_config,
            is_odoo_config_ready,
            odoo_search_read,
        )
        from facturia_matching.odoo.env import build_odoo_main_config

        cfg = build_odoo_main_config(profile)
        if not is_odoo_config_ready(cfg) or not get_odoo_uid_from_config(cfg):
            return []
        raw = odoo_search_read(
            "account.tax",
            [("type_tax_use", "=", "purchase")],
            ["id", "name", "amount"],
            limit=500,
            config=cfg,
        )
        return _parse_odoo_purchase_iva_rows(raw)
    except Exception:
        return []


def _build_iva_semantics_from_taxes(taxes: List[Dict[str, Any]]) -> Dict[int, str]:
    out: Dict[int, str] = {}
    for tax in taxes:
        label = _canonical_iva_label_from_tax(tax)
        if label and tax.get("id") is not None:
            out[int(tax["id"])] = label
    return out


def _padron_source_iva_semantics_by_id() -> Dict[int, str]:
    """
    tax_id del padrón Postgres → etiqueta iva_pct semántica.
    Se construye desde Odoo del perfil fuente (PADRON_TAX_SOURCE_PROFILE).
    """
    global _PADRON_SOURCE_IVA_SEMANTICS_CACHE
    if _PADRON_SOURCE_IVA_SEMANTICS_CACHE is not None:
        return _PADRON_SOURCE_IVA_SEMANTICS_CACHE

    taxes = _fetch_purchase_iva_taxes_for_profile(_padron_tax_source_profile())
    out = _build_iva_semantics_from_taxes(taxes)
    if not out:
        out = dict(IVA_TAX_ID_TO_PCT)
    _PADRON_SOURCE_IVA_SEMANTICS_CACHE = out
    return out


def _padron_source_tax_name_by_id() -> Dict[int, str]:
    """Nombres account.tax del perfil fuente del padrón (IVA + percepciones, etc.)."""
    global _PADRON_SOURCE_TAX_NAMES_CACHE
    if _PADRON_SOURCE_TAX_NAMES_CACHE is not None:
        return _PADRON_SOURCE_TAX_NAMES_CACHE

    out: Dict[int, str] = {}
    try:
        from facturia_matching.odoo.api import (
            get_odoo_uid_from_config,
            is_odoo_config_ready,
            odoo_search_read,
        )
        from facturia_matching.odoo.env import build_odoo_main_config

        cfg = build_odoo_main_config(_padron_tax_source_profile())
        if is_odoo_config_ready(cfg) and get_odoo_uid_from_config(cfg):
            rows = odoo_search_read(
                "account.tax",
                [("type_tax_use", "=", "purchase")],
                ["id", "name"],
                limit=500,
                config=cfg,
            )
            for r in rows or []:
                if r.get("id"):
                    out[int(r["id"])] = _normalize(r.get("name"))
    except Exception:
        pass

    _PADRON_SOURCE_TAX_NAMES_CACHE = out
    return out


def get_purchase_iva_taxes() -> List[Dict[str, Any]]:
    """Impuestos IVA de compra del tenant Odoo activo (id, name, amount)."""
    global _PURCHASE_IVA_TAXES_CACHE
    if _PURCHASE_IVA_TAXES_CACHE is not None:
        return _PURCHASE_IVA_TAXES_CACHE
    rows: List[Dict[str, Any]] = []
    try:
        from facturia_matching.odoo.api import get_odoo_uid, is_odoo_configured, odoo_search_read

        if is_odoo_configured() and get_odoo_uid():
            raw = odoo_search_read(
                "account.tax",
                [("type_tax_use", "=", "purchase")],
                ["id", "name", "amount"],
                limit=500,
            )
            rows = _parse_odoo_purchase_iva_rows(raw)
    except Exception:
        rows = []
    _PURCHASE_IVA_TAXES_CACHE = rows
    return rows


def get_iva_tax_ids() -> frozenset:
    """IDs IVA del tenant Odoo activo; fallback a ids históricos Dinner."""
    global _IVA_TAX_IDS_CACHE
    if _IVA_TAX_IDS_CACHE is not None:
        return _IVA_TAX_IDS_CACHE
    taxes = get_purchase_iva_taxes()
    if taxes:
        _IVA_TAX_IDS_CACHE = frozenset(t["id"] for t in taxes)
    else:
        _IVA_TAX_IDS_CACHE = IVA_TAX_IDS
    return _IVA_TAX_IDS_CACHE


def is_iva_tax_id(tax_id: int) -> bool:
    return int(tax_id) in get_iva_tax_ids()


def _legacy_dinner_fallback_allowed() -> bool:
    """Los ids fijos son de Dinner: en otro tenant el mismo id es otra alícuota."""
    from facturia_matching.odoo.env import current_odoo_profile

    return current_odoo_profile() == "default"


def _legacy_dinner_tax_id_for_rate(rate: float) -> Optional[int]:
    if not _legacy_dinner_fallback_allowed():
        return None
    for known_rate, tid in _LEGACY_DINNER_IVA_BY_RATE.items():
        if abs(known_rate - rate) < 1e-6:
            return tid
    return None


def _legacy_dinner_tax_id_for_special(label: str) -> Optional[int]:
    if not _legacy_dinner_fallback_allowed():
        return None
    return _LEGACY_DINNER_SPECIAL_IVA.get(_normalize(label))


def _resolve_special_iva_tax_id(label: str) -> Optional[int]:
    key = _ascii_upper(_normalize(label))
    if not key:
        return None
    taxes = get_purchase_iva_taxes()
    if taxes:
        aliases = _SPECIAL_IVA_NAME_KEYS.get(key, (key,))
        for tax in taxes:
            tax_key = _ascii_upper(tax.get("name") or "")
            if tax_key in aliases or any(alias in tax_key for alias in aliases):
                return int(tax["id"])
    return _legacy_dinner_tax_id_for_special(label)


def iva_pct_requires_line_tax(iva_pct: Any) -> bool:
    """True si la fila debe llevar account.tax IVA en Odoo (incl. Exento / No Gravado / No Corresponde)."""
    from facturia_matching.core.comprobante_tax import iva_pct_to_rate

    label = _normalize(iva_pct)
    if label in _ATTACHABLE_ZERO_IVA_LABELS:
        return True
    return iva_pct_to_rate(label) > 0


def resolve_iva_tax_id_for_pct(iva_pct: str) -> Optional[int]:
    """
    Resuelve iva_pct (21, 10,5, IVA Exento, …) al account.tax id del tenant Odoo activo.
    """
    label = _normalize(iva_pct)
    if not label:
        return None
    if label in _CANONICAL_SPECIAL_IVA_LABELS:
        return _resolve_special_iva_tax_id(label)

    rate = _iva_pct_to_float(label)
    if rate is None:
        return _resolve_special_iva_tax_id(label)

    taxes = get_purchase_iva_taxes()
    if taxes:
        for tax in taxes:
            amount = tax.get("amount")
            if amount is not None and float(amount) > 0 and abs(float(amount) - rate) < 1e-6:
                return int(tax["id"])
        for tax in taxes:
            if _rate_matches_iva_tax_name(tax.get("name") or "", rate):
                return int(tax["id"])

    return _legacy_dinner_tax_id_for_rate(rate)


def _remap_legacy_padron_iva_tax_id(tax_id: int) -> Optional[int]:
    """Remapea ids IVA del padrón Postgres al tenant Odoo activo vía semántica (alícuota/nombre)."""
    from facturia_matching.odoo.env import current_odoo_profile

    semantics = _padron_source_iva_semantics_by_id().get(int(tax_id))
    if semantics:
        remapped = resolve_iva_tax_id_for_pct(semantics)
        if remapped is not None:
            return remapped
    if current_odoo_profile() != "default":
        return None
    if is_iva_tax_id(tax_id):
        return int(tax_id)
    return None


def get_tax_name_by_id() -> Dict[int, str]:
    """Mapa id → nombre de account.tax del tenant (todos los type_tax_use)."""
    global _TAX_NAME_BY_ID
    if _TAX_NAME_BY_ID is not None:
        return _TAX_NAME_BY_ID
    iva_taxes = get_purchase_iva_taxes()
    if iva_taxes:
        _TAX_NAME_BY_ID = {int(t["id"]): t["name"] for t in iva_taxes}
        try:
            from facturia_matching.odoo.api import get_odoo_uid, is_odoo_configured, odoo_search_read

            if is_odoo_configured() and get_odoo_uid():
                rows = odoo_search_read(
                    "account.tax",
                    [],
                    ["id", "name"],
                    limit=2000,
                )
                for r in rows or []:
                    if r.get("id"):
                        _TAX_NAME_BY_ID[int(r["id"])] = _normalize(r.get("name"))
        except Exception:
            pass
        return _TAX_NAME_BY_ID or {}
    try:
        from facturia_matching.odoo.api import get_odoo_uid, is_odoo_configured, odoo_search_read

        if not is_odoo_configured() or not get_odoo_uid():
            _TAX_NAME_BY_ID = {}
            return _TAX_NAME_BY_ID
        rows = odoo_search_read(
            "account.tax",
            [],
            ["id", "name"],
            limit=2000,
        )
        _TAX_NAME_BY_ID = {int(r["id"]): _normalize(r.get("name")) for r in rows if r.get("id")}
    except Exception:
        _TAX_NAME_BY_ID = {}
    return _TAX_NAME_BY_ID or {}


def split_iva_and_other_tax_ids(tax_ids: List[int]) -> Tuple[List[int], List[int]]:
    iva_set = get_iva_tax_ids()
    iva = [i for i in tax_ids if i in iva_set]
    other = [i for i in tax_ids if i not in iva_set]
    return iva, other


def primary_iva_tax_id(iva_ids: List[int]) -> Optional[int]:
    """Primer impuesto IVA del padrón (para invoice_line_ids/tax_id/.id)."""
    if not iva_ids:
        return None
    preferred_21 = resolve_iva_tax_id_for_pct("21")
    if preferred_21 is not None and preferred_21 in iva_ids:
        return preferred_21
    remapped = [_remap_legacy_padron_iva_tax_id(tid) for tid in iva_ids]
    remapped_valid = [t for t in remapped if t is not None]
    if remapped_valid:
        return remapped_valid[0]
    return iva_ids[0]


def iva_pct_from_tax_id(tax_id: int) -> str:
    for tax in get_purchase_iva_taxes():
        if int(tax["id"]) != int(tax_id):
            continue
        amount = tax.get("amount")
        if amount is not None and float(amount) > 0:
            return _format_iva_pct_from_amount(float(amount))
        return _special_iva_label_from_name(tax.get("name")) or ""
    return _padron_source_iva_semantics_by_id().get(int(tax_id), "")

