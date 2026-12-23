"""Resolución fuzzy de catálogo y búsqueda live. Cache/fetch queda en catalog.py."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from rapidfuzz import fuzz, process as rf_process

from facturia_matching.odoo.api import (
    get_odoo_uid_from_config,
    is_odoo_config_ready,
    odoo_available_fields,
    odoo_search_read,
)
from facturia_matching.odoo.env import current_odoo_profile, get_odoo_main_config

def _normalize_label(s: Any) -> str:
    return " ".join(str(s or "").strip().split()).upper()


def build_name_to_id_map(items: List[Dict[str, Any]], name_key: str = "name") -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for it in items:
        iid = it.get("id")
        name = it.get(name_key) or it.get("name")
        if iid is None or not name:
            continue
        key = _normalize_label(name)
        if key and key not in out:
            out[key] = _catalog_id_value(iid)
    return out


def resolve_id_by_name(
    name: str,
    name_map: Dict[str, int],
    *,
    fallback_name: Optional[str] = None,
) -> str:
    """Devuelve id como string para CSV/UI, o vacío."""
    key = _normalize_label(name)
    if key and key in name_map:
        return str(name_map[key])
    if fallback_name:
        fb = _normalize_label(fallback_name)
        if fb in name_map:
            return str(name_map[fb])
    return ""


def _digits_only(s: str) -> str:
    return "".join(ch for ch in str(s or "") if ch.isdigit())


def _catalog_id_value(raw: Any) -> Any:
    """Id de catálogo: entero Odoo o string (p. ej. rubro del padrón sin modelo x_rubros)."""
    if isinstance(raw, int):
        return raw
    s = str(raw or "").strip()
    if s.isdigit():
        return int(s)
    return s


def _padron_rubro_options() -> List[Dict[str, Any]]:
    """Rubros del padrón Postgres cuando el tenant no tiene modelo x_rubros (p. ej. Aliare sin addon)."""
    try:
        from facturia_matching.padron.fiscal.postgres import get_padron_cached

        padron = get_padron_cached() or []
        names = sorted(
            {_normalize_label(r.get("rubro")) for r in padron if _normalize_label(r.get("rubro"))}
        )
        return [{"id": name, "name": name} for name in names]
    except Exception:
        return []


def _score_doc_type_candidate(name_u: str, code_u: str, letter: str) -> int:
    """
    Prioriza FACTURAS A/B/C clásicas (no FCE MiPyMEs, notas de crédito, tiques).
    Códigos AFIP habituales en Odoo: A=1, B=6, C=11.
    """
    label = f"FACTURAS {letter}"
    factura_singular = f"FACTURA {letter}"
    afip_code = {"A": "1", "B": "6", "C": "11"}.get(letter, "")

    if not name_u and not code_u:
        return 0

    # Excluir tipos que no son factura de compra estándar
    if any(
        tok in name_u
        for tok in (
            "NOTA DE CREDITO",
            "NOTA DE DEBITO",
            "NOTA DE CRÉDITO",
            "NOTA DE DÉBITO",
            "CREDIT NOTE",
            "DEBIT NOTE",
            "DEBIT MEMO",
            "TIQUE",
            "TICKET",
            "MIPYME",
            "SMB",
            "FCE",
            "CREDITO ELECTRONICA",
            "CRÉDITO ELECTRÓNICA",
            "ELECTRONIC CREDIT",
            "ELECTRONIC DEBIT",
        )
    ):
        return 0

    en_label = f"INVOICES {letter}"
    en_singular = f"INVOICE {letter}"
    if name_u == label or name_u == en_label:
        return 100
    if name_u == factura_singular or name_u == en_singular:
        return 95
    if afip_code and code_u == afip_code:
        return 90
    if label in name_u:
        return 80
    if factura_singular in name_u:
        return 75
    if name_u.endswith(f" {letter}") and "FACTURA" in name_u:
        return 40
    return 0


def build_doc_type_label_map(doc_types: List[Dict[str, Any]]) -> Dict[str, int]:
    """
    Mapea FACTURAS A/B/C y OC-X al id Odoo correcto.
    Evita tomar 'FACTURA DE CREDITO ELECTRONICA MiPyMEs (FCE) A' cuando existe 'FACTURAS A'.
    """
    out: Dict[str, int] = {}
    oc_x_id: Optional[int] = None
    best_score: Dict[str, int] = {}

    for d in doc_types or []:
        iid = d.get("id")
        if iid is None:
            continue
        iid = int(iid)
        name_u = _normalize_label(d.get("name"))
        code_u = _normalize_label(d.get("code"))
        if code_u in ("OC-X", "99") or name_u == "OC-X":
            oc_x_id = iid

        for letter in ("A", "B", "C"):
            label = f"FACTURAS {letter}"
            sc = _score_doc_type_candidate(name_u, code_u, letter)
            if sc > best_score.get(label, 0):
                best_score[label] = sc
                out[label] = iid

    for letter in ("A", "B", "C"):
        label = f"FACTURAS {letter}"
        if best_score.get(label, 0) <= 0 and label in out:
            del out[label]

    if oc_x_id is not None:
        out["OC-X"] = oc_x_id
    elif "FACTURAS C" in out:
        out.setdefault("OC-X", out["FACTURAS C"])

    return out


def build_partner_cuit_to_id(proveedores: List[Dict[str, Any]]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for p in proveedores or []:
        pid = p.get("id")
        vat = _digits_only(p.get("vat"))
        if pid is not None and vat and vat not in out:
            out[vat] = int(pid)
    return out


def partner_vat_conflicts_with_cuit(
    partner_id: Any,
    cuit: str,
    proveedores: List[Dict[str, Any]],
) -> bool:
    """True si la factura trae CUIT y el partner tiene otro CUIT distinto."""
    cuit_n = _digits_only(cuit)
    pid = str(partner_id or "").strip()
    if not cuit_n or not pid:
        return False
    for p in proveedores or []:
        if str(p.get("id") or "").strip() != pid:
            continue
        vat = _digits_only(p.get("vat"))
        return bool(vat and vat != cuit_n)
    return False


def resolve_partner_id(
    nombre: str,
    cuit: str,
    proveedores: List[Dict[str, Any]],
    partner_cuit_to_id: Dict[str, int],
    *,
    min_score: float = 72.0,
) -> Tuple[str, float]:
    """Resuelve partner_id en Odoo por CUIT y/o fuzzy sobre nombre.

    Si la factura trae CUIT, un fuzzy de nombre no puede asignar un partner
    con otro CUIT (p. ej. Demo Limpieza → LA MADRID cuando el catálogo está
    incompleto).
    """
    cuit_n = _digits_only(cuit)
    if cuit_n and cuit_n in partner_cuit_to_id:
        return str(partner_cuit_to_id[cuit_n]), 100.0

    nombre_n = _normalize_label(nombre)
    if not nombre_n or not proveedores:
        return "", 0.0

    choices: List[str] = []
    id_by_name: Dict[str, int] = {}
    for p in proveedores:
        nm = _normalize_label(p.get("name"))
        if not nm:
            continue
        choices.append(nm)
        id_by_name[nm] = _catalog_id_value(p["id"])

    best = rf_process.extractOne(nombre_n, choices, scorer=fuzz.WRatio)
    if not best:
        return "", 0.0
    best_name, score, _idx = best[0], float(best[1]), int(best[2])
    if score < min_score:
        return "", score
    partner_id = str(id_by_name.get(best_name, ""))
    if partner_vat_conflicts_with_cuit(partner_id, cuit, proveedores):
        return "", score
    return partner_id, score


def find_partner_by_cuit(cuit: str, *, limit: int = 20) -> Optional[Dict[str, Any]]:
    """Busca en Odoo (live) un contacto activo cuyo VAT coincida en dígitos."""
    cuit_n = _digits_only(cuit)
    if len(cuit_n) < 8:
        return None
    for row in search_partners_by_query(cuit_n, limit=limit):
        if _digits_only(row.get("vat")) == cuit_n:
            return row
    return None


def resolve_id_fuzzy(
    name: str,
    items: List[Dict[str, Any]],
    *,
    fallback_name: Optional[str] = None,
    min_score: float = 80.0,
) -> str:
    """Fuzzy name → id cuando el match exacto del padrón no coincide con Odoo."""
    for candidate in (name, fallback_name):
        if not candidate:
            continue
        exact = resolve_id_by_name(candidate, build_name_to_id_map(items))
        if exact:
            return exact

    nombre_n = _normalize_label(name or fallback_name or "")
    if not nombre_n or not items:
        return ""

    choices: List[str] = []
    id_by_name: Dict[str, int] = {}
    for it in items:
        nm = _normalize_label(it.get("name"))
        if not nm:
            continue
        choices.append(nm)
        id_by_name[nm] = _catalog_id_value(it["id"])

    best = rf_process.extractOne(nombre_n, choices, scorer=fuzz.WRatio)
    if not best or float(best[1]) < min_score:
        return ""
    return str(id_by_name.get(best[0], ""))


_ACCOUNT_CODE_RE = re.compile(r"^([\d]+(?:\.[\d]+)*)\s*(.*)$")


def _split_cuenta_label(raw: str) -> Tuple[str, str]:
    """Padrón suele traer '5.1.1.01.030 Compra de mercadería' → (code, name)."""
    s = " ".join(str(raw or "").strip().split())
    if not s:
        return "", ""
    m = _ACCOUNT_CODE_RE.match(s)
    if m:
        code = (m.group(1) or "").strip()
        name = (m.group(2) or "").strip()
        return code, name
    return "", s


def build_account_maps(accounts: List[Dict[str, Any]]) -> Dict[str, Dict[str, int]]:
    """Índices por código, nombre y 'código nombre' (formato padrón)."""
    by_code: Dict[str, int] = {}
    by_name: Dict[str, int] = {}
    by_full: Dict[str, int] = {}
    for acc in accounts or []:
        iid = acc.get("id")
        if iid is None:
            continue
        iid = int(iid)
        name = " ".join(str(acc.get("name") or "").split())
        code = " ".join(str(acc.get("code") or "").split())
        if name:
            by_name[_normalize_label(name)] = iid
        if code:
            by_code[_normalize_label(code)] = iid
        if code and name:
            by_full[_normalize_label(f"{code} {name}")] = iid
    return {"by_code": by_code, "by_name": by_name, "by_full": by_full}


def resolve_account_id(
    cuenta_raw: str,
    accounts: List[Dict[str, Any]],
    account_maps: Optional[Dict[str, Dict[str, int]]] = None,
    *,
    min_score: float = 65.0,
) -> str:
    """
    Resuelve invoice_line_ids/account_id.
    Padrón: 'código + nombre'. Odoo: campos code y name por separado.
    """
    raw = " ".join(str(cuenta_raw or "").strip().split())
    if not raw or not accounts:
        return ""

    maps = account_maps or build_account_maps(accounts)
    by_code = maps.get("by_code") or {}
    by_name = maps.get("by_name") or {}
    by_full = maps.get("by_full") or {}

    key_full = _normalize_label(raw)
    if key_full in by_full:
        return str(by_full[key_full])

    code, name = _split_cuenta_label(raw)
    if code:
        ck = _normalize_label(code)
        code_id = by_code.get(ck)
        name_id = None
        if name:
            nk = _normalize_label(name)
            name_id = by_name.get(nk)
            if code_id and name_id and code_id != name_id:
                return str(name_id)
        if code_id:
            return str(code_id)
    if name:
        nk = _normalize_label(name)
        if nk in by_name:
            return str(by_name[nk])
        if code:
            combo = _normalize_label(f"{code} {name}")
            if combo in by_full:
                return str(by_full[combo])

    # Fuzzy solo sobre la parte nombre (sin código contable)
    fuzzy_target = name or raw
    choices: List[str] = []
    id_by_name: Dict[str, int] = {}
    display_choices: List[str] = []
    id_by_display: Dict[str, int] = {}
    for acc in accounts:
        iid = int(acc["id"])
        nm = _normalize_label(acc.get("name"))
        cd = " ".join(str(acc.get("code") or "").split())
        if nm:
            choices.append(nm)
            id_by_name[nm] = iid
        if cd and nm:
            disp = _normalize_label(f"{cd} {acc.get('name')}")
            display_choices.append(disp)
            id_by_display[disp] = iid

    target = _normalize_label(fuzzy_target)
    if target and choices:
        best = rf_process.extractOne(target, choices, scorer=fuzz.WRatio)
        if best and float(best[1]) >= min_score:
            return str(id_by_name.get(best[0], ""))

    if key_full and display_choices:
        best = rf_process.extractOne(key_full, display_choices, scorer=fuzz.WRatio)
        if best and float(best[1]) >= min_score:
            return str(id_by_display.get(best[0], ""))

    return resolve_id_fuzzy(raw, accounts, min_score=min_score)


def resolve_doc_type_id(label: str, doc_type_label_map: Dict[str, int]) -> str:
    key = _normalize_label(label)
    if key in doc_type_label_map:
        return str(doc_type_label_map[key])
    if "OC-X" in doc_type_label_map:
        return str(doc_type_label_map["OC-X"])
    return ""


def search_partners_by_query(
    query: str,
    *,
    limit: int = 50,
    profile: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Búsqueda live en Odoo (name/VAT) para el combobox Proveedor.

    Complementa el catálogo precargado cuando el tenant tiene muchos contactos
    o el partner no entró en el listado inicial.
    """
    q = " ".join(str(query or "").strip().split())
    if len(q) < 2:
        return []

    profile = profile or current_odoo_profile()
    config = get_odoo_main_config(profile)
    if not is_odoo_config_ready(config) or get_odoo_uid_from_config(config) is None:
        return []

    tokens = [t for t in q.split() if t]
    digits = "".join(ch for ch in q if ch.isdigit())

    clauses: List[Any] = []
    if tokens:
        if len(tokens) == 1:
            name_dom: Any = [("name", "ilike", tokens[0])]
        else:
            # ['&', '&', ('name','ilike',a), ('name','ilike',b), ('name','ilike',c)]
            name_dom = ["&"] * (len(tokens) - 1) + [("name", "ilike", t) for t in tokens]
        clauses.append(name_dom)
    if len(digits) >= 3:
        clauses.append([("vat", "ilike", digits)])

    if not clauses:
        return []
    if len(clauses) == 1:
        inner: Any = clauses[0]
    else:
        # OR between name-block and vat-block
        inner = ["|"] + clauses[0] + clauses[1]

    # Explicit active (same as product search): avoid archived / stale ghosts.
    # Always flatten: appending a [leaf] nests a list and Odoo 18 raises
    # IndexError in expression.is_false (seen live on CT partner search).
    domain: Any = ["&", ("active", "=", True)]
    if isinstance(inner, list):
        domain.extend(inner)
    else:
        domain.append(inner)

    rows = odoo_search_read(
        "res.partner",
        domain,
        ["id", "name", "vat"],
        limit=max(1, min(int(limit), 100)),
        order="name",
        config=config,
    )
    out: List[Dict[str, Any]] = []
    seen = set()
    for r in rows or []:
        pid = r.get("id")
        name = (r.get("name") or "").strip()
        if pid is None or not name:
            continue
        key = int(pid)
        if key in seen:
            continue
        seen.add(key)
        item: Dict[str, Any] = {"id": key, "name": name}
        if r.get("vat"):
            item["vat"] = str(r.get("vat")).strip()
        out.append(item)
    return out


