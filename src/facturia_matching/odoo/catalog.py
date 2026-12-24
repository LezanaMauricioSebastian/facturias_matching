"""
Catálogos Odoo para dropdowns de la UI (con caché en memoria).
"""

import contextvars
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Tuple


from facturia_matching.infra.cache import registered_cache
from facturia_matching.infra.config import ODOO_CATALOG_CACHE_TTL
from facturia_matching.odoo.api import (
    get_odoo_document_types,
    get_odoo_uid_from_config,
    is_odoo_config_ready,
    odoo_available_fields,
    odoo_search_read,
    probe_odoo_db_exists,
)
from facturia_matching.odoo.document_types_i18n import prepare_document_types_for_ui
from facturia_matching.odoo.env import current_odoo_profile, get_odoo_main_config, supports_rubro_field

logger = logging.getLogger(__name__)

from facturia_matching.odoo.catalog_resolve import (
    build_name_to_id_map,
    _digits_only,
    _catalog_id_value,
    build_doc_type_label_map,
    build_partner_cuit_to_id,
    resolve_partner_id,  # noqa: F401 (re-export)
    partner_vat_conflicts_with_cuit,  # noqa: F401 (re-export)
    find_partner_by_cuit,
    resolve_id_fuzzy,  # noqa: F401 (re-export)
    build_account_maps,
    resolve_account_id,  # noqa: F401 (re-export)
    resolve_doc_type_id,  # noqa: F401 (re-export)
    search_partners_by_query,  # noqa: F401 (re-export)
    search_products_by_query,  # noqa: F401 (re-export)
    search_accounts_by_query,  # noqa: F401 (re-export)
)


DOC_TYPE_LABELS = ("FACTURAS A", "FACTURAS B", "FACTURAS C", "OC-X")

# Rubros a usar si Odoo no tiene el modelo x_rubros.
RubroFallback = Callable[[], List[Dict[str, Any]]]

_cache_by_profile: Dict[str, Dict[str, Any]] = {}
# Single-flight: bootstrap ∥ proceso no deben cold-fetch el mismo perfil a la vez.
_fetch_locks_guard = threading.Lock()
_fetch_locks_by_profile: Dict[str, threading.Lock] = {}
# Stale-while-revalidate: un refresh en background por perfil a la vez.
_bg_refresh_guard = threading.Lock()
_bg_refresh_inflight: Dict[str, bool] = {}


def _catalog_fetch_lock(profile: str) -> threading.Lock:
    with _fetch_locks_guard:
        lock = _fetch_locks_by_profile.get(profile)
        if lock is None:
            lock = threading.Lock()
            _fetch_locks_by_profile[profile] = lock
        return lock


def _schedule_catalog_background_refresh(
    profile: str, config: Dict[str, Any], rubro_fallback: RubroFallback
) -> None:
    """Tras TTL: devolver cache stale y refrescar sin bloquear el request."""
    with _bg_refresh_guard:
        if _bg_refresh_inflight.get(profile):
            return
        _bg_refresh_inflight[profile] = True

    ctx = contextvars.copy_context()

    def _worker() -> None:
        try:
            with _catalog_fetch_lock(profile):
                try:
                    raw = _fetch_catalog_raw(config, profile, rubro_fallback)
                except Exception as e:
                    logger.warning(
                        "Refresh background catálogo Odoo (%s) falló: %s", profile, e
                    )
                    return
                catalog = _build_catalog_from_raw(raw)
                cache = _cache_by_profile.setdefault(profile, {"ts": 0.0, "data": None})
                cache["ts"] = time.time()
                cache["data"] = catalog
                logger.info("Catálogo Odoo refresheado en background (profile=%s)", profile)
        finally:
            with _bg_refresh_guard:
                _bg_refresh_inflight[profile] = False

    threading.Thread(
        target=lambda: ctx.run(_worker),
        name=f"odoo-catalog-refresh-{profile}",
        daemon=True,
    ).start()


def _partner_catalog_domain(profile: str) -> List[Any]:
    """Aliare: todos los contactos.

    Otros perfiles: proveedores (`supplier_rank > 0`) **y** contactos con CUIT.
    En Odoo un proveedor de factura puede quedar con `supplier_rank = 0` hasta
    la primera compra; si el catálogo lo omite, el matching no ve su CUIT y el
    fuzzy puede asignar otra empresa.
    """
    if profile == "aliare":
        return []
    return ["|", ("supplier_rank", ">", 0), ("vat", "!=", False)]


_PARTNER_FETCH_PAGE = 5000
_PARTNER_FETCH_MAX = 100_000


