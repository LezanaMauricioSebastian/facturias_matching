"""Arma las filas de la UI desde el JSON de FacturIA. Sin I/O.

Todo lo que viene de MySQL, Odoo, Postgres o Sheets entra por ``ProcessSources``; lo
arma ``core.process.parse_process_json``. Para testear alcanza con pasar fakes.
"""

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from facturia_matching.domain.amounts import (
    _FAC_TOTAL_KEYS,
    apply_fac_percepciones_to_row,
    fac_empty_items_qty_price,
    fac_header_amount_str,
    fac_items_need_header_amount_fallback,
    fac_iva_monto_str,
    fac_iva_montos_dict,
    format_fac_amount_for_ui,
    normalize_iva_pct_value,
    resolve_fac_item_qty_price,
)
from facturia_matching.domain.iva_options import IVA_SPECIAL_OPTIONS
from facturia_matching.facturia.archivo import normalize_archivo_path, pick_archivo_raw
from facturia_matching.infra.normalization import (
    doc_type_label,
    normalize,
    normalize_comprobante_number,
    normalize_date_ddmmyyyy,
    pick,
)
from facturia_matching.odoo.catalog import (
    partner_vat_conflicts_with_cuit,
    resolve_account_id,
    resolve_doc_type_id,
    resolve_id_fuzzy,
    resolve_partner_id,
)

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


def _no_proveedor(nombre: str, cuit: str) -> Tuple[str, str, str, str, float]:
    return "", "", "", "", 0.0


def _no_tax_match(nombre: str, cuit: str) -> Tuple[Any, Any, Any, Any]:
    return None, None, None, None


@dataclass
class ExcelSources:
    """Padrón Excel / Sheets de la empresa (``?excel_user=1``)."""

    company_id: int
    padron: Dict[str, Any]
    resolve_concepts: Callable[..., List[Dict[str, Any]]]
    gastos_records: Optional[List[Dict[str, str]]] = None
    gastos_categorias: List[str] = field(default_factory=list)


@dataclass
class ProcessSources:
    """Datos externos ya cargados y consultas que necesita el armado de filas."""

    company_id: Optional[int] = None
    catalog: Dict[str, Any] = field(default_factory=dict)
    odoo_ok: bool = False
    supports_rubro: bool = False
    default_journal_name: str = ""
    default_rubro_name: str = ""
    header_index: Optional[Dict[int, Any]] = None
    # (nombre, cuit) → (proveedor, rubro, diario, cuenta, score)
    match_proveedor: Callable[[str, str], Tuple[Any, Any, Any, Any, float]] = _no_proveedor
    tax_match: Callable[[str, str], Tuple[Any, Any, Any, Any]] = _no_tax_match
    tax_names: Callable[[], Optional[Dict[int, str]]] = dict
    apply_taxes: Callable[..., Any] = lambda *args, **kwargs: None
    excel: Optional[ExcelSources] = None


