"""Parse FacturIA process JSON and build UI rows."""

import json
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from facturia_matching.core.amounts import (
    _FAC_TOTAL_KEYS,
    apply_fac_percepciones_to_row,
    fac_empty_items_qty_price,
    fac_header_amount_str,
    fac_items_need_header_amount_fallback,
    fac_iva_montos_dict,
    fac_iva_monto_str,
    format_fac_amount_for_ui,
    normalize_iva_pct_value,
    resolve_fac_item_qty_price,
)
from facturia_matching.persistence.back_check import get_process
from facturia_matching.infra.config import (
    DEFAULT_JOURNAL_NAME,
    DEFAULT_RUBRO_NAME,
    ODOO_CATALOG_FORCE_ON_MATCH,
)
from facturia_matching.core.constants import IVA_SPECIAL_OPTIONS
from facturia_matching.odoo.catalog import (
    ensure_catalog_partners_for_cuits,
    get_catalog,
    partner_vat_conflicts_with_cuit,
    resolve_account_id,
    resolve_doc_type_id,
    resolve_id_fuzzy,
    resolve_partner_id,
)
from facturia_matching.odoo.env import supports_rubro_field
from facturia_matching.padron.fiscal.postgres import match_proveedor
from facturia_matching.padron.fiscal.taxes import (
    PadronTaxMatchCache,
    apply_padron_taxes_to_row,
    get_tax_name_by_id,
)
from facturia_matching.core.comprobante_tax import (
    propagate_single_footer_iva_to_lines,
    sanitize_inflated_line_amounts,
)
from facturia_matching.odoo.purchase_matching import enrich_rows_with_purchase_data
from facturia_matching.infra.normalization import doc_type_label, normalize, normalize_comprobante_number, normalize_date_ddmmyyyy, pick
from facturia_matching.facturia.archivo import normalize_archivo_path, pick_archivo_raw

logger = logging.getLogger(__name__)


class ProcessParseError(Exception):
    """Error de dominio al parsear json_data del proceso FacturIA."""

    def __init__(self, message: str, *, status_code: int = 400):
        super().__init__(message)
        self.status_code = int(status_code)


_FAC_SUBTOTAL_KEYS = [
    "subtotal",
    "subtotal_sin_iva",
    "subtotal_sin_ivas",
    "base_imponible",
    "importe_neto",
    "total_sin_iva",
    "total_neto",
    "neto",
    "importe_total_neto",
    "monto_neto",
]

# Referencia de pedido / OC en JSON FacturIA (para rankear OCs por partner_ref).
_FAC_REFERENCIA_KEYS = [
    "referencia",
    "referencia_factura",
    "referencia_de_factura",
    "ref",
    "orden_compra",
    "orden_de_compra",
    "nro_orden_compra",
    "numero_orden_compra",
    "oc",
    "pedido",
    "nro_pedido",
    "numero_pedido",
    "remito",
    "observaciones",
]