def _search_partners_paginated(
    config: Dict[str, Any],
    domain: List[Any],
    *,
    page_size: int = _PARTNER_FETCH_PAGE,
    max_rows: int = _PARTNER_FETCH_MAX,
) -> List[Dict[str, Any]]:
    """
    Trae res.partner en páginas por id (no offset).

    Varios Odoo/proxies topean ~20k con offset; Central Ticket tenía exactamente
    20k contactos en el combobox y proveedores nuevos no aparecían.
    """
    out: List[Dict[str, Any]] = []
    last_id = 0
    while len(out) < max_rows:
        page_domain = list(domain or []) + [("id", ">", last_id)]
        batch = odoo_search_read(
            "res.partner",
            page_domain,
            ["id", "name", "vat"],
            limit=page_size,
            order="id",
            config=config,
        )
        if not batch:
            break
        out.extend(batch)
        last_id = max(int(r["id"]) for r in batch if r.get("id") is not None)
        if len(batch) < page_size:
            break
    if len(out) >= max_rows:
        logger.warning(
            "Catálogo partners truncado en %s filas (domain=%s)", max_rows, domain
        )
    else:
        logger.info("Catálogo partners: %s filas (domain=%s)", len(out), domain)
    return out


def _merge_partners_by_id(*groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_id: Dict[Any, Dict[str, Any]] = {}
    for group in groups:
        for row in group or []:
            pid = row.get("id")
            if pid is None:
                continue
            by_id[pid] = row
    return list(by_id.values())


def _fetch_partners_for_catalog(config: Dict[str, Any], profile: str) -> List[Dict[str, Any]]:
    domain = _partner_catalog_domain(profile)
    partners = _search_partners_paginated(config, domain)
    if not partners and domain:
        partners = _search_partners_paginated(config, [])
    # Aliare: domain vacío = todos los contactos. El pass extra de suppliers solo
    # aporta si el listado general se truncó (tope) o hay reglas de acceso raras.
    if profile == "aliare" and len(partners) >= _PARTNER_FETCH_MAX:
        suppliers = _search_partners_paginated(config, [("supplier_rank", ">", 0)])
        partners = _merge_partners_by_id(partners, suppliers)
    return partners or []


def _fetch_rubros_for_catalog(
    config: Dict[str, Any], rubro_fallback: RubroFallback
) -> List[Dict[str, Any]]:
    rubros: List[Dict[str, Any]] = []
    if not supports_rubro_field():
        return rubros
    for model, domain, flds in (
        ("x_rubros", [("x_active", "=", True)], ["id", "x_name"]),
        ("x_rubros", [], ["id", "x_name"]),
        ("x.rubros", [], ["id", "x_name"]),
    ):
        try:
            rows = odoo_search_read(model, domain, flds, limit=500, order="x_name", config=config)
            if rows:
                return [
                    {"id": r["id"], "name": r.get("x_name") or r.get("name")}
                    for r in rows
                    if r.get("id")
                ]
        except Exception:
            continue
    try:
        rows = odoo_search_read("x_rubros", [], ["id", "x_name"], limit=500, config=config)
        rubros = [{"id": r["id"], "name": r.get("x_name")} for r in rows if r.get("id")]
    except Exception:
        pass
    if not rubros:
        try:
            rubros = rubro_fallback()
        except Exception:
            rubros = []
        if rubros:
            logger.info(
                "Rubros: usando padrón Postgres (%d); instalá facturia_x_rubros en Odoo para IDs reales.",
                len(rubros),
            )
    return rubros


def _fetch_catalog_raw(
    config: Dict[str, Any], profile: str, rubro_fallback: RubroFallback
) -> Dict[str, List[Dict[str, Any]]]:
    # Paralelizar RPCs independientes. Un ContextVar Context no se puede
    # ctx.run() en paralelo desde varios threads (RuntimeError: already entered);
    # copiar el contexto *por* submit.
    def _submit(pool: ThreadPoolExecutor, fn, *args):
        return pool.submit(contextvars.copy_context().run, fn, *args)

    def _journals() -> List[Dict[str, Any]]:
        return odoo_search_read(
            "account.journal",
            [("active", "=", True)],
            ["id", "name"],
            limit=500,
            order="name",
            config=config,
        )

    def _accounts() -> List[Dict[str, Any]]:
        return odoo_search_read(
            "account.account",
            [],
            ["id", "name", "code"],
            limit=5000,
            order="name",
            config=config,
        )

    def _products() -> List[Dict[str, Any]]:
        return odoo_search_read(
            "product.product",
            [("active", "=", True)],
            odoo_available_fields(
                "product.product",
                ["id", "name", "default_code", "uom_id", "uom_po_id"],
                config,
            ),
            limit=20000,
            order="name",
            config=config,
        )

    def _doc_types() -> List[Dict[str, Any]]:
        return prepare_document_types_for_ui(get_odoo_document_types(config))

    with ThreadPoolExecutor(max_workers=6) as pool:
        fut_journals = _submit(pool, _journals)
        fut_partners = _submit(pool, _fetch_partners_for_catalog, config, profile)
        fut_accounts = _submit(pool, _accounts)
        fut_products = _submit(pool, _products)
        fut_docs = _submit(pool, _doc_types)
        # Rubros: retries de modelo; en paralelo con el resto pero un solo worker.
        fut_rubros = _submit(pool, _fetch_rubros_for_catalog, config, rubro_fallback)

        journals = fut_journals.result()
        partners = fut_partners.result()
        accounts = fut_accounts.result()
        products = fut_products.result()
        doc_types = fut_docs.result()
        rubros = fut_rubros.result()

    def _clean(items: List[Dict], extra: Optional[str] = None) -> List[Dict[str, Any]]:
        out = []
        seen = set()
        for r in items:
            iid = r.get("id")
            if iid is None:
                continue
            name = (r.get("name") or r.get(extra or "") or "").strip()
            if not name:
                continue
            norm_id = _catalog_id_value(iid)
            key = (str(norm_id), name)
            if key in seen:
                continue
            seen.add(key)
            row: Dict[str, Any] = {"id": norm_id, "name": name}
            if r.get("code"):
                row["code"] = str(r.get("code")).strip()
            if r.get("vat"):
                row["vat"] = str(r.get("vat")).strip()
            out.append(row)
        return sorted(out, key=lambda x: x["name"].upper())

    def _clean_products(items: List[Dict]) -> List[Dict[str, Any]]:
        out = []
        seen = set()
        for r in items:
            iid = r.get("id")
            if iid is None:
                continue
            name = (r.get("name") or "").strip()
            if not name:
                continue
            code = (r.get("default_code") or "").strip()
            key = (int(iid), name, code)
            if key in seen:
                continue
            seen.add(key)
            row: Dict[str, Any] = {"id": int(iid), "name": name}
            if code:
                row["code"] = code
            uom = r.get("uom_id") or []
            uom_po = r.get("uom_po_id") or []
            if isinstance(uom, (list, tuple)) and uom:
                row["uom_id"] = int(uom[0])
            if isinstance(uom_po, (list, tuple)) and uom_po:
                row["uom_po_id"] = int(uom_po[0])
            out.append(row)
        return sorted(out, key=lambda x: (x.get("code") or x["name"]).upper())

    return {
        "journals": _clean(journals),
        "document_types": _clean(doc_types),
        "proveedores": _clean(partners, "name"),
        "cuentas": _clean(accounts),
        "rubros": _clean(rubros),
        "productos": _clean_products(products),
    }


def merge_partners_into_catalog(
    catalog: Optional[Dict[str, Any]],
    partners: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Suma contactos live al catálogo en memoria (labels, CUIT, matching)."""
    if not catalog or not partners:
        return catalog
    existing = {
        str(p.get("id"))
        for p in (catalog.get("proveedores") or [])
        if p.get("id") is not None
    }
    provs = list(catalog.get("proveedores") or [])
    added = False
    for raw in partners:
        if not isinstance(raw, dict) or raw.get("id") is None:
            continue
        pid = str(raw.get("id"))
        if pid in existing:
            continue
        name = str(raw.get("name") or "").strip()
        if not name:
            continue
        row: Dict[str, Any] = {"id": _catalog_id_value(raw.get("id")), "name": name}
        vat = str(raw.get("vat") or "").strip()
        if vat:
            row["vat"] = vat
        provs.append(row)
        existing.add(pid)
        added = True
    if not added:
        return catalog
    provs.sort(key=lambda x: str(x.get("name") or "").upper())
    catalog["proveedores"] = provs
    catalog["partner_cuit_to_id"] = build_partner_cuit_to_id(provs)
    cuit_map: Dict[str, str] = {}
    for p in provs:
        vat = str(p.get("vat") or "").strip()
        if vat:
            cuit_map[str(p["id"])] = vat
    catalog["proveedores_cuit_map"] = cuit_map
    maps = catalog.setdefault("maps", {})
    maps["proveedores"] = build_name_to_id_map(provs)
    return catalog


def ensure_catalog_partners_for_cuits(
    catalog: Optional[Dict[str, Any]],
    cuits: List[Any],
) -> Optional[Dict[str, Any]]:
    """Si un CUIT de factura no está en el catálogo, lo busca live en Odoo."""
    if not catalog:
        return catalog
    cuit_map = catalog.get("partner_cuit_to_id") or {}
    missing: List[str] = []
    seen = set()
    for raw in cuits or []:
        digits = _digits_only(raw)
        if not digits or digits in cuit_map or digits in seen:
            continue
        seen.add(digits)
        missing.append(digits)
    found: List[Dict[str, Any]] = []
    for digits in missing:
        hit = find_partner_by_cuit(digits)
        if hit:
            found.append(hit)
    return merge_partners_into_catalog(catalog, found)


def _build_catalog_from_raw(raw: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Any]:
    proveedores_cuit_map: Dict[str, str] = {}
    for p in raw.get("proveedores") or []:
        pid = str(p["id"])
        vat = (p.get("vat") or "").strip()
        if vat:
            proveedores_cuit_map[pid] = vat

    doc_types = raw.get("document_types") or []
    doc_type_label_map = build_doc_type_label_map(doc_types)
    partner_cuit_to_id = build_partner_cuit_to_id(raw.get("proveedores") or [])

    return {
        **raw,
        "maps": {
            "journals": build_name_to_id_map(raw.get("journals") or []),
            "document_types": build_name_to_id_map(doc_types),
            "document_type_labels": doc_type_label_map,
            "proveedores": build_name_to_id_map(raw.get("proveedores") or []),
            "cuentas": build_name_to_id_map(raw.get("cuentas") or []),
            "accounts": build_account_maps(raw.get("cuentas") or []),
            "rubros": build_name_to_id_map(raw.get("rubros") or []),
            "productos": build_name_to_id_map(raw.get("productos") or []),
        },
        "partner_cuit_to_id": partner_cuit_to_id,
        "proveedores_cuit_map": proveedores_cuit_map,
        "facturas_c_type_ids": [
            str(doc_type_label_map["FACTURAS C"])
            for _ in [0]
            if "FACTURAS C" in doc_type_label_map
        ],
    }


def get_catalog(
    force: bool = False,
    profile: Optional[str] = None,
    *,
    rubro_fallback: RubroFallback,
) -> Tuple[Optional[Dict[str, Any]], bool]:
    """
    Retorna (catalog, from_odoo). El resto de la app usa ``core.catalog.get_catalog``.
    catalog incluye listas + mapas name->id + proveedores_cuit_map por partner id.

    Cache en memoria (TTL). Fast-path **sin RPC a Odoo** si el cache está fresco
    (incluye ``force=True``): evita colgar el 2º GET /api/proceso cuando un refresh
    previo satura XML-RPC (regresión 262 tras 269).

    Cache expirado → stale-while-revalidate (sirve ya + refresh background).
    Sin cache → probe + fetch síncrono (single-flight).

    ``force`` ya no dispara refetch ni refresh si el TTL sigue vigente; partners
    nuevos se cubren con búsqueda live. ``force`` se mantiene por compat de callers.
    """
    _ = force  # no bypass del TTL; ver docstring
    profile = profile or current_odoo_profile()
    config = get_odoo_main_config(profile)
    if not is_odoo_config_ready(config):
        return None, False

    cache = _cache_by_profile.setdefault(profile, {"ts": 0.0, "data": None})
    now = time.time()
    cached = cache.get("data")
    age = now - float(cache.get("ts") or 0)

    # Warm: cero RPC (ni probe). Crítico bajo carga Odoo / refresh en curso.
    if cached is not None and age < ODOO_CATALOG_CACHE_TTL:
        return cached, True

    # Stale: servir ya; refresh sin bloquear (uid local, sin probe).
    if cached is not None:
        if get_odoo_uid_from_config(config) is not None:
            _schedule_catalog_background_refresh(profile, config, rubro_fallback)
        return cached, True

    if get_odoo_uid_from_config(config) is None:
        logger.warning(
            "Odoo configurado pero no hay uid (ODOO_USER_ID numérico o ODOO_USER + ODOO_PASSWORD)"
        )
        return None, False

    # Cold start: probe + single-flight síncrono.
    db_exists, _, _ = probe_odoo_db_exists(config)
    if db_exists is False:
        logger.warning(
            "Odoo db %r no existe en %s; catálogo desde Postgres",
            config.get("db"),
            config.get("base_url"),
        )
        return None, False

    with _catalog_fetch_lock(profile):
        now = time.time()
        cached = cache.get("data")
        age = now - float(cache.get("ts") or 0)
        if cached is not None:
            # Otro thread llenó el cache mientras esperábamos el lock.
            if age >= ODOO_CATALOG_CACHE_TTL:
                _schedule_catalog_background_refresh(profile, config, rubro_fallback)
            return cached, True

        try:
            raw = _fetch_catalog_raw(config, profile, rubro_fallback)
        except Exception as e:
            logger.warning("No se pudo cargar catálogo Odoo: %s", e)
            return None, False

        catalog = _build_catalog_from_raw(raw)
        cache["ts"] = time.time()
        cache["data"] = catalog
        return catalog, True


@registered_cache("odoo.catalog")
def invalidate_catalog_cache() -> None:
    for entry in _cache_by_profile.values():
        entry["ts"] = 0.0
        entry["data"] = None
    with _bg_refresh_guard:
        _bg_refresh_inflight.clear()
