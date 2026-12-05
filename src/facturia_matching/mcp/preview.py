"""Build a human-readable matching preview from proceso rows."""

from __future__ import annotations

import re
from collections import OrderedDict
from typing import Any, Dict, List, Mapping, Optional, Tuple

_MONTO_SLOT_RE = re.compile(r"^otros_impuestos_(\d+)_monto$")

DESTINATION_ODOO = "odoo"
DESTINATION_EXCEL = "excel"
DESTINATION_HOLISTOR = "holistor"
DESTINATIONS = (DESTINATION_ODOO, DESTINATION_EXCEL, DESTINATION_HOLISTOR)

_DEST_ALIASES = {
    "pepe": DESTINATION_EXCEL,
    "sheet": DESTINATION_EXCEL,
    "sheets": DESTINATION_EXCEL,
    "gastos": DESTINATION_EXCEL,
    "google": DESTINATION_EXCEL,
    "holistor": DESTINATION_HOLISTOR,
    "asiento": DESTINATION_HOLISTOR,
    "asientos": DESTINATION_HOLISTOR,
}


def normalize_destination(raw: Optional[str]) -> str:
    """Map user/tool input to odoo | excel | holistor (default odoo)."""
    v = (raw or DESTINATION_ODOO).strip().lower()
    v = _DEST_ALIASES.get(v, v)
    if v not in DESTINATIONS:
        raise ValueError(
            f"destination inválido: {raw!r}. Usá odoo, excel (pepe) o holistor."
        )
    return v


def browse_process_overview(
    rows: List[dict],
    *,
    process_number: str,
) -> Dict[str, Any]:
    """Resumen neutro (sin gaps ni destino) para mostrar antes de elegir cierre."""
    items: List[Dict[str, Any]] = []
    for idx, group in _group_rows(rows).items():
        first = group[0] if group else {}
        items.append(
            {
                "comprobante_idx": idx,
                "numero": _display_doc(_s(first, "l10n_latam_document_number")),
                "fecha": _display_date(_s(first, "invoice_date")),
                "proveedor": _s(first, "partner_id") or None,
                "cuit": _s(first, "CUIT", "cuit", "cuit_proveedor", "vat") or None,
                "total_fac": _s(first, "__fac_total", "total") or None,
            }
        )
    return {
        "process_number": str(process_number),
        "comprobante_count": len(items),
        "comprobantes": items,
    }


