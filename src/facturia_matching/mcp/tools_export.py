"""MCP finalize tools for Excel/Pepe and Holistor (parity with matching UI)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from facturia_matching.mcp.api_client import MatchingApiError
from facturia_matching.mcp.confirm import ConfirmationError
from facturia_matching.mcp.preview_destinations import (
    DESTINATION_EXCEL,
    DESTINATION_HOLISTOR,
    DESTINATION_ODOO,
)
from facturia_matching.padron.excel.pepe_schema import (
    PEPE_GASTOS_COLUMNS,
    month_name_es_from_date,
    pepe_gastos_values,
)


def _api():
    from facturia_matching.mcp import server as _srv

    return _srv._api()


def _err(exc: Exception) -> Dict[str, Any]:
    from facturia_matching.mcp import server as _srv

    return _srv._err(exc)


class _StoreProxy:
    def __getattr__(self, name: str):
        from facturia_matching.mcp import server as _srv

        return getattr(_srv._store, name)


_store = _StoreProxy()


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
    try:
        return int(row.get("__comprobante_idx") or 0)
    except (TypeError, ValueError):
        return 0


def _header_row(rows: list, row: dict) -> dict:
    """First row of the same comprobante (cabecera FacturIA)."""
    idx = _comp_idx(row)
    for candidate in rows or []:
        if isinstance(candidate, dict) and _comp_idx(candidate) == idx:
            return candidate
    return row


def _pepe_monto(row: dict) -> Any:
    for key in (
        "__fac_subtotal",
        "invoice_line_ids/price_unit",
        "monto",
    ):
        raw = row.get(key)
        if raw is not None and str(raw).strip():
            return raw
    qty = _s(row, "invoice_line_ids/quantity", "__fac_item_cantidad")
    price = _s(row, "invoice_line_ids/price_unit")
    if qty and price:
        try:
            return float(str(qty).replace(".", "").replace(",", ".")) * float(
                str(price).replace(".", "").replace(",", ".")
            )
        except ValueError:
            pass
    return ""


def proceso_rows_to_pepe_records(rows: list) -> List[Dict[str, Any]]:
    """Map matching-UI excel_user rows → pepe_gastos_values records."""
    out: List[Dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        header = _header_row(rows, row)
        fecha = _s(row, "invoice_date") or _s(header, "invoice_date")
        fecha_pago = _s(row, "invoice_date_due") or _s(header, "invoice_date_due")
        proveedor = (
            _s(row, "partner_id", "__excel_proveedor", "Nombre de Proveedor")
            or _s(header, "partner_id", "__excel_proveedor", "Nombre de Proveedor")
        )
        concepto = _s(row, "__excel_concepto", "concepto", "invoice_line_ids/name")
        out.append(
            {
                "mes": _s(row, "__pepe_mes") or month_name_es_from_date(fecha),
                "sucursal": _s(row, "__pepe_sucursal"),
                "proveedor": proveedor,
                "proveedor_match": proveedor,
                "concepto": concepto,
                "fecha": fecha,
                "monto": _pepe_monto(row),
                "fecha_pago": fecha_pago,
                "mes_pago": _s(row, "__pepe_mes_pago")
                or month_name_es_from_date(fecha_pago),
                "forma_pago": _s(row, "__excel_forma_pago")
                or _s(header, "__excel_forma_pago"),
                "categoria": _s(row, "__excel_categoria")
                or _s(header, "__excel_categoria"),
                "observacion": _s(row, "__pepe_observacion"),
                "estado_deuda": _s(row, "__pepe_estado_deuda") or "Pagado",
            }
        )
    return out


def proceso_rows_to_pepe_lists(rows: list) -> List[List[str]]:
    return [pepe_gastos_values(r) for r in proceso_rows_to_pepe_records(rows)]


def _rows_from_rec(rec) -> list:
    from facturia_matching.mcp.tools_confirm import confirmed_process_rows

    return confirmed_process_rows(rec)


def tool_export_csv(confirmation_token: str) -> Dict[str, Any]:
    """
    Tras confirm: genera CSV como Descargar CSV de la UI.
    destination=odoo → POST /api/csv (layout import Odoo).
    destination=excel → layout Gastos Pepe (12 columnas).
    Requiere confirmation_token.
    """
    try:
        rec = _store.consume_for_import(
            confirmation_token,
            allowed_destinations=(DESTINATION_ODOO, DESTINATION_EXCEL),
        )
    except ConfirmationError as exc:
        return _err(exc)

    dest = str(getattr(rec, "destination", None) or DESTINATION_ODOO)
    try:
        rows = _rows_from_rec(rec)
    except ConfirmationError as exc:
        return _err(exc)
    except MatchingApiError as exc:
        return {
            "ok": False,
            "error": f"No se pudo recargar el proceso: {exc}",
            "process_number": rec.process_number,
        }

    if dest == DESTINATION_EXCEL:
        pepe_rows = proceso_rows_to_pepe_lists(rows)
        lines = [",".join(PEPE_GASTOS_COLUMNS)]
        for cells in pepe_rows:
            lines.append(",".join(f'"{c.replace(chr(34), chr(34)+chr(34))}"' for c in cells))
        csv_text = "\ufeff" + "\r\n".join(lines) + "\r\n"
        return {
            "ok": True,
            "destination": dest,
            "process_number": rec.process_number,
            "format": "pepe_gastos_csv",
            "columns": list(PEPE_GASTOS_COLUMNS),
            "row_count": len(pepe_rows),
            "csv": csv_text,
            "message": "CSV Pepe listo. El contador puede pegarlo o usá append_gastos_sheet.",
        }

    try:
        csv_text = _api().export_csv(rows)
    except MatchingApiError as exc:
        return _err(exc)
    return {
        "ok": True,
        "destination": DESTINATION_ODOO,
        "process_number": rec.process_number,
        "format": "odoo_import_csv",
        "csv": csv_text,
        "message": "CSV Odoo listo (mismo que Descargar CSV en la UI).",
    }


def tool_append_gastos_sheet(
    confirmation_token: str,
    company_id: int = 0,
    sheet_title: str = "",
    sheet_gid: str = "",
    id_template: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Tras confirm (destination=excel): escribe las filas en el archivo del padrón
    (POST /api/padron-excel/gastos/append), igual que “Enviar al Sheet”.
    Si el archivo es un .xlsx de Drive, queda en ese mismo archivo y pestaña.
    Si no pasás sheet_title/gid, usa gastos_sheet_gid del padrón.
    """
    try:
        rec = _store.consume_for_import(
            confirmation_token, expected_destination=DESTINATION_EXCEL
        )
    except ConfirmationError as exc:
        return _err(exc)

    try:
        rows = _rows_from_rec(rec)
    except ConfirmationError as exc:
        return _err(exc)
    except MatchingApiError as exc:
        return {
            "ok": False,
            "error": f"No se pudo recargar el proceso: {exc}",
            "process_number": rec.process_number,
        }

    pepe_lists = proceso_rows_to_pepe_lists(rows)
    if not pepe_lists:
        return {"ok": False, "error": "No hay filas para enviar al Sheet."}

    cid = int(company_id or 0)
    if not cid and rec.empresa:
        try:
            cid = int(str(rec.empresa).strip())
        except ValueError:
            cid = 0

    try:
        result = _api().append_gastos_sheet(
            pepe_lists,
            company_id=cid,
            sheet_title=sheet_title or "",
            sheet_gid=sheet_gid or "",
            id_template=id_template,
            use_gastos_alias=True,
        )
    except MatchingApiError as exc:
        return _err(exc)

    return {
        "ok": True,
        "destination": DESTINATION_EXCEL,
        "process_number": rec.process_number,
        "appended": result.get("appended"),
        "sheet_title": result.get("sheet_title"),
        "sheet_gid": result.get("sheet_gid"),
        "updated_range": result.get("updated_range"),
        "message": "Filas enviadas al archivo del cliente, en la misma pestaña, debajo de los datos.",
        "result": result,
    }