def build_process_rows(
    facturas: List[Any],
    sources: ProcessSources,
    *,
    process_number: str,
    excel_concept_ai: bool = False,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Devuelve ``(filas, etiquetas de producto)``."""
    excel = sources.excel
    catalog = sources.catalog or {}
    maps = catalog.get("maps") or {}
    doc_label_map = maps.get("document_type_labels") or {}
    proveedores_odoo = catalog.get("proveedores") or []
    journals_odoo = catalog.get("journals") or []
    cuentas_odoo = catalog.get("cuentas") or []
    rubros_odoo = catalog.get("rubros") or []
    partner_cuit_to_id = catalog.get("partner_cuit_to_id") or {}

    out_rows: List[Dict[str, Any]] = []
    etiqueta_opts: List[str] = []
    comprobante_idx = -1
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
            company_id=sources.company_id,
            process_number=process_number,
        )

        nro = normalize_comprobante_number(fac.get("numero_factura"))
        fecha = normalize_date_ddmmyyyy(fac.get("fecha"))
        venc = normalize_date_ddmmyyyy(
            fac.get("fecha_de_vencimiento") or fac.get("fecha_de_vencimiento") or fac.get("fecha_vencimiento")
        )
        tipo = normalize(fac.get("tipo_comprobante"))
        doc_type_label_val = doc_type_label(tipo)
        doc_type_id = resolve_doc_type_id(doc_type_label_val, doc_label_map) if sources.odoo_ok else ""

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

        if excel is not None:
            from facturia_matching.padron.excel import (
                match_forma_pago,
                match_proveedor_excel,
            )

            excel_prov_hit = (
                match_proveedor_excel(
                    prov_nombre, prov_cuit, excel.padron.get("proveedores") or []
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
                fp_hit = match_forma_pago(fp_raw, excel.padron.get("formas_pago") or [])
                if fp_hit:
                    excel_forma_pago, excel_forma_pago_score = fp_hit[0], float(fp_hit[1])
        else:
            matched_name, matched_rubro, matched_diario, matched_cuenta, score = sources.match_proveedor(
                prov_nombre, prov_cuit
            )

        if sources.odoo_ok:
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
                fallback_name=sources.default_journal_name or None,
                min_score=75.0,
            )
            account_maps = maps.get("accounts") or {}
            account_id = resolve_account_id(
                matched_cuenta,
                cuentas_odoo,
                account_maps,
                min_score=65.0,
            )
            if sources.supports_rubro:
                rubro_id = resolve_id_fuzzy(
                    matched_rubro,
                    rubros_odoo,
                    fallback_name=sources.default_rubro_name or None,
                    min_score=72.0,
                )
            else:
                rubro_id = ""
            if sources.header_index and partner_id:
                from facturia_matching.persistence.partner_header_memory import (
                    apply_learned_header_ids,
                )

                journal_id, account_id, rubro_id = apply_learned_header_ids(
                    partner_id=partner_id,
                    journal_id=journal_id,
                    account_id=account_id,
                    rubro_id=rubro_id,
                    header_index=sources.header_index,
                    journals=journals_odoo,
                    cuentas=cuentas_odoo,
                    rubros=rubros_odoo,
                    supports_rubro=sources.supports_rubro,
                )
        else:
            partner_id = ""
            journal_id = ""
            account_id = ""
            rubro_id = ""

        # Excel: el "id" de proveedor en UI es el nombre del padrón (listado Sheet).
        if excel is not None and matched_name:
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

        if excel is not None:
            comprobante_tax_match = (None, None, None, None)
            comprobante_tax_names = None
        else:
            comprobante_tax_match = sources.tax_match(prov_nombre, prov_cuit)
            comprobante_tax_names = sources.tax_names() if comprobante_tax_match[0] else None

        # Un concepto por proveedor (así clasifican en Gastos).
        # Grilla: historial, si no hay IA (env) y si no fuzzy.
        # Entrega (excel_concept_ai): la tilde elige IA; sin tilde queda el fuzzy.
        excel_line_concepts: List[Dict[str, Any]] = []
        if excel is not None:
            excel_line_concepts = excel.resolve_concepts(
                items,
                conceptos=excel.padron.get("conceptos") or [],
                cat_map=excel.padron.get("categoria_map") or {},
                proveedor=matched_name or prov_nombre or "",
                gastos_records=excel.gastos_records,
                gastos_categorias=excel.gastos_categorias,
                company_id=int(excel.company_id),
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
            if excel is not None and desc:
                from facturia_matching.padron.excel import match_producto

                excel_prod = match_producto(
                    desc, item_um, excel.padron.get("productos") or []
                )
            excel_concepto_fuzzy = ""
            excel_categoria_fuzzy = ""
            excel_concepto_ai = ""
            excel_categoria_ai = ""
            if excel is not None and i < len(excel_line_concepts):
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
                    producto_nombre if (excel is not None and excel_prod and excel_prod.get("match")) else ""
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
            if excel is not None:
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
            if excel is None:
                sources.apply_taxes(
                    row_out,
                    prov_nombre,
                    prov_cuit,
                    tax_match=comprobante_tax_match,
                    name_by_id=comprobante_tax_names,
                )
            out_rows.append(row_out)

    return out_rows, sorted({p for p in etiqueta_opts if p})
