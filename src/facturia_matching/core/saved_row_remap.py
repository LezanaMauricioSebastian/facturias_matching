"""Re-mapea IDs de catálogo Odoo al cargar filas guardadas en otro tenant (p. ej. Aliare vs Dinner)."""

from typing import Any, Dict, List, Set

from facturia_matching.infra.config import (
    DEFAULT_JOURNAL_NAME,
    DEFAULT_RUBRO_NAME,
    ODOO_CATALOG_FORCE_ON_MATCH,
)
from facturia_matching.odoo.catalog import (
    build_partner_cuit_to_id,
    ensure_catalog_partners_for_cuits,
    partner_vat_conflicts_with_cuit,
    resolve_account_id,
    resolve_doc_type_id,
    resolve_id_fuzzy,
    resolve_partner_id,
)
from facturia_matching.core.catalog import get_catalog
from facturia_matching.odoo.env import supports_rubro_field
from facturia_matching.padron.fiscal.postgres import match_proveedor
from facturia_matching.odoo.purchase_matching import (
    _group_rows_by_comprobante,
    _propagate_partner_for_matching,
    clear_comprobante_purchase_fields,
)
from facturia_matching.infra.normalization import normalize


def _catalog_id_set(items: List[Dict[str, Any]]) -> Set[str]:
    return {str(x["id"]) for x in (items or []) if x.get("id") is not None}


def _str_id(value: Any) -> str:
    return str(value or "").strip()


def _infer_doc_type_label(header: Dict[str, Any]) -> str:
    iva = _str_id(header.get("iva_pct")).upper()
    if iva in ("IVA NO CORRESPONDE", "0", "0%"):
        return "FACTURAS C"
    return ""


def _remap_product_id(
    row: Dict[str, Any],
    productos: List[Dict[str, Any]],
    valid_products: Set[str],
) -> None:
    current = _str_id(row.get("invoice_line_ids/product_id"))
    if not current or current in valid_products:
        return
    code = _str_id(row.get("__item_codigo"))
    if code:
        for p in productos:
            if _str_id(p.get("code")) == code:
                row["invoice_line_ids/product_id"] = str(p["id"])
                return
    name = _str_id(row.get("invoice_line_ids/name"))
    if name:
        new_id = resolve_id_fuzzy(name, productos, min_score=72.0)
        if new_id:
            row["invoice_line_ids/product_id"] = new_id


def _set_comprobante_header_field(
    comp_rows: List[Dict[str, Any]],
    key: str,
    value: str,
) -> None:
    if not value or not comp_rows:
        return
    header = comp_rows[0]
    header[key] = value


def _set_or_clear_comprobante_field(
    comp_rows: List[Dict[str, Any]],
    key: str,
    value: str,
    *,
    clear_if_empty: bool = False,
) -> None:
    if value:
        _set_comprobante_header_field(comp_rows, key, value)
    elif clear_if_empty:
        for row in comp_rows:
            row[key] = ""