def tool_download_holistor_asientos(
    confirmation_token: str = "",
    preview_id: str = "",
    year_month: Optional[str] = None,
    numero_asiento: int = 1,
    leyenda: Optional[str] = None,
    empresa: Optional[str] = None,
    plan: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Arma el asiento Holistor del preview y deja un solo link del Excel.
    Este es el tool para armar el asiento (armar_asiento_holistor).

    Por defecto (sin ``year_month``) incluye **todos** los meses del preview
    en un único XLSX (varios asientos / fechas / números). Solo pasá
    ``year_month=YYYY-MM`` si el contador pide un mes explícito.

    Preferí preview_id del preview_invoice_match — Holistor no usa
    confirm_invoice_preview. confirmation_token sigue valiendo si ya lo tenés.
    En Holistor el Importar sigue siendo manual: Útiles → Importar → Asiento.

    Al contador hablale en español y decile que estás armando el asiento.
    Una sola llamada, un solo ``download_url`` corto
    (``/api/holistor/asientos/d/...``). Al dar el link: markdown
    ``[Descargar Excel](<download_url>)`` — NUNCA pegues la URL cruda.
    Si la respuesta trae ``decir``, decile eso y ese markdown.

    ``empresa`` y/o ``plan`` eligen el plan de cuentas (integración Sheets de
    FacturIA). ``plan`` toma precedencia sobre el plan activo de la sesión.
    Si falta o es ambiguo, no se arma el Excel: la respuesta trae la lista y
    ``decir``. Preguntá eso, en español, y reintentá cuando elija.
    """
    pid = (preview_id or "").strip()
    token = (confirmation_token or "").strip()
    rec = None
    rows: list = []
    try:
        if pid:
            rec = _store.get_preview(pid)
            dest = str(getattr(rec, "destination", None) or "")
            if dest != DESTINATION_HOLISTOR:
                raise ConfirmationError(
                    f"Este preview_id es destination={dest or 'odoo'}, no holistor."
                )
            rows = list(rec.rows or [])
            if not rows and getattr(rec, "rows_pending_reload", False):
                rows = _rows_from_rec(rec)
        elif token:
            rec = _store.consume_for_import(
                token, expected_destination=DESTINATION_HOLISTOR
            )
            rows = _rows_from_rec(rec)
        else:
            raise ConfirmationError(
                "Falta preview_id. Tras preview_invoice_match(destination=holistor) "
                "llamá armar_asiento_holistor(preview_id=...). "
                "No uses confirm_invoice_preview en Holistor."
            )
    except ConfirmationError as exc:
        return _err(exc)
    except MatchingApiError as exc:
        return {
            "ok": False,
            "error": f"No se pudo recargar el proceso: {exc}",
            "process_number": getattr(rec, "process_number", None),
        }
    if not rows:
        return {"ok": False, "error": "Sin filas para armar el asiento Holistor."}

    from facturia_matching.mcp.tools_holistor import resolve_holistor_plan_for_mcp

    plan_rec, cid, err = resolve_holistor_plan_for_mcp(empresa=empresa, plan=plan)
    if err is not None or plan_rec is None:
        return err

    chosen_empresa = str(plan_rec.get("empresa") or plan_rec["slug"])
    chosen_plan = str(plan_rec.get("name") or plan_rec["slug"])

    try:
        preview, _raw_json, _ = _api().holistor_asientos(
            rows,
            year_month=year_month,
            numero_asiento=numero_asiento,
            leyenda=leyenda,
            empresa=chosen_empresa,
            plan=chosen_plan,
            company_id=cid,
            fmt="json",
        )
        _pj, xlsx_bytes, ctype = _api().holistor_asientos(
            rows,
            year_month=year_month,
            numero_asiento=numero_asiento,
            leyenda=leyenda,
            empresa=chosen_empresa,
            plan=chosen_plan,
            company_id=cid,
            fmt="xlsx",
        )
    except MatchingApiError as exc:
        return _err(exc)

    raw = xlsx_bytes or b""
    b64 = _api().bytes_as_base64(raw)
    from facturia_matching.mcp.holistor_download import (
        DOWNLOAD_MARKDOWN_HINT,
        aviso_no_loop_por_mes,
        decir_asiento_listo,
        months_from_rows,
        publish_xlsx,
    )
    from facturia_matching.padron.holistor.asientos_export import (
        apply_preview_number_format,
        holistor_asiento_filename,
    )
    from facturia_matching.mcp.session_company import session_company_number_format
    from facturia_matching.persistence.number_format_settings import load_company_number_format

    download_lines = (preview or {}).get("lines") if isinstance(preview, dict) else None
    company_for_fmt = cid
    number_fmt = (
        load_company_number_format(company_for_fmt)
        if company_for_fmt
        else session_company_number_format()
    )
    if isinstance(preview, dict):
        preview = apply_preview_number_format(preview, number_fmt)

    totals = (preview or {}).get("totals") if isinstance(preview, dict) else None
    meses_raw = ""
    if isinstance(totals, dict):
        meses_raw = str(totals.get("meses") or "")
    meses = [m.strip() for m in meses_raw.split(",") if m.strip()]
    if year_month and not meses:
        meses = [str(year_month).strip()]
    meses_preview = months_from_rows(rows)
    aviso = aviso_no_loop_por_mes(
        year_month=year_month,
        meses_en_resultado=meses,
        meses_en_preview=meses_preview,
    )
    fname = holistor_asiento_filename(
        fecha_s=(totals or {}).get("fecha") if isinstance(totals, dict) else None,
        year_month=year_month,
        meses=meses,
    )
    link = publish_xlsx(
        raw,
        fname,
        sheet_rows=download_lines,
    )

    message = (
        "Decile al contador el texto de decir y el único link del Excel. "
        f"{DOWNLOAD_MARKDOWN_HINT} "
        "No armes un Excel por mes ni una tabla con un Bajar por mes. "
        "En el chat, cada cuenta es código (cuenta_nombre). "
        "El archivo no lleva esos paréntesis."
    )
    if aviso:
        message = f"{aviso} {message}"

    return {
        "ok": True,
        "destination": DESTINATION_HOLISTOR,
        "empresa": chosen_empresa,
        "plan": chosen_plan,
        "process_number": rec.process_number,
        "preview": preview or {},
        "xlsx_base64": b64,
        "xlsx_bytes": len(raw),
        "content_type": ctype,
        "filename": link.get("filename") or fname,
        "download_url": link.get("download_url") or "",
        "decir": decir_asiento_listo(year_month, meses=meses),
        "message": message,
        "next_step": (
            (f"{aviso} " if aviso else "")
            + "Si el contador dice que el plan es incorrecto, llamá "
            "list_holistor_planes y select_holistor_plan para cambiarlo. "
            "Si unbalanced o unclassified, corregí cuentas y regenerá preview."
        ),
    }


def tool_search_holistor_cuenta(
    query: str = "",
    queries: Optional[List[str]] = None,
    limit: int = 20,
    imputable_only: bool = True,
    empresa: Optional[str] = None,
    plan: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Busca cuentas imputables del plan Holistor de esa empresa o plan elegido.

    Preferí ``queries=["caja", "banco", "IVA", ...]`` para buscar varios términos
    en UNA sola llamada en lugar de llamar al tool una vez por palabra.
    Sigue aceptando ``query="..."`` para un único término.
    """
    q = (query or "").strip()
    q_list = [str(item).strip() for item in (queries or []) if str(item or "").strip()]
    if q and q_list and q not in q_list:
        q_list.insert(0, q)
    if not q and not q_list:
        return {
            "ok": False,
            "error": "Pasá query (string) o queries (lista de términos, p. ej. ['IVA', 'caja', 'banco']).",
            "next_step": (
                "Llamá search_holistor_cuenta(queries=[...], empresa=...) con todos los términos "
                "en una sola llamada, o usá cuentas_sistema_detalle de select_holistor_plan."
            ),
        }
    from facturia_matching.mcp.tools_holistor import resolve_holistor_plan_for_mcp

    plan_rec, cid, err = resolve_holistor_plan_for_mcp(empresa=empresa, plan=plan)
    if err is not None or plan_rec is None:
        return err
    chosen_empresa = str(plan_rec.get("empresa") or plan_rec["slug"])
    chosen_plan = str(plan_rec.get("name") or plan_rec["slug"])
    try:
        data = _api().holistor_plan_cuentas(
            "" if q_list else q,
            queries=q_list or None,
            imputable_only=imputable_only,
            limit=limit,
            empresa=chosen_empresa,
            plan=chosen_plan,
            company_id=cid,
        )
    except MatchingApiError as exc:
        return {
            "ok": False,
            "error": f"No se pudo consultar el plan {chosen_plan}: {exc}",
            "empresa": chosen_empresa,
            "plan": chosen_plan,
            "next_step": (
                "Si falló por red/hoja, reintentá una vez o llamá list_holistor_planes "
                "y select_holistor_plan para verificar el plan activo."
            ),
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": f"Error buscando en plan {chosen_plan}: {exc}",
            "empresa": chosen_empresa,
            "plan": chosen_plan,
            "next_step": "Verificá el plan con list_holistor_planes o pasá queries=[...] en una sola llamada.",
        }

    if isinstance(data, dict) and data.get("ok") is False:
        return data

    out: Dict[str, Any] = {
        "ok": True,
        "empresa": chosen_empresa,
        "plan": chosen_plan,
        "count": data.get("count") if isinstance(data, dict) else None,
        "accounts": (data.get("accounts") if isinstance(data, dict) else None) or [],
        "next_step": "Usá el código en assign_line_fields(account_id=...) o en export_holistor_asientos.",
    }
    if q_list:
        out["queries"] = q_list
        out["results"] = (data.get("results") if isinstance(data, dict) else None) or {}
    else:
        out["query"] = q
    return out

