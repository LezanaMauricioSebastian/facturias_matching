"""Build a human-readable matching preview from proceso rows."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from facturia_matching.mcp.preview_catalog import (
    _display_date,
    _display_doc,
    _group_rows,
    _s,
    build_label_indexes,
    format_catalog_ref,
)
from facturia_matching.mcp.preview_destinations import (
    DESTINATION_EXCEL,
    DESTINATION_HOLISTOR,
    DESTINATION_ODOO,
    next_step_after_confirm,
    normalize_destination,
)
from facturia_matching.mcp.preview_gaps import (
    _header_gaps_excel,
    _header_gaps_holistor,
    _header_gaps_odoo,
    _line_gaps_for_destination,
)
from facturia_matching.mcp.preview_otros import _otros_snapshot
from facturia_matching.mcp.preview_table import (
    _comprobante_cuenta,
    build_comprobantes_tabla,
    normalize_vista,
)


def _oc_name(group: List[dict]) -> str:
    for row in group:
        selected = _s(row, "__selected_oc_name")
        if selected:
            return selected
    names: List[str] = []
    for row in group:
        name = _s(row, "__oc_name")
        if name and name not in names:
            names.append(name)
    return ", ".join(names)


def build_match_preview(
    rows: List[dict],
    *,
    process_number: str,
    odoo_profile: str = "default",
    destination: str = DESTINATION_ODOO,
    source: Optional[str] = None,
    options: Optional[Mapping[str, Any]] = None,
    label_indexes: Optional[Mapping[str, Mapping[str, str]]] = None,
    vista: Optional[str] = None,
) -> Dict[str, Any]:
    """Summarize matches + gaps for ChatGPT to show the accountant."""
    dest = normalize_destination(destination)
    vista_mode = normalize_vista(vista)
    indexes = dict(label_indexes) if label_indexes else build_label_indexes(options)
    partners = indexes.get("proveedores") or {}
    products = indexes.get("productos") or {}
    accounts = indexes.get("cuentas") or {}
    journals = indexes.get("journals") or {}
    doc_types = indexes.get("document_types") or {}

    groups = _group_rows(rows)
    comprobantes: List[Dict[str, Any]] = []
    all_gaps: List[str] = []

    for idx, group in groups.items():
        # Odoo importa con cabecera propagada (cuenta de la 1ª fila en el resto).
        shown = group
        if dest == DESTINATION_ODOO:
            from facturia_matching.odoo.import_.rows import propagate_invoice_headers

            shown = propagate_invoice_headers(group)
        first = shown[0]
        gaps: List[str] = []
        if dest == DESTINATION_EXCEL:
            partner_id, journal_id = _header_gaps_excel(first, gaps)
        elif dest == DESTINATION_HOLISTOR:
            partner_id, journal_id = _header_gaps_holistor(first, gaps)
        else:
            partner_id, journal_id = _header_gaps_odoo(first, gaps)
            from facturia_matching.odoo.import_.rows import validate_rows_for_import

            import_err = validate_rows_for_import(shown)
            if import_err and import_err not in gaps:
                gaps.append(import_err)

        partner = format_catalog_ref(partner_id, partners) if partner_id else None
        if dest != DESTINATION_ODOO and partner_id and not partner:
            partner = partner_id
        cuit = _s(first, "CUIT", "cuit", "cuit_proveedor", "vat")
        doc = _display_doc(_s(first, "l10n_latam_document_number"))
        doc_type_id = _s(first, "l10n_latam_document_type_id")
        doc_type = format_catalog_ref(doc_type_id, doc_types) if doc_type_id else None
        if not doc_type:
            doc_type = _s(first, "__doc_type_label", "tipo_comprobante", "tipo") or None
        date = _display_date(_s(first, "invoice_date"))
        due = _display_date(_s(first, "invoice_date_due"))
        journal = format_catalog_ref(journal_id, journals) if journal_id else None
        subtotal = _s(first, "__fac_subtotal")
        iva = _s(first, "__fac_iva_monto")
        total = _s(first, "__fac_total", "total") or _s(first, "invoice_line_ids/price_unit")
        oc = _oc_name(shown) or None
        otros_items, otros_missing = _otros_snapshot(shown)

        lines_out: List[Dict[str, Any]] = []
        for i, row in enumerate(shown):
            line_out, line_gaps = _line_gaps_for_destination(
                row, destination=dest, products=products, accounts=accounts
            )
            if line_gaps:
                gaps.append(f"Línea {i + 1}: {', '.join(line_gaps)}")
            lines_out.append(line_out)

        ready = len(gaps) == 0
        if gaps:
            all_gaps.extend([f"Comprobante {idx}: {g}" for g in gaps])

        cuenta_preview = None
        if lines_out:
            cuenta_preview = lines_out[0].get("cuenta") or lines_out[0].get("cuenta_id")
        if not cuenta_preview:
            cuenta_preview = _comprobante_cuenta(first) or None

        comprobantes.append(
            {
                "comprobante_idx": idx,
                "numero": doc or None,
                "tipo": doc_type or None,
                "tipo_id": doc_type_id or None,
                "fecha": date or None,
                "vencimiento": due,
                "cuit": cuit or None,
                "proveedor": partner,
                "proveedor_id": partner_id or None,
                "diario": journal,
                "diario_id": journal_id or None,
                "oc": oc,
                "neto": subtotal or None,
                "iva": iva or None,
                "subtotal_fac": subtotal or None,
                "iva_monto_fac": iva or None,
                "total_fac": total or None,
                "cuenta": cuenta_preview,
                "otros_impuestos": otros_items,
                "otros_faltantes": otros_missing,
                "lineas": lines_out,
                "gaps": gaps,
                "ready_for_export": ready,
                # Alias legacy (Odoo-centric name) — mismos tests / callers.
                "ready_for_draft_import": ready,
            }
        )

    ready_all = bool(comprobantes) and all(c["ready_for_export"] for c in comprobantes)
    table = build_comprobantes_tabla(comprobantes, vista=vista_mode)
    ask = (
        "Mostrá summary.tabla_markdown al contador "
        f"(vista={vista_mode}; por mes default, plano=CSV) con los "
        "nombres (id entre paréntesis), como en la UI de matching, y preguntá "
        "si los datos son correctos. "
        "Si pide la otra vista, volvé a preview_invoice_match con vista=mes|plano. "
        "Si dice que sí, llamá confirm_invoice_preview con el preview_id. "
        "Si hay que corregir algo, pedí el cambio y volvé a preview_invoice_match. "
        f"Destino: {dest}. {next_step_after_confirm(dest)} "
        "Nunca llames un tool de cierre sin confirmation_token."
    )
    if dest == DESTINATION_HOLISTOR and not all_gaps:
        from facturia_matching.padron.holistor.holistor_asientos import default_iva_cuenta, default_mercaderia_cuenta, default_proveedores_cuenta

        ask = (
            "PRIMERO mostrá summary.tabla_markdown al contador "
            f"(vista={vista_mode}: mes=secciones por mes con filas reales; "
            "plano=tabla estilo CSV). PROHIBIDO un conteo por mes. "
            "Si pide la otra vista: preview_invoice_match(..., vista=\"mes\"|\"plano\"). "
            "Preguntá si hay que reclasificar algo (ej. honorarios a otra cuenta). "
            "Si no clasifica, no pasa nada. "
            "Si marca filas: search_holistor_cuenta + assign_comprobante_cuenta"
            "(preview_id, comprobante_idx o comprobante_idxs, cuenta_cod, "
            "cuenta_nombre). Eso pisa invoice_line_ids/account_id y cuenta_cod "
            "en esas filas (el asiento las toma). "
            "No llames confirm_invoice_preview (Holistor no lo usa). "
            "No ofrezcas una cuenta por proveedor ni una cuenta general si no lo pidió. "
            "El plan de cuentas es la empresa Holistor (integraciones Sheets), "
            "no la de la sesión. Al contador hablale en español: no menciones "
            "needs_empresa ni needs_plan. La palabra descargar / download solo va "
            "al dar el link del Excel; antes hablá de armar el asiento. Si no dijo "
            "el plan, armar_asiento_holistor(preview_id=...) no arma el Excel y "
            "trae decir: decile solo eso y la lista, y reintentá cuando elija "
            "(o llamá select_holistor_plan). "
            "Si el contador dice que el plan usado es incorrecto o pide listar planes, "
            "llamá list_holistor_planes(empresa=...) y ofrecé cambiarlo con "
            "select_holistor_plan. "
            "Si pide agregar el plan de otra empresa o la empresa no existe, NO busques "
            "cuentas ni pidas CSV: llamá list_holistor_planes(empresa=...) y pasale "
            "configure_url con el nombre obligatorio plan_cuentas_{empresa}. "
            "Usá cuentas_sistema_detalle y cuentas_frecuentes de select_holistor_plan. "
            "Sin padrón el neto va a Mercaderías "
            f"({default_mercaderia_cuenta()}), el IVA a {default_iva_cuenta()} "
            f"y el total a Proveedores ({default_proveedores_cuenta()}). "
            "Si el subtotal y el IVA están en 0 y hay total, es factura B. "
            "Cuando el contador OK (con o sin reclasificar): UNA sola llamada "
            "armar_asiento_holistor(preview_id=...) sin year_month "
            "(todos los meses en un Excel y un solo download_url corto). "
            "PROHIBIDO llamar una vez por mes o armar una tabla con Bajar por mes. "
            "year_month=YYYY-MM solo si el contador pide un mes. "
            "Mostrá lines, totales y el único link como "
            "[Descargar Excel](<download_url>) (nunca la URL cruda). "
            "En el chat, cada cuenta es código (cuenta_nombre). "
            "El Excel no lleva esos paréntesis. "
            "Pendiente: asientos completamente separados por categoría "
            "(hoy distintas cuentas van en el mismo asiento mensual)."
        )
    elif all_gaps:
        ask = (
            "Hay gaps de matching. Listalos al contador y preguntá cómo resolverlos "
            "(o si quiere exportar/importar igual). " + ask
        )

    return {
        "process_number": str(process_number),
        "odoo_profile": odoo_profile or "default",
        "destination": dest,
        "vista": vista_mode,
        "source": source,
        "comprobante_count": len(comprobantes),
        "comprobantes": comprobantes,
        "tabla_markdown": table["tabla_markdown"],
        "filas_mostradas": table["filas_mostradas"],
        "filas_omitidas": table["filas_omitidas"],
        "totales": table["totales"],
        "meses": table["meses"],
        "por_mes": table["por_mes"],
        "vistas_disponibles": table["vistas_disponibles"],
        "mostrar": table["mostrar"],
        "gaps": all_gaps,
        "ready_for_export": ready_all,
        "ready_for_draft_import": ready_all,
        "ask_user": ask,
    }