def remap_saved_rows_to_catalog(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Ajusta partner_id y otros IDs Odoo de filas persistidas al catálogo del tenant actual.

    Remapea rubro / diario / cuenta solo cuando el ID guardado está vacío o no existe
    en el catálogo activo (cambio de empresa / perfil). No re-aplica el padrón sobre
    IDs válidos elegidos por el operador.

    Si un partner_id (u otro id de catálogo) no existe en el Odoo activo y no se puede
    resolver por CUIT/nombre, se vacía: la UI no debe ofrecer ni conservar huérfanos
    de otro tenant (Fault 2 al importar).
    """
    if not rows:
        return rows

    # TEMP: mismo force que parse_process_json — conversión guardada con
    # partner vacío debe poder resolver CUIT/nombre contra Odoo fresco.
    catalog, from_odoo = get_catalog(force=ODOO_CATALOG_FORCE_ON_MATCH)
    if not from_odoo or not catalog:
        return rows

    catalog = (
        ensure_catalog_partners_for_cuits(
            catalog,
            [row.get("CUIT") for row in rows if isinstance(row, dict)],
        )
        or catalog
    )

    proveedores = catalog.get("proveedores") or []
    partner_cuit_to_id = catalog.get("partner_cuit_to_id") or build_partner_cuit_to_id(proveedores)
    valid_partners = _catalog_id_set(proveedores)
    valid_journals = _catalog_id_set(catalog.get("journals") or [])
    valid_rubros = _catalog_id_set(catalog.get("rubros") or [])
    valid_accounts = _catalog_id_set(catalog.get("cuentas") or [])
    valid_doc_types = _catalog_id_set(catalog.get("document_types") or [])
    valid_products = _catalog_id_set(catalog.get("productos") or [])

    maps = catalog.get("maps") or {}
    doc_label_map = maps.get("document_type_labels") or {}
    account_maps = maps.get("accounts") or {}
    journals_odoo = catalog.get("journals") or []
    rubros_odoo = catalog.get("rubros") or []
    cuentas_odoo = catalog.get("cuentas") or []
    productos = catalog.get("productos") or []

    groups = _group_rows_by_comprobante(rows)
    for comp_rows in groups.values():
        if not comp_rows:
            continue
        header = comp_rows[0]
        nombre = normalize(header.get("Nombre de Proveedor") or "")
        cuit = normalize(header.get("CUIT") or "")

        old_partner = _str_id(header.get("partner_id"))
        new_partner = ""
        if nombre or cuit:
            new_partner, _ = resolve_partner_id(nombre, cuit, proveedores, partner_cuit_to_id)
            if not new_partner:
                matched_name, _, _, _, _ = match_proveedor(nombre, cuit)
                if matched_name:
                    new_partner = resolve_id_fuzzy(matched_name, proveedores, min_score=72.0)
                    if new_partner and partner_vat_conflicts_with_cuit(
                        new_partner, cuit, proveedores
                    ):
                        new_partner = ""

        partner_changed = bool(new_partner and new_partner != old_partner)
        partner_invalid = bool(old_partner and old_partner not in valid_partners)
        partner_cuit_mismatch = bool(
            old_partner
            and partner_vat_conflicts_with_cuit(old_partner, cuit, proveedores)
        )
        if new_partner and (partner_changed or partner_invalid or partner_cuit_mismatch):
            for row in comp_rows:
                cur = _str_id(row.get("partner_id"))
                if (
                    partner_changed
                    or partner_cuit_mismatch
                    or row is header
                    or not cur
                    or cur not in valid_partners
                ):
                    row["partner_id"] = new_partner
            if partner_changed or partner_invalid or partner_cuit_mismatch:
                clear_comprobante_purchase_fields(comp_rows)
        elif (partner_invalid or partner_cuit_mismatch) and not new_partner:
            # Id de otro tenant / borrado / CUIT distinto: no dejar un partner incorrecto.
            for row in comp_rows:
                row["partner_id"] = ""
            clear_comprobante_purchase_fields(comp_rows)

        matched_name, matched_rubro, matched_diario, matched_cuenta, _ = ("", "", "", "", 0.0)
        if nombre or cuit:
            matched_name, matched_rubro, matched_diario, matched_cuenta, _ = match_proveedor(
                nombre, cuit
            )

        old_journal = _str_id(header.get("journal_id"))
        if not old_journal or old_journal not in valid_journals:
            new_journal = ""
            if matched_diario or DEFAULT_JOURNAL_NAME:
                new_journal = resolve_id_fuzzy(
                    matched_diario,
                    journals_odoo,
                    fallback_name=DEFAULT_JOURNAL_NAME or None,
                    min_score=75.0,
                )
            _set_or_clear_comprobante_field(
                comp_rows,
                "journal_id",
                new_journal,
                clear_if_empty=bool(old_journal and old_journal not in valid_journals),
            )

        if supports_rubro_field():
            old_rubro = _str_id(header.get("x_studio_category"))
            if not old_rubro or old_rubro not in valid_rubros:
                new_rubro = ""
                if matched_rubro or DEFAULT_RUBRO_NAME:
                    new_rubro = resolve_id_fuzzy(
                        matched_rubro,
                        rubros_odoo,
                        fallback_name=DEFAULT_RUBRO_NAME or None,
                        min_score=72.0,
                    )
                _set_or_clear_comprobante_field(
                    comp_rows,
                    "x_studio_category",
                    new_rubro,
                    clear_if_empty=bool(old_rubro and old_rubro not in valid_rubros),
                )
        else:
            for row in comp_rows:
                row["x_studio_category"] = ""

        old_account = _str_id(header.get("invoice_line_ids/account_id"))
        if not old_account or old_account not in valid_accounts:
            new_account = ""
            if matched_cuenta:
                new_account = resolve_account_id(
                    matched_cuenta,
                    cuentas_odoo,
                    account_maps,
                    min_score=65.0,
                )
            _set_or_clear_comprobante_field(
                comp_rows,
                "invoice_line_ids/account_id",
                new_account,
                clear_if_empty=bool(old_account and old_account not in valid_accounts),
            )

        old_doc = _str_id(header.get("l10n_latam_document_type_id"))
        if old_doc and old_doc not in valid_doc_types:
            new_doc = ""
            doc_label = _infer_doc_type_label(header)
            if doc_label:
                new_doc = resolve_doc_type_id(doc_label, doc_label_map) or ""
            _set_or_clear_comprobante_field(
                comp_rows,
                "l10n_latam_document_type_id",
                new_doc,
                clear_if_empty=True,
            )

    for row in rows:
        if isinstance(row, dict):
            _remap_product_id(row, productos, valid_products)

    _propagate_partner_for_matching(rows)
    return rows
