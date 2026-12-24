"""Parse FacturIA process JSON and build UI rows."""

import json
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from facturia_matching.domain.amounts import (
    _FAC_TOTAL_KEYS,
    fac_empty_items_qty_price,
    fac_header_amount_str,
    fac_items_need_header_amount_fallback,
    fac_iva_montos_dict,
)
from facturia_matching.persistence.back_check import get_process
from facturia_matching.infra.config import (
    DEFAULT_JOURNAL_NAME,
    DEFAULT_RUBRO_NAME,
    ODOO_CATALOG_FORCE_ON_MATCH,
)
from facturia_matching.odoo.catalog import (
    ensure_catalog_partners_for_cuits,
)
from facturia_matching.core.catalog import get_catalog
from facturia_matching.odoo.env import get_conversion_template_id, supports_rubro_field
from facturia_matching.padron.fiscal.postgres import match_proveedor
from facturia_matching.padron.fiscal.taxes import (
    PadronTaxMatchCache,
    apply_padron_taxes_to_row,
)
from facturia_matching.odoo.tax_catalog import get_tax_name_by_id
from facturia_matching.core.process_rows import ExcelSources, ProcessSources, build_process_rows
from facturia_matching.domain.comprobante_tax import (
    propagate_single_footer_iva_to_lines,
    sanitize_inflated_line_amounts,
)
from facturia_matching.odoo.purchase_matching import enrich_rows_with_purchase_data
from facturia_matching.infra.normalization import normalize

logger = logging.getLogger(__name__)


class ProcessParseError(Exception):
    """Error de dominio al parsear json_data del proceso FacturIA."""

    def __init__(self, message: str, *, status_code: int = 400):
        super().__init__(message)
        self.status_code = int(status_code)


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
    else:
        # TEMP: force=True (default via env) para ver partners/productos recién
        # subidos a Odoo en el matching automático de esta carga.
        catalog, odoo_ok = get_catalog(force=ODOO_CATALOG_FORCE_ON_MATCH)
    t_catalog = time.perf_counter()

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

            header_index = build_header_index_for_company(
                company_id, template_id=get_conversion_template_id()
            )
        except Exception as e:
            logger.warning(
                "partner_header_memory: índice no disponible company_id=%s: %s",
                company_id,
                e,
            )
            header_index = None

    excel_sources: Optional[ExcelSources] = None
    if excel_padron is not None:
        from facturia_matching.padron.excel.excel_concepts import resolve_excel_concepts

        excel_sources = ExcelSources(
            company_id=int(padron_cid),
            padron=excel_padron,
            resolve_concepts=resolve_excel_concepts,
            gastos_records=gastos_records,
            gastos_categorias=gastos_categorias,
        )
    out_rows, etiqueta_opts = build_process_rows(
        facturas,
        ProcessSources(
            company_id=company_id,
            catalog=catalog or {},
            odoo_ok=odoo_ok,
            supports_rubro=supports_rubro_field() if odoo_ok else False,
            default_journal_name=DEFAULT_JOURNAL_NAME,
            default_rubro_name=DEFAULT_RUBRO_NAME,
            header_index=header_index,
            match_proveedor=match_proveedor,
            tax_match=PadronTaxMatchCache().get,
            tax_names=get_tax_name_by_id,
            apply_taxes=apply_padron_taxes_to_row,
            excel=excel_sources,
        ),
        process_number=process_number,
        excel_concept_ai=excel_concept_ai,
    )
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

    from facturia_matching.domain.amounts import amount_to_str, parse_amount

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