def parse_process_json(
    process_number: str,
    empresa: Optional[str] = None,
    *,
    excel_user: bool = False,
    excel_company_id: Optional[int] = None,
    excel_concept_ai: bool = False,
    apply_purchase: bool = True,
) -> Tuple[List[Dict[str, Any]], List[str], Dict[str, Any]]:
    t0 = time.perf_counter()
    excel_padron: Optional[Dict[str, Any]] = None
    sheet_error: Optional[str] = None

    if excel_user:
        catalog, odoo_ok = {}, False
        t_catalog = time.perf_counter()
        maps: Dict[str, Any] = {}
        doc_label_map: Dict[str, Any] = {}
        proveedores_odoo: List[Any] = []
        journals_odoo: List[Any] = []
        cuentas_odoo: List[Any] = []
        rubros_odoo: List[Any] = []
        partner_cuit_to_id: Dict[str, Any] = {}
    else:
        # TEMP: force=True (default via env) para ver partners/productos recién
        # subidos a Odoo en el matching automático de esta carga.
        catalog, odoo_ok = get_catalog(force=ODOO_CATALOG_FORCE_ON_MATCH)
        t_catalog = time.perf_counter()
        maps = (catalog or {}).get("maps") or {}
        doc_label_map = maps.get("document_type_labels") or {}
        proveedores_odoo = (catalog or {}).get("proveedores") or []
        journals_odoo = (catalog or {}).get("journals") or []
        cuentas_odoo = (catalog or {}).get("cuentas") or []
        rubros_odoo = (catalog or {}).get("rubros") or []
        partner_cuit_to_id = (catalog or {}).get("partner_cuit_to_id") or {}

    row = get_process(int(process_number), empresa=empresa)
    t_mysql = time.perf_counter()
    if not row:
        return ([], [], {"enabled": False})

    json_data = row.get("json_data")
    if json_data is None:
        raise ProcessParseError("El proceso no tiene json_data.", status_code=500)
    try:
        obj = json.loads(json_data)
    except Exception as e:
        raise ProcessParseError(
            f"No se pudo parsear json_data del proceso: {e}", status_code=500
        ) from e

    if isinstance(obj, str):
        if not obj.strip():
            raise ProcessParseError("El proceso tiene json_data vacío o corrupto.")
        try:
            obj = json.loads(obj)
        except Exception as e:
            raise ProcessParseError(
                f"json_data no es un objeto JSON válido: {e}"
            ) from e
    if not isinstance(obj, dict):
        raise ProcessParseError("json_data del proceso debe ser un objeto JSON.")

    facturas = obj.get("facturas") or []
    if odoo_ok and catalog:
        invoice_cuits: List[str] = []
        for fac_wrap in facturas:
            j = fac_wrap.get("json") if isinstance(fac_wrap, dict) else None
            if not isinstance(j, dict):
                continue
            fac = j.get("factura") if isinstance(j.get("factura"), dict) else {}
            prov = fac.get("proveedor") if isinstance(fac.get("proveedor"), dict) else {}
            cuit = normalize(prov.get("cuit") or fac.get("cuit") or "")
            if cuit:
                invoice_cuits.append(cuit)
        catalog = ensure_catalog_partners_for_cuits(catalog, invoice_cuits) or catalog
        proveedores_odoo = (catalog or {}).get("proveedores") or []
        partner_cuit_to_id = (catalog or {}).get("partner_cuit_to_id") or {}
    out_rows: List[Dict[str, Any]] = []
    etiqueta_opts: List[str] = []
    comprobante_idx = -1
    tax_match_cache = PadronTaxMatchCache()

    company_raw = row.get("company_id")
    company_id = (
        int(company_raw)
        if company_raw is not None and str(company_raw).strip().isdigit()
        else None
    )

    gastos_records: Optional[List[Dict[str, str]]] = None
    gastos_categorias: List[str] = []
    excel_cfg: Optional[Dict[str, Any]] = None
    if excel_user:
        from facturia_matching.padron.excel.catalog_excel import load_padron
        from facturia_matching.padron.excel.excel_user import resolve_excel_company_id
        from facturia_matching.padron.excel.padron_config_store import get_config

        padron_cid = (
            int(excel_company_id)
            if excel_company_id is not None
            else resolve_excel_company_id(process_company_id=company_id)
        )
        try:
            # force=False: respeta TTL (evita 429 de Google al rematch/F5).
            # Re-matchear / admin pueden seguir forzando vía API force_refresh.
            excel_padron = load_padron(padron_cid, force=False)
            sheet_error = excel_padron.get("sheet_error") or None
        except Exception as e:
            logger.warning("excel_user load_padron failed company_id=%s: %s", padron_cid, e)
            excel_padron = {
                "proveedores": [],
                "productos": [],
                "conceptos": [],
                "formas_pago": [],
                "categoria_map": {},
                "sheet_error": str(e),
            }
            sheet_error = str(e)
        try:
            excel_cfg = get_config(padron_cid)
        except Exception:
            excel_cfg = None
        # Historial Gastos: categorías + ejemplos (cache; no depende del flag IA).
        if excel_cfg:
            sid = (excel_cfg.get("spreadsheet_id") or "").strip()
            gid = (excel_cfg.get("gastos_sheet_gid") or "").strip()
            if sid:
                try:
                    from facturia_matching.padron.excel.gastos_history import (
                        load_gastos_history,
                        unique_categorias,
                    )

                    gastos_records = load_gastos_history(
                        spreadsheet_id=sid, gid=gid or None
                    )
                    gastos_categorias = unique_categorias(gastos_records or [])
                    if not gastos_categorias:
                        gastos_categorias = list(
                            excel_padron.get("categorias_gasto") or []
                        )
                except Exception as e:
                    logger.warning(
                        "excel_user gastos_history failed company_id=%s: %s",
                        padron_cid,
                        e,
                    )
                    gastos_records = []
                    gastos_categorias = list(excel_padron.get("categorias_gasto") or [])
    else:
        padron_cid = company_id if company_id is not None else 0

    header_index = None
    if odoo_ok and company_id is not None:
        try:
            from facturia_matching.persistence.partner_header_memory import (
                build_header_index_for_company,
            )

            header_index = build_header_index_for_company(company_id)
        except Exception as e:
            logger.warning(
                "partner_header_memory: índice no disponible company_id=%s: %s",
                company_id,
                e,
            )
            header_index = None

    for fac_wrap in facturas:
        j = fac_wrap.get("json") if isinstance(fac_wrap, dict) else None
        if not isinstance(j, dict):
            continue
        fac = j.get("factura") if isinstance(j.get("factura"), dict) else {}
        comprobante_idx += 1

        fac_subtotal_hdr = fac_header_amount_str(fac, _FAC_SUBTOTAL_KEYS)
        fac_total_hdr = fac_header_amount_str(fac, _FAC_TOTAL_KEYS)
        fac_iva_monto_hdr = fac_iva_monto_str(fac)
        fac_iva_montos_hdr = fac_iva_montos_dict(fac)
        fac_iva_montos_json = (
            json.dumps(fac_iva_montos_hdr, ensure_ascii=False) if fac_iva_montos_hdr else ""
        )
        fac_referencia = pick(fac, _FAC_REFERENCIA_KEYS)
        fac_archivo = normalize_archivo_path(
            pick_archivo_raw(j),
            company_id=company_id,
            process_number=process_number,
        )

        nro = normalize_comprobante_number(fac.get("numero_factura"))
        fecha = normalize_date_ddmmyyyy(fac.get("fecha"))
        venc = normalize_date_ddmmyyyy(
            fac.get("fecha_de_vencimiento") or fac.get("fecha_de_vencimiento") or fac.get("fecha_vencimiento")
        )
        tipo = normalize(fac.get("tipo_comprobante"))
        doc_type_label_val = doc_type_label(tipo)
        doc_type_id = resolve_doc_type_id(doc_type_label_val, doc_label_map) if odoo_ok else ""

        prov = fac.get("proveedor") if isinstance(fac.get("proveedor"), dict) else {}
        prov_nombre = normalize(prov.get("razon_social") or prov.get("nombre") or "")
        prov_cuit = normalize(prov.get("cuit") or "")

        excel_prov_hit: Optional[Dict[str, Any]] = None
        excel_forma_pago = ""
        excel_forma_pago_score = 0.0
        matched_name = ""
        matched_rubro = ""
        matched_diario = ""
        matched_cuenta = ""
        score = 0.0

        if excel_user and excel_padron is not None:
            from facturia_matching.padron.excel import (
                match_forma_pago,
                match_proveedor_excel,
            )

            excel_prov_hit = (
                match_proveedor_excel(
                    prov_nombre, prov_cuit, excel_padron.get("proveedores") or []
                )
                if (prov_nombre or prov_cuit)
                else None
            )
            if excel_prov_hit:
                matched_name = normalize(excel_prov_hit.get("match") or "")
                score = float(excel_prov_hit.get("score") or 0)
                if matched_name:
                    prov_nombre = matched_name
                cuit_hit = normalize(excel_prov_hit.get("cuit") or "")
                if cuit_hit:
                    prov_cuit = cuit_hit

            fp_raw = normalize(
                fac.get("forma_de_pago")
                or fac.get("forma_pago")
                or fac.get("medio_de_pago")
                or fac.get("metodo_de_pago")
                or fac.get("condicion_pago")
                or ""
            )
            if fp_raw:
                fp_hit = match_forma_pago(fp_raw, excel_padron.get("formas_pago") or [])
                if fp_hit:
                    excel_forma_pago, excel_forma_pago_score = fp_hit[0], float(fp_hit[1])
        else:
            matched_name, matched_rubro, matched_diario, matched_cuenta, score = match_proveedor(
                prov_nombre, prov_cuit
            )

        if odoo_ok:
            partner_id, score_odoo = resolve_partner_id(
                prov_nombre,
                prov_cuit,
                proveedores_odoo,
                partner_cuit_to_id,
            )
            if not partner_id and matched_name:
                partner_id = resolve_id_fuzzy(matched_name, proveedores_odoo, min_score=72.0)
                if partner_id and partner_vat_conflicts_with_cuit(
                    partner_id, prov_cuit, proveedores_odoo
                ):
                    partner_id = ""
                score_odoo = score if not score_odoo else score_odoo
            score = max(score, score_odoo)
            journal_id = resolve_id_fuzzy(
                matched_diario,
                journals_odoo,
                fallback_name=DEFAULT_JOURNAL_NAME or None,
                min_score=75.0,
            )
            account_maps = maps.get("accounts") or {}
            account_id = resolve_account_id(
                matched_cuenta,
                cuentas_odoo,
                account_maps,
                min_score=65.0,
            )
            if supports_rubro_field():
                rubro_id = resolve_id_fuzzy(
                    matched_rubro,
                    rubros_odoo,
                    fallback_name=DEFAULT_RUBRO_NAME or None,
                    min_score=72.0,
                )
            else:
                rubro_id = ""
            if header_index and partner_id:
                from facturia_matching.persistence.partner_header_memory import (
                    apply_learned_header_ids,
                )

                journal_id, account_id, rubro_id = apply_learned_header_ids(
                    partner_id=partner_id,
                    journal_id=journal_id,
                    account_id=account_id,
                    rubro_id=rubro_id,
                    header_index=header_index,
                    journals=journals_odoo,
                    cuentas=cuentas_odoo,
                    rubros=rubros_odoo,
                    supports_rubro=supports_rubro_field(),
                )
        else:
            partner_id = ""
            journal_id = ""
            account_id = ""
            rubro_id = ""

        # Excel: el "id" de proveedor en UI es el nombre del padrón (listado Sheet).
        if excel_user and matched_name:
            partner_id = matched_name

        items = fac.get("items") if isinstance(fac.get("items"), list) else []
        # ARCA suele mandar items=[]: una línea con monto de encabezado.
        # Factura A: precio = subtotal (IVA en header). B / 109: precio = total.
        if fac_items_need_header_amount_fallback(items):
            qty_fb, price_fb = fac_empty_items_qty_price(fac)
            items = [
                {
                    "descripcion": "",
                    "cantidad": qty_fb,
                    "precio_unitario": price_fb,
                }
            ]

        if excel_user:
            comprobante_tax_match = (None, None, None, None)
            comprobante_tax_names = None
        else:
            comprobante_tax_match = tax_match_cache.get(prov_nombre, prov_cuit)
            comprobante_tax_names = get_tax_name_by_id() if comprobante_tax_match[0] else None

        # Un concepto por proveedor (así clasifican en Gastos).
        # Grilla: historial, si no hay IA (env) y si no fuzzy.
        # Entrega (excel_concept_ai): la tilde elige IA; sin tilde queda el fuzzy.
        excel_line_concepts: List[Dict[str, Any]] = []
        if excel_user and excel_padron is not None:
            from facturia_matching.padron.excel.excel_concepts import resolve_excel_concepts

            excel_line_concepts = resolve_excel_concepts(
                items,
                conceptos=excel_padron.get("conceptos") or [],
                cat_map=excel_padron.get("categoria_map") or {},
                proveedor=matched_name or prov_nombre or "",
                gastos_records=gastos_records,
                gastos_categorias=gastos_categorias,
                company_id=int(padron_cid),
                use_ai=bool(excel_concept_ai),
                allow_env_ai=not excel_concept_ai,
            )

        for i, it in enumerate(items):
            desc = normalize((it or {}).get("descripcion"))
            if desc:
                etiqueta_opts.append(desc)
            qty = (it or {}).get("cantidad")
            price = (it or {}).get("precio_unitario")
            qty_str, price_str = resolve_fac_item_qty_price(it or {})
            if qty_str or price_str:
                qty = qty_str if qty_str else qty
                price = price_str if price_str else price
            iva = (it or {}).get("alicuota_iva")
            otros_imp = (it or {}).get("otros_impuestos") or (it or {}).get("otros_tributos") or ""
            item_codigo = normalize((it or {}).get("codigo"))
            item_um = normalize((it or {}).get("unidad_medida"))

            excel_prod: Optional[Dict[str, Any]] = None
            excel_concepto = ""
            excel_concepto_score = 0.0
            excel_categoria = ""
            if excel_user and excel_padron is not None and desc:
                from facturia_matching.padron.excel import match_producto

                excel_prod = match_producto(
                    desc, item_um, excel_padron.get("productos") or []
                )
            excel_concepto_fuzzy = ""
            excel_categoria_fuzzy = ""
            excel_concepto_ai = ""
            excel_categoria_ai = ""
            if excel_user and i < len(excel_line_concepts):
                pre = excel_line_concepts[i]
                excel_concepto = pre.get("concepto") or ""
                excel_concepto_score = float(pre.get("score") or 0)
                excel_categoria = pre.get("categoria") or ""
                excel_concepto_fuzzy = pre.get("fuzzy_concepto") or ""
                excel_categoria_fuzzy = pre.get("fuzzy_categoria") or ""
                excel_concepto_ai = pre.get("ai_concepto") or ""
                excel_categoria_ai = pre.get("ai_categoria") or ""

            producto_nombre = desc
            if excel_prod and excel_prod.get("match"):
                producto_nombre = normalize(excel_prod.get("match"))
                um_padron = normalize(excel_prod.get("unidad_medida") or "")
                if um_padron:
                    item_um = um_padron

            mismo_comprobante = i > 0
            otros_imp_n = normalize(otros_imp)
            iva_str = "" if iva is None else normalize_iva_pct_value(str(iva).strip())

            if (not iva_str) and otros_imp_n in IVA_SPECIAL_OPTIONS:
                iva_str = otros_imp_n
                otros_imp_n = ""

            if (not iva_str) and doc_type_label_val == "FACTURAS C":
                iva_str = "IVA No Corresponde"

            row_out = {
                "l10n_latam_document_number": "" if mismo_comprobante else nro,
                "partner_id": "" if mismo_comprobante else partner_id,
                "l10n_latam_document_type_id": "" if mismo_comprobante else doc_type_id,
                "__doc_type_label": "" if mismo_comprobante else doc_type_label_val,
                "invoice_date": "" if mismo_comprobante else fecha,
                "invoice_date_due": "" if mismo_comprobante else venc,
                "x_studio_category": "" if mismo_comprobante else rubro_id,
                "invoice_line_ids/name": desc,
                "invoice_line_ids/product_id": (
                    producto_nombre if (excel_user and excel_prod and excel_prod.get("match")) else ""
                ),
                # Diario en todas las líneas: la UI y el aprendizaje lo muestran por
                # fila; import ya propaga headers. Blankear solo la 1ª hacía que
                # en un proceso nuevo (CT 128) el journal aprendido pareciera
                # aplicarse solo a la primera fila.
                "journal_id": journal_id,
                "invoice_line_ids/account_id": "" if mismo_comprobante else account_id,
                "invoice_line_ids/quantity": "" if qty is None else format_fac_amount_for_ui(qty),
                "invoice_line_ids/price_unit": "" if price is None else format_fac_amount_for_ui(price),
                "iva_pct": iva_str,
                "iva_monto": "",
                "otros_impuestos": otros_imp_n,
                "otros_impuestos_monto": "",
                "Nombre de Proveedor": prov_nombre,
                "CUIT": prov_cuit,
                "Nombre de producto": producto_nombre,
                "__item_codigo": item_codigo,
                "__fac_item_cantidad": (
                    ""
                    if (it or {}).get("cantidad") is None
                    else format_fac_amount_for_ui((it or {}).get("cantidad"))
                ),
                "__um_proveedor": item_um,
                "_match_score_proveedor": score,
                "__comprobante_idx": comprobante_idx,
                "__fac_subtotal": fac_subtotal_hdr if i == 0 else "",
                "__fac_total": fac_total_hdr if i == 0 else "",
                "__fac_iva_monto": fac_iva_monto_hdr if i == 0 else "",
                "__fac_iva_montos": fac_iva_montos_json if i == 0 else "",
                "__fac_referencia": fac_referencia if i == 0 else "",
                "__fac_archivo": fac_archivo if i == 0 else "",
            }
            if excel_user:
                row_out["__excel_proveedor"] = (excel_prov_hit or {}).get("match") or ""
                row_out["__excel_proveedor_score"] = score if excel_prov_hit else 0
                row_out["__excel_producto"] = (excel_prod or {}).get("match") or ""
                row_out["__excel_producto_score"] = float((excel_prod or {}).get("score") or 0)
                row_out["__excel_concepto"] = excel_concepto
                row_out["__excel_concepto_score"] = excel_concepto_score
                row_out["__excel_categoria"] = excel_categoria
                row_out["__excel_concepto_fuzzy"] = excel_concepto_fuzzy
                row_out["__excel_categoria_fuzzy"] = excel_categoria_fuzzy
                row_out["__excel_concepto_ai"] = excel_concepto_ai
                row_out["__excel_categoria_ai"] = excel_categoria_ai
                if i == 0:
                    row_out["__excel_forma_pago"] = excel_forma_pago
                    row_out["__excel_forma_pago_score"] = excel_forma_pago_score
                else:
                    row_out["__excel_forma_pago"] = ""
                    row_out["__excel_forma_pago_score"] = 0
            if i == 0:
                apply_fac_percepciones_to_row(fac, row_out)
            if not excel_user:
                apply_padron_taxes_to_row(
                    row_out,
                    prov_nombre,
                    prov_cuit,
                    tax_match=comprobante_tax_match,
                    name_by_id=comprobante_tax_names,
                )
            out_rows.append(row_out)

    etiqueta_opts = sorted({p for p in etiqueta_opts if p})
    t_rows = time.perf_counter()

    purchase_summary: Dict[str, Any] = {"enabled": False}
    if excel_user:
        purchase_summary = {
            "enabled": False,
            "excel_user": True,
            "sheet_error": sheet_error or None,
            "company_id": int(padron_cid),
        }
    elif apply_purchase and odoo_ok and out_rows:
        purchase_summary = enrich_rows_with_purchase_data(
            out_rows, fetch_candidates=False, company_id=company_id
        )
    elif odoo_ok and out_rows:
        # load_session enriquece después. La marca no sale en la respuesta HTTP:
        # load_session la consume y reemplaza purchase_summary.
        purchase_summary = {
            "enabled": False,
            "_defer_purchase": True,
            "_company_id": company_id,
        }
    t_enrich = time.perf_counter()

    sanitize_inflated_line_amounts(out_rows)
    propagate_single_footer_iva_to_lines(out_rows)

    logger.warning(
        "timing parse_process_json pn=%s facturas=%s rows=%s odoo_ok=%s excel_user=%s "
        "catalog=%.0fms mysql=%.0fms rows_build=%.0fms enrich=%.0fms total=%.0fms",
        process_number,
        len(facturas),
        len(out_rows),
        odoo_ok,
        excel_user,
        (t_catalog - t0) * 1000,
        (t_mysql - t_catalog) * 1000,
        (t_rows - t_mysql) * 1000,
        (t_enrich - t_rows) * 1000,
        (time.perf_counter() - t0) * 1000,
    )

    return (out_rows, etiqueta_opts, purchase_summary)