def _polish_or_domain(*leaves: Any) -> Any:
    """Une hojas de dominio Odoo con OR (soporta hojas que ya son listas '&')."""
    parts: List[Any] = []
    for leaf in leaves:
        if leaf is None:
            continue
        if isinstance(leaf, list) and leaf and isinstance(leaf[0], str) and leaf[0] in ("&", "|", "!"):
            parts.append(leaf)
        elif isinstance(leaf, (list, tuple)) and leaf and isinstance(leaf[0], (list, tuple)):
            parts.append(list(leaf))
        else:
            parts.append(leaf)
    if not parts:
        return []
    if len(parts) == 1:
        return parts[0]
    flat: List[Any] = ["|"] * (len(parts) - 1)
    for p in parts:
        if isinstance(p, list) and p and isinstance(p[0], str) and p[0] in ("&", "|", "!"):
            flat.extend(p)
        else:
            flat.append(p)
    return flat


def search_products_by_query(
    query: str,
    *,
    limit: int = 50,
    profile: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Búsqueda live de product.product (name / default_code)."""
    q = " ".join(str(query or "").strip().split())
    if len(q) < 2:
        return []

    profile = profile or current_odoo_profile()
    config = get_odoo_main_config(profile)
    if not is_odoo_config_ready(config) or get_odoo_uid_from_config(config) is None:
        return []

    tokens = [t for t in q.split() if t]
    if not tokens:
        return []
    if len(tokens) == 1:
        name_dom: Any = ("name", "ilike", tokens[0])
        code_dom: Any = ("default_code", "ilike", tokens[0])
    else:
        name_dom = ["&"] * (len(tokens) - 1) + [("name", "ilike", t) for t in tokens]
        code_dom = ["&"] * (len(tokens) - 1) + [("default_code", "ilike", t) for t in tokens]
    inner = _polish_or_domain(name_dom, code_dom)
    domain: Any = ["&", ("active", "=", True)]
    if isinstance(inner, list):
        domain.extend(inner)
    else:
        domain.append(inner)

    fields = odoo_available_fields(
        "product.product",
        ["id", "name", "default_code", "uom_id", "uom_po_id"],
        config,
    )
    rows = odoo_search_read(
        "product.product",
        domain,
        fields,
        limit=max(1, min(int(limit), 100)),
        order="name",
        config=config,
    )
    out: List[Dict[str, Any]] = []
    seen = set()
    for r in rows or []:
        pid = r.get("id")
        name = (r.get("name") or "").strip()
        if pid is None or not name:
            continue
        key = int(pid)
        if key in seen:
            continue
        seen.add(key)
        item: Dict[str, Any] = {"id": key, "name": name}
        code = (r.get("default_code") or "").strip()
        if code:
            item["code"] = code
        out.append(item)
    return out


def search_accounts_by_query(
    query: str,
    *,
    limit: int = 50,
    profile: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Búsqueda live de account.account (name / code / id)."""
    q = " ".join(str(query or "").strip().split())
    if len(q) < 1:
        return []

    profile = profile or current_odoo_profile()
    config = get_odoo_main_config(profile)
    if not is_odoo_config_ready(config) or get_odoo_uid_from_config(config) is None:
        return []

    leaves: List[Any] = [("name", "ilike", q), ("code", "ilike", q)]
    if q.isdigit():
        leaves.append(("id", "=", int(q)))
    domain = _polish_or_domain(*leaves)

    fields = odoo_available_fields("account.account", ["id", "name", "code"], config)
    rows = odoo_search_read(
        "account.account",
        domain,
        fields,
        limit=max(1, min(int(limit), 100)),
        order="code,name",
        config=config,
    )
    out: List[Dict[str, Any]] = []
    seen = set()
    for r in rows or []:
        aid = r.get("id")
        name = (r.get("name") or "").strip()
        if aid is None or not name:
            continue
        key = int(aid)
        if key in seen:
            continue
        seen.add(key)
        item: Dict[str, Any] = {"id": key, "name": name}
        code = (r.get("code") or "").strip()
        if code:
            item["code"] = code
        out.append(item)
    return out