def destination_choices(
    *,
    process_number: Optional[str] = None,
    overview: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Menú de cierre. No asume Odoo ni Holistor. Con overview: mostrá resumen y preguntá."""
    out: Dict[str, Any] = {
        "ok": True,
        "needs_destination": True,
        "message": (
            "Mostrá el resumen de comprobantes (si viene) y preguntá el destino: "
            "borrador en Odoo, CSV, planilla u holistor. No asumas un destino. "
            "Después llamá preview_invoice_match con ese destination."
        ),
        "next_step": (
            "Mostrá el resumen al contador y preguntá el destino "
            "(odoo, csv, planilla u holistor). "
            "Con la elección, llamá preview_invoice_match(process_number=..., destination=...). "
            "Si ya dijo el destino en el pedido, usalo sin preguntar."
        ),
        "options": [
            {
                "id": "odoo",
                "label": "Borrador en Odoo",
                "destination": DESTINATION_ODOO,
                "tool": "import_odoo_draft",
            },
            {
                "id": "csv",
                "label": "CSV",
                "destination": DESTINATION_EXCEL,
                "tool": "export_csv",
            },
            {
                "id": "planilla",
                "label": "Planilla",
                "destination": DESTINATION_EXCEL,
                "tool": "append_gastos_sheet",
            },
            {
                "id": "holistor",
                "label": "Holistor",
                "destination": DESTINATION_HOLISTOR,
                "tool": "armar_asiento_holistor",
            },
        ],
    }
    pn = str(process_number or "").strip()
    if pn:
        out["process_number"] = pn
    if overview:
        out["summary"] = dict(overview)
        out["row_count"] = int(overview.get("comprobante_count") or 0)
    return out


def parse_destination_choice(raw: Optional[str]) -> Tuple[str, str]:
    """(destination, tool de cierre). Vacío pide el menú."""
    v = (raw or "").strip().lower()
    if not v:
        raise ValueError("ask")
    if v == "csv":
        return DESTINATION_EXCEL, "export_csv"
    if v in ("planilla",):
        return DESTINATION_EXCEL, "append_gastos_sheet"
    dest = normalize_destination(v)
    if dest == DESTINATION_ODOO:
        return dest, "import_odoo_draft"
    if dest == DESTINATION_HOLISTOR:
        return dest, "armar_asiento_holistor"
    if v in ("sheet", "sheets"):
        return dest, "append_gastos_sheet"
    return dest, "export_csv"


def next_step_after_confirm(destination: str) -> str:
    dest = normalize_destination(destination)
    if dest == DESTINATION_EXCEL:
        return (
            "Llamá export_csv(confirmation_token=...) y/o "
            "append_gastos_sheet(confirmation_token=...) para cerrar como en la UI Excel/Pepe."
        )
    if dest == DESTINATION_HOLISTOR:
        return (
            "Llamá armar_asiento_holistor(preview_id=...) "
            "para armar el Excel de Útiles → Importar → Asiento. "
            "Pasale el link del Excel (ahí sí: 'Abrí el link para descargar el Excel'); "
            "antes hablá de armar el asiento. "
            "No uses confirm_invoice_preview en Holistor."
        )
    return (
        "Llamá import_odoo_draft(confirmation_token=...). Solo crea borrador en Odoo."
    )


def _s(row: dict, *keys: str) -> str:
    for k in keys:
        v = row.get(k)
        if v is None:
            continue
        t = str(v).strip()
        if t:
            return t
    return ""


def _comp_idx(row: dict) -> int:
    raw = row.get("__comprobante_idx")
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


def _group_rows(rows: List[dict]) -> "OrderedDict[int, List[dict]]":
    groups: "OrderedDict[int, List[dict]]" = OrderedDict()
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        idx = _comp_idx(row)
        groups.setdefault(idx, []).append(row)
    return groups


def index_options(opts: Any) -> Dict[str, str]:
    """Map option id → name (same shape as UI combobox options)."""
    out: Dict[str, str] = {}
    if not isinstance(opts, list):
        return out
    for opt in opts:
        if isinstance(opt, dict) and opt.get("id") is not None:
            oid = str(opt["id"]).strip()
            if not oid:
                continue
            name = str(opt.get("name") or opt.get("label") or "").strip()
            out[oid] = name
        elif isinstance(opt, (str, int)):
            out[str(opt)] = str(opt)
    return out


def format_catalog_ref(raw: Any, id_to_name: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """UI-style label: ``Nombre (id)`` when the catalog has a name (see JS ``optionLabel``)."""
    key = str(raw or "").strip()
    if not key:
        return None
    name = ""
    if id_to_name:
        name = str(id_to_name.get(key) or "").strip()
    if name and name != key:
        return f"{name} ({key})"
    return key


def build_label_indexes(options: Optional[Mapping[str, Any]]) -> Dict[str, Dict[str, str]]:
    opts = options if isinstance(options, Mapping) else {}
    return {
        "proveedores": index_options(opts.get("proveedores")),
        "productos": index_options(opts.get("productos")),
        "cuentas": index_options(opts.get("cuentas")),
        "journals": index_options(opts.get("journals")),
        "document_types": index_options(opts.get("document_types")),
    }


def _excel_concepto(row: dict) -> str:
    return _s(row, "__excel_concepto", "concepto", "invoice_line_ids/name")


def _header_gaps_odoo(first: dict, gaps: List[str]) -> Tuple[str, str]:
    partner_id = _s(first, "partner_id")
    doc = _s(first, "l10n_latam_document_number")
    date = _s(first, "invoice_date")
    journal_id = _s(first, "journal_id")
    if not partner_id:
        gaps.append("Sin proveedor Odoo (partner_id)")
    if not doc:
        gaps.append("Sin número de comprobante")
    if not date:
        gaps.append("Sin fecha")
    if not journal_id:
        gaps.append("Sin diario")
    return partner_id, journal_id


def _header_gaps_excel(first: dict, gaps: List[str]) -> Tuple[str, str]:
    partner_id = _s(
        first,
        "partner_id",
        "__excel_proveedor",
        "Nombre de Proveedor",
    )
    doc = _s(first, "l10n_latam_document_number")
    date = _s(first, "invoice_date")
    if not partner_id:
        gaps.append("Sin proveedor (padrón Excel)")
    if not doc:
        gaps.append("Sin número de comprobante")
    if not date:
        gaps.append("Sin fecha")
    return partner_id, ""


def _header_gaps_holistor(first: dict, gaps: List[str]) -> Tuple[str, str]:
    partner_id = _s(
        first,
        "partner_id",
        "__excel_proveedor",
        "Nombre de Proveedor",
    )
    doc = _s(first, "l10n_latam_document_number")
    date = _s(first, "invoice_date")
    if not partner_id:
        gaps.append("Sin proveedor")
    if not doc:
        gaps.append("Sin número de comprobante")
    if not date:
        gaps.append("Sin fecha")
    return partner_id, ""


def _line_gaps_for_destination(
    row: dict,
    *,
    destination: str,
    products: Mapping[str, str],
    accounts: Mapping[str, str],
) -> Tuple[Dict[str, Any], List[str]]:
    label = _s(row, "invoice_line_ids/name")
    product_id = _s(row, "invoice_line_ids/product_id", "__excel_producto")
    account_id = _s(row, "invoice_line_ids/account_id")
    concepto = _excel_concepto(row)
    product = format_catalog_ref(product_id, products) if product_id else None
    account = format_catalog_ref(account_id, accounts) if account_id else None
    qty = _s(row, "invoice_line_ids/quantity", "__fac_item_cantidad")
    price = _s(row, "invoice_line_ids/price_unit")
    iva_pct = _s(row, "iva_pct")
    line_gaps: List[str] = []

    if destination == DESTINATION_ODOO:
        # Producto se muestra; el alta no lo exige. Cuenta la cubre
        # validate_rows_for_import después de propagar la cabecera.
        pass
    elif destination == DESTINATION_EXCEL:
        if not concepto:
            line_gaps.append("sin concepto")
    elif destination == DESTINATION_HOLISTOR and not account_id:
        # Sin padrón no se frena: el asiento imputa el neto a Mercaderías.
        from facturia_matching.padron.holistor.holistor_asientos import (
            default_mercaderia_cuenta,
        )

        account_id = default_mercaderia_cuenta()
        account = account_id

    line_out = {
        "etiqueta": label or "(sin etiqueta)",
        "producto": product,
        "producto_id": product_id or None,
        "concepto": concepto or None,
        "cuenta": account,
        "cuenta_id": account_id or None,
        "cantidad": qty or None,
        "precio_unitario": price or None,
        "iva_pct": iva_pct or None,
        "iva_monto": _s(row, "iva_monto") or None,
        "ok": not line_gaps,
    }
    return line_out, line_gaps


def _display_date(raw: str) -> Optional[str]:
    if not raw:
        return None
    from facturia_matching.infra.normalization import normalize_date_ddmmyyyy

    shown = normalize_date_ddmmyyyy(raw)
    return shown or None


def _display_doc(raw: str) -> Optional[str]:
    if not raw:
        return None
    from facturia_matching.infra.normalization import normalize_comprobante_number

    shown = normalize_comprobante_number(raw)
    return shown or None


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


def _otros_snapshot(group: List[dict]) -> Tuple[List[Dict[str, Any]], List[str]]:
    from facturia_matching.core.amounts import (
        missing_fac_otros_assignments,
        otros_impuesto_label_key,
        otros_impuesto_monto_key,
    )

    items: List[Dict[str, Any]] = []
    rows = [r for r in group if isinstance(r, dict)]
    for row in rows:
        for n in range(1, 21):
            lab = str(row.get(otros_impuesto_label_key(n)) or "").strip()
            monto = str(row.get(otros_impuesto_monto_key(n)) or "").strip()
            if not lab and not monto:
                continue
            items.append({"slot": n, "impuesto": lab or None, "monto": monto or None})
    return items, missing_fac_otros_assignments(rows)


def otros_names_from_options(options: Optional[Mapping[str, Any]]) -> List[str]:
    """Nombres del catálogo Otros impuestos (`GET /api/options`)."""
    raw = options.get("otros_impuestos_options") if isinstance(options, Mapping) else None
    names: List[str] = []
    if not isinstance(raw, list):
        return names
    for item in raw:
        if isinstance(item, str):
            name = item.strip()
        elif isinstance(item, dict):
            name = str(item.get("name") or item.get("id") or "").strip()
        else:
            name = ""
        if name:
            names.append(name)
    return names


def otros_candidates(catalog: List[str], query: str = "", limit: int = 30) -> List[str]:
    """Nombres del desplegable que contienen todas las palabras de query."""
    names = [str(name).strip() for name in catalog if str(name or "").strip()]
    cap = max(1, int(limit or 30))
    tokens = [part for part in str(query or "").casefold().split() if part]
    if not tokens:
        return names[:cap]
    hits = [name for name in names if all(token in name.casefold() for token in tokens)]
    return hits[:cap]


def canonical_otros_label(raw: str, catalog: List[str]) -> Optional[str]:
    want = str(raw or "").strip()
    if not want:
        return None
    for name in catalog:
        if str(name).strip().casefold() == want.casefold():
            return str(name).strip()
    return None


def _slot_from_monto_key(raw: Any) -> Optional[int]:
    key = str(raw or "").strip()
    if key == "otros_impuestos_monto":
        return 1
    match = _MONTO_SLOT_RE.match(key)
    return int(match.group(1)) if match else None


def _row_with_monto(group: List[dict], slot: int) -> Optional[dict]:
    from facturia_matching.core.amounts import otros_impuesto_monto_key

    key = otros_impuesto_monto_key(slot)
    for row in group:
        if isinstance(row, dict) and str(row.get(key) or "").strip():
            return row
    if group and isinstance(group[0], dict):
        return group[0]
    return None


def otros_slot_for_label(
    group: List[dict],
    line: int,
    label: str,
) -> Tuple[Optional[dict], Optional[int], Optional[str]]:
    """Fila + slot cuyo monto FacturIA cubre este label. Error si no corresponde."""
    from facturia_matching.core.amounts import (
        FAC_AMOUNT_LABELS,
        amount_key_for_odoo_label,
        missing_fac_otros_assignments,
        parse_amount,
    )

    want = amount_key_for_odoo_label(label)
    if not want:
        return (
            None,
            None,
            "Ese nombre no cubre IIBB, percepción IVA ni impuesto interno.",
        )
    if line < 1 or line > len(group):
        return None, None, f"line fuera de rango (1..{len(group)})"
    missing = set(missing_fac_otros_assignments(group))
    first = group[0] if group else {}
    percs = first.get("__fac_percepciones") if isinstance(first, dict) else None
    if not isinstance(percs, list) or not percs:
        return None, None, "Esta factura no trae percepciones FacturIA para asignar."
    target = group[line - 1]
    found_other_line = False
    for perc in percs:
        if not isinstance(perc, dict):
            continue
        monto = parse_amount(perc.get("monto"))
        if monto is None or monto <= 0:
            continue
        key = str(perc.get("amount_key") or "")
        human = FAC_AMOUNT_LABELS.get(key, key)
        if key != want or human not in missing:
            continue
        slot = _slot_from_monto_key(perc.get("ui_monto_key"))
        if not slot:
            continue
        holder = _row_with_monto(group, slot)
        if holder is not target:
            found_other_line = True
            continue
        return target, slot, None
    if found_other_line:
        return None, None, "El monto de ese impuesto está en otra línea. Pasá ese line."
    return None, None, "No hay un monto FacturIA pendiente para ese impuesto."


def normalize_rows_for_odoo_import(rows: List[dict]) -> List[dict]:
    """Misma normalización que la UI antes de importar: fecha DD/MM/YYYY y número AFIP."""
    from facturia_matching.infra.normalization import (
        normalize_comprobante_number,
        normalize_date_ddmmyyyy,
    )

    out: List[dict] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        cur = dict(row)
        for key in ("invoice_date", "invoice_date_due"):
            raw = cur.get(key)
            if raw is None or not str(raw).strip():
                continue
            cur[key] = normalize_date_ddmmyyyy(raw)
        doc = cur.get("l10n_latam_document_number")
        if doc is not None and str(doc).strip():
            cur["l10n_latam_document_number"] = normalize_comprobante_number(doc)
        out.append(cur)
    return out


def build_match_preview(
    rows: List[dict],
    *,
    process_number: str,
    odoo_profile: str = "default",
    destination: str = DESTINATION_ODOO,
    source: Optional[str] = None,
    options: Optional[Mapping[str, Any]] = None,
    label_indexes: Optional[Mapping[str, Mapping[str, str]]] = None,
) -> Dict[str, Any]:
    """Summarize matches + gaps for ChatGPT to show the accountant."""
    dest = normalize_destination(destination)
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
                "subtotal_fac": subtotal or None,
                "iva_monto_fac": iva or None,
                "total_fac": total or None,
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
    ask = (
        "Mostrá este resumen al contador con los nombres (id entre paréntesis), "
        "como en la UI de matching, y preguntá si los datos son correctos. "
        "Si dice que sí, llamá confirm_invoice_preview con el preview_id. "
        "Si hay que corregir algo, pedí el cambio y volvé a preview_invoice_match. "
        f"Destino: {dest}. {next_step_after_confirm(dest)} "
        "Nunca llames un tool de cierre sin confirmation_token."
    )
    if dest == DESTINATION_HOLISTOR and not all_gaps:
        from facturia_matching.padron.holistor.holistor_asientos import (
            default_iva_cuenta,
            default_mercaderia_cuenta,
            default_proveedores_cuenta,
        )

        ask = (
            "No le preguntes cuentas, CUIT ni tipo. El pedido ya es el OK. "
            "No ofrezcas cuentas por proveedor ni una cuenta general. "
            "No llames confirm_invoice_preview (Holistor no lo usa). "
            "El plan de cuentas es la empresa Holistor (integraciones Sheets de FacturIA), "
            "no la de la sesión. Al contador hablale en español: no menciones "
            "needs_empresa ni needs_plan. La palabra descargar / download solo va "
            "al dar el link del Excel; antes hablá de armar el asiento. Si no dijo el plan, armar_asiento_holistor(preview_id=...) "
            "no arma el Excel y trae decir: decile solo eso y la lista, y reintentá "
            "cuando elija (o llamá select_holistor_plan). "
            "Si el contador dice que el plan usado es incorrecto o pide listar planes, "
            "llamá list_holistor_planes(empresa=...) y ofrecé cambiarlo con select_holistor_plan. "
            "Si pide agregar el plan de otra empresa o la empresa no existe, NO busques cuentas "
            "ni pidas CSV: llamá list_holistor_planes(empresa=...) y pasale configure_url con "
            "el nombre obligatorio plan_cuentas_{empresa}. Si la empresa ya tiene plan, ofrecé el existente. "
            "Usá cuentas_sistema_detalle y cuentas_frecuentes de select_holistor_plan sin buscar "
            "palabra por palabra; si hace falta buscar cuentas extra, usá "
            "search_holistor_cuenta(queries=[...], empresa=...) en una sola llamada. "
            "Sin padrón el neto va a Mercaderías del plan elegido "
            f"({default_mercaderia_cuenta()}), el IVA a {default_iva_cuenta()} "
            f"y el total a Proveedores ({default_proveedores_cuenta()}). "
            "Si el subtotal y el IVA están en 0 y hay total, es factura B: "
            "seguí igual, el total va entero al gasto. "
            "En este turno, con la empresa ya elegida: "
            "UNA sola llamada armar_asiento_holistor(preview_id=...) sin year_month "
            "(todos los meses en un Excel y un solo download_url). "
            "PROHIBIDO llamar una vez por mes o armar una tabla con Bajar por mes. "
            "year_month=YYYY-MM solo si el contador pide un mes. "
            "Decí que estás armando el asiento. "
            "Mostrá lines, totales y el único link (\"Abrí el link para descargar el Excel\"). "
            "En el chat, cada cuenta es código (cuenta_nombre), "
            "por ejemplo 1.1.5.01.000 (Mercaderías). "
            "El Excel no lleva esos paréntesis."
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
        "source": source,
        "comprobante_count": len(comprobantes),
        "comprobantes": comprobantes,
        "gaps": all_gaps,
        "ready_for_export": ready_all,
        "ready_for_draft_import": ready_all,
        "ask_user": ask,
    }