def attach_facturia_item_quantities(
    rows: List[Dict[str, Any]],
    process_number: str,
    empresa: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Inyecta __fac_item_cantidad desde json_data (p. ej. conversiones guardadas antiguas)."""
    if not rows:
        return rows

    row = get_process(process_number, empresa=empresa)
    if not row or not row.get("json_data"):
        return rows

    try:
        obj = json.loads(row["json_data"])
    except Exception:
        return rows

    by_comprobante: Dict[Any, List[str]] = {}
    comprobante_idx = -1
    for fac_wrap in obj.get("facturas") or []:
        j = fac_wrap.get("json") if isinstance(fac_wrap, dict) else None
        if not isinstance(j, dict):
            continue
        fac = j.get("factura") if isinstance(j.get("factura"), dict) else {}
        comprobante_idx += 1
        items = fac.get("items") if isinstance(fac.get("items"), list) else []
        qtys: List[str] = []
        for it in items:
            if not isinstance(it, dict):
                qtys.append("")
                continue
            raw = it.get("cantidad")
            qtys.append("" if raw is None else str(raw))
        by_comprobante[comprobante_idx] = qtys

    line_idx: Dict[Any, int] = {}
    for ui_row in rows:
        if not isinstance(ui_row, dict):
            continue
        comp = ui_row.get("__comprobante_idx", 0)
        idx = line_idx.get(comp, 0)
        line_idx[comp] = idx + 1
        qtys = by_comprobante.get(comp, [])
        if idx < len(qtys) and qtys[idx]:
            ui_row["__fac_item_cantidad"] = qtys[idx]

    return rows


def _row_amount_empty(raw: Any) -> bool:
    if raw is None:
        return True
    return not str(raw).strip()


def backfill_empty_header_line_amounts_from_process(
    rows: List[Dict[str, Any]],
    process_number: str,
    empresa: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Conversiones guardadas de comprobantes ARCA sin ítems: si la única línea
    sigue sin cantidad ni precio, completa desde el encabezado FacturIA.
    No pisa un precio o cantidad que el usuario ya haya cargado.
    """
    if not rows:
        return rows

    process_row = get_process(process_number, empresa=empresa)
    if not process_row or not process_row.get("json_data"):
        return rows

    try:
        obj = json.loads(process_row["json_data"])
    except Exception:
        return rows
    if isinstance(obj, str):
        try:
            obj = json.loads(obj)
        except Exception:
            return rows
    if not isinstance(obj, dict):
        return rows

    fac_by_idx: Dict[Any, Dict[str, Any]] = {}
    comprobante_idx = -1
    for fac_wrap in obj.get("facturas") or []:
        j = fac_wrap.get("json") if isinstance(fac_wrap, dict) else None
        if not isinstance(j, dict):
            continue
        fac = j.get("factura") if isinstance(j.get("factura"), dict) else {}
        comprobante_idx += 1
        fac_by_idx[comprobante_idx] = fac

    groups: Dict[Any, List[Dict[str, Any]]] = {}
    order: List[Any] = []
    for ui_row in rows:
        if not isinstance(ui_row, dict):
            continue
        idx = ui_row.get("__comprobante_idx", 0)
        if idx not in groups:
            groups[idx] = []
            order.append(idx)
        groups[idx].append(ui_row)

    for idx in order:
        group = groups[idx]
        if len(group) != 1:
            continue
        row = group[0]
        if not (
            _row_amount_empty(row.get("invoice_line_ids/quantity"))
            and _row_amount_empty(row.get("invoice_line_ids/price_unit"))
        ):
            continue
        fac = fac_by_idx.get(idx)
        if fac is None:
            try:
                fac = fac_by_idx.get(int(idx))
            except (TypeError, ValueError):
                fac = None
        if not isinstance(fac, dict):
            continue
        items = fac.get("items") if isinstance(fac.get("items"), list) else []
        if not fac_items_need_header_amount_fallback(items):
            continue
        qty_fb, price_fb = fac_empty_items_qty_price(fac)
        if not qty_fb or not price_fb:
            continue
        row["invoice_line_ids/quantity"] = qty_fb
        row["invoice_line_ids/price_unit"] = price_fb
        if not str(row.get("__fac_item_cantidad") or "").strip():
            row["__fac_item_cantidad"] = qty_fb
        if not str(row.get("__fac_total") or "").strip():
            total_hdr = fac_header_amount_str(fac, _FAC_TOTAL_KEYS)
            if total_hdr:
                row["__fac_total"] = total_hdr

    return rows


def backfill_fac_iva_montos_from_process(
    rows: List[Dict[str, Any]],
    process_number: str,
    empresa: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Completa __fac_iva_montos en conversiones guardadas desde el JSON FacturIA
    (iva_21, iva_10_5, …) cuando el proceso no trae alícuota por línea.
    """
    if not rows:
        return rows

    process_row = get_process(process_number, empresa=empresa)
    if not process_row or not process_row.get("json_data"):
        return rows

    try:
        obj = json.loads(process_row["json_data"])
    except Exception:
        return rows

    montos_by_idx: Dict[Any, str] = {}
    comprobante_idx = -1
    for fac_wrap in obj.get("facturas") or []:
        j = fac_wrap.get("json") if isinstance(fac_wrap, dict) else None
        if not isinstance(j, dict):
            continue
        fac = j.get("factura") if isinstance(j.get("factura"), dict) else {}
        comprobante_idx += 1
        montos = fac_iva_montos_dict(fac)
        if montos:
            montos_by_idx[comprobante_idx] = json.dumps(montos, ensure_ascii=False)

    if not montos_by_idx:
        return rows

    from facturia_matching.core.amounts import amount_to_str, parse_amount

    seen: set = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        idx = row.get("__comprobante_idx", 0)
        if idx in seen:
            continue
        seen.add(idx)
        if str(row.get("__fac_iva_montos") or "").strip():
            continue
        montos_json = montos_by_idx.get(idx)
        if not montos_json:
            continue
        row["__fac_iva_montos"] = montos_json
        if not str(row.get("__fac_iva_monto") or "").strip():
            try:
                parsed = json.loads(montos_json)
                total = sum(parse_amount(v) or 0.0 for v in parsed.values())
                if total > 0:
                    row["__fac_iva_monto"] = amount_to_str(total) or str(total)
            except (TypeError, ValueError, json.JSONDecodeError):
                pass
    return rows


def build_output_rows(filas: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return filas
