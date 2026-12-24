"""Orquestación de una sesión de proceso: guardado vs generado.

``parse_process_json`` arma las filas (incluye el match de proveedor dentro del
loop, porque cada fila sale de ese match). Este módulo decide si usar la
conversión guardada y, en el camino generado, aplica el enrich de OC una sola
vez después del parse (``apply_purchase=False``).

Orden IVA, igual que antes de extraer esto:

- Parse (camino directo, ``apply_purchase=True``): enrich OC, luego
  ``sanitize_inflated_line_amounts``, luego ``propagate_single_footer_iva_to_lines``.
- Parse siempre sanitiza y propaga antes de volver, también con
  ``apply_purchase=False``.
- Camino guardado: backfill IVA y, si hace falta, cantidad/precio de ARCA sin ítems; propagar; enrich OC; sanitizar.
- Camino generado de esta función: parse (sanitize + propagate, sin OC) y
  después enrich OC. No se enriquece dos veces.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from facturia_matching.core.row_contract import KEY_LINE_NAME, KEY_NOMBRE_PRODUCTO, row_get

logger = logging.getLogger(__name__)


def _stamp_company(summary: Dict[str, Any], process_row: Dict[str, Any]) -> Dict[str, Any]:
    out = summary if isinstance(summary, dict) else {}
    cid = _company_id_from_process(process_row)
    if cid is not None:
        out.setdefault("company_id", cid)
    out["process_found"] = True
    return out


def _company_id_from_process(process_row: Dict[str, Any]) -> Optional[int]:
    company_raw = process_row.get("company_id")
    if company_raw is not None and str(company_raw).strip().isdigit():
        return int(company_raw)
    return None


def _etiqueta_options(filas: List[Dict[str, Any]]) -> List[str]:
    etiqueta_opts: List[str] = []
    for row in filas:
        desc = row_get(row, KEY_LINE_NAME) or row_get(row, KEY_NOMBRE_PRODUCTO) or ""
        if desc and str(desc).strip():
            etiqueta_opts.append(str(desc).strip())
    return sorted({p for p in etiqueta_opts if p})


def _take_deferred_purchase(
    filas: List[Dict[str, Any]],
    purchase_summary: Dict[str, Any],
) -> Dict[str, Any]:
    """Si el parse dejó la marca, enriquece OC acá y no devuelve la marca."""
    from facturia_matching.odoo.purchase_matching import enrich_rows_with_purchase_data

    if not purchase_summary.get("_defer_purchase"):
        purchase_summary.pop("_defer_purchase", None)
        purchase_summary.pop("_company_id", None)
        return purchase_summary
    company_id = purchase_summary.get("_company_id")
    return enrich_rows_with_purchase_data(
        filas, fetch_candidates=False, company_id=company_id
    )


def load_session(
    process_number: str,
    profile: str,
    empresa: Optional[str] = None,
    regenerate: bool = False,
    *,
    excel_user: bool = False,
    excel_company_id: Optional[int] = None,
) -> Tuple[List[Dict[str, Any]], List[str], Dict[str, Any], str, Optional[Dict[str, Any]]]:
    """
    Load rows for a process.

    ``profile`` y ``empresa`` vienen del borde (``load_process_rows`` lee el
    ContextVar). Esta función no llama ``current_odoo_profile()``.

    Returns (rows, etiqueta_options, purchase_summary, source, conversion_meta).
    source is 'saved' or 'generated'.
    With excel_user=True always regenerates from json_data (Excel/Sheets padrón).
    """
    from facturia_matching.domain.comprobante_tax import (
        propagate_single_footer_iva_to_lines,
        sanitize_inflated_line_amounts,
    )
    from facturia_matching.core.process import (
        attach_facturia_item_quantities,
        backfill_empty_header_line_amounts_from_process,
        backfill_fac_iva_montos_from_process,
        parse_process_json,
    )
    from facturia_matching.facturia.archivo import attach_facturia_archivo
    from facturia_matching.odoo.env import get_conversion_template_id
    from facturia_matching.odoo.purchase_matching import enrich_rows_with_purchase_data
    from facturia_matching.persistence.back_check import get_process
    from facturia_matching.persistence.process_conversions import (
        _format_dt,
        _strip_empty_extra_otro_impuesto_slots,
        get_saved_conversion,
        infer_otro_impuesto_indices,
    )

    t0 = time.perf_counter()
    template_id = get_conversion_template_id(profile)

    process_row = get_process(process_number, empresa=empresa)
    t_mysql = time.perf_counter()
    if not process_row:
        logger.warning(
            "timing load_process_rows pn=%s path=generated reason=process_not_found "
            "profile=%s template_id=%s mysql=%.0fms total=%.0fms",
            process_number,
            profile,
            template_id,
            (t_mysql - t0) * 1000,
            (time.perf_counter() - t0) * 1000,
        )
        return ([], [], {"enabled": False, "process_found": False}, "generated", None)

    process_id = process_row.get("id")
    conversion_meta: Optional[Dict[str, Any]] = None

    # Modo Excel: siempre regenerar desde json_data (no usar conversión Odoo guardada).
    if excel_user:
        regenerate = True

    if not regenerate and process_id:
        saved = get_saved_conversion(int(process_id), template_id)
        t_lookup = time.perf_counter()
        if saved and saved.get("rows"):
            from facturia_matching.core.saved_row_remap import remap_saved_rows_to_catalog

            filas = remap_saved_rows_to_catalog(saved["rows"])
            from facturia_matching.domain.amounts import canonicalize_row_amounts

            # Conversiones viejas: ``1.550`` / ``12.257,92`` → formato UI sin miles.
            canonicalize_row_amounts(filas)
            t_remap = time.perf_counter()
            filas = attach_facturia_item_quantities(filas, process_number, empresa=empresa)
            filas = backfill_fac_iva_montos_from_process(filas, process_number, empresa=empresa)
            filas = backfill_empty_header_line_amounts_from_process(
                filas, process_number, empresa=empresa
            )
            filas = attach_facturia_archivo(filas, process_number, empresa=empresa)
            propagate_single_footer_iva_to_lines(filas)
            _strip_empty_extra_otro_impuesto_slots(filas)
            t_attach = time.perf_counter()
            conversion_meta = {
                "id": saved.get("id"),
                "saved_at": _format_dt(saved.get("updated_at") or saved.get("created_at")),
                "extra_tax_indices": infer_otro_impuesto_indices(filas),
                "odoo_profile": profile,
                "template_id": template_id,
            }
            company_id = _company_id_from_process(process_row)
            purchase_summary = _stamp_company(
                enrich_rows_with_purchase_data(
                    filas, fetch_candidates=False, company_id=company_id
                ),
                process_row,
            )
            t_enrich = time.perf_counter()
            sanitize_inflated_line_amounts(filas)
            etiqueta_opts = _etiqueta_options(filas)
            logger.warning(
                "timing load_process_rows pn=%s path=saved reason=ok conversion_id=%s "
                "profile=%s template_id=%s rows=%s mysql=%.0fms lookup=%.0fms "
                "remap=%.0fms attach=%.0fms enrich=%.0fms total=%.0fms",
                process_number,
                saved.get("id"),
                profile,
                template_id,
                len(filas),
                (t_mysql - t0) * 1000,
                (t_lookup - t_mysql) * 1000,
                (t_remap - t_lookup) * 1000,
                (t_attach - t_remap) * 1000,
                (t_enrich - t_attach) * 1000,
                (time.perf_counter() - t0) * 1000,
            )
            return (filas, etiqueta_opts, purchase_summary, "saved", conversion_meta)

        reason = "no_saved_conversion" if not saved else "saved_empty_rows"
    else:
        t_lookup = t_mysql
        reason = "regenerate_flag" if regenerate else "no_process_id"

    t_before_parse = time.perf_counter()
    filas, etiqueta_opts, purchase_summary = parse_process_json(
        process_number,
        empresa=empresa,
        excel_user=excel_user,
        excel_company_id=excel_company_id,
        apply_purchase=False,
    )
    t_parse = time.perf_counter()
    _strip_empty_extra_otro_impuesto_slots(filas)
    purchase_summary = _stamp_company(
        _take_deferred_purchase(filas, purchase_summary), process_row
    )
    logger.warning(
        "timing load_process_rows pn=%s path=generated reason=%s "
        "profile=%s template_id=%s process_id=%s rows=%s excel_user=%s "
        "mysql=%.0fms lookup=%.0fms parse=%.0fms total=%.0fms",
        process_number,
        reason,
        profile,
        template_id,
        process_id,
        len(filas or []),
        excel_user,
        (t_mysql - t0) * 1000,
        (t_lookup - t_mysql) * 1000,
        (t_parse - t_before_parse) * 1000,
        (time.perf_counter() - t0) * 1000,
    )
    return (filas, etiqueta_opts, purchase_summary, "generated", conversion_meta)


def load_process_rows(
    process_number: str,
    empresa: Optional[str] = None,
    regenerate: bool = False,
    *,
    excel_user: bool = False,
    excel_company_id: Optional[int] = None,
) -> Tuple[List[Dict[str, Any]], List[str], Dict[str, Any], str, Optional[Dict[str, Any]]]:
    """Borde HTTP / MCP: lee el perfil del request y delega en load_session."""
    from facturia_matching.odoo.env import current_odoo_profile

    return load_session(
        process_number,
        current_odoo_profile(),
        empresa,
        regenerate,
        excel_user=excel_user,
        excel_company_id=excel_company_id,
    )
