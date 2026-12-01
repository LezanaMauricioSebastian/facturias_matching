"""Cuerpos de tools MCP Holistor. server.py los registra y conserva ASGI/OAuth."""

from __future__ import annotations

import base64
from typing import Any, Dict, List, Optional

from facturia_matching.mcp.api_client import MatchingApiError


def _api():
    from facturia_matching.mcp import server as _srv

    return _srv._api()


def _err(exc: Exception) -> Dict[str, Any]:
    from facturia_matching.mcp import server as _srv

    return _srv._err(exc)


def tool_export_holistor_asientos(
    rows: Optional[list] = None,
    process_number: Optional[int] = None,
    year_month: Optional[str] = None,
    numero_asiento: int = 1,
    leyenda: Optional[str] = None,
    empresa: Optional[str] = None,
    padron_rows: Optional[list] = None,
    proveedores_cuenta: Optional[str] = None,
    iva_cuenta: Optional[str] = None,
    default_cuenta: Optional[str] = None,
    include_xlsx: bool = True,
) -> Dict[str, Any]:
    """
    Arma el asiento resumen Holistor (Importar → Asientos) para cualquier estudio.

    Pasá ``rows`` (facturas del mes) y preferí ``padron_rows`` con el mapeo
    proveedor→cuenta del estudio:
      [{cuit, razon_social, cuenta_cod, cuenta_nombre}, ...]

    Notas de crédito: en cada row poné ``tipo_comprobante="Nota de Crédito"``
    o ``es_nc=true`` (montos en positivo). Si mandás montos negativos, también
    se tratan como NC, sin doble inversión.

    Sin ``padron_rows`` usa el padrón default del server (package/env) si existe.
    Con ``include_xlsx=true`` (default) devolvé ``xlsx_base64`` listo para que el
    contador lo baje y lo suba en Holistor Útiles → Importar → Asiento.

    Mostrá siempre las ``lines`` (Cuenta Cód. / Debe / Haber) y los totales.
    No armes planillas inventadas ni secciones de “sin clasificar” como entregable:
    el entregable es el XLSX de asiento (hojas Asientos + Tipos de asiento).
    """
    from facturia_matching.padron.holistor_asientos import (
        build_asiento_resumen_compras,
        build_preview_payload,
        holistor_asiento_filename,
        lines_to_xlsx_bytes,
        resolve_padron,
    )

    classified: List[Any] = list(rows or [])
    if not classified and process_number is not None:
        try:
            from facturia_matching.mcp.tools_upload import resolve_session_empresa

            data = _api().get_proceso(
                int(process_number),
                empresa=resolve_session_empresa(empresa),
                excel_user=True,
            )
        except MatchingApiError as exc:
            return _err(exc)
        classified = list(data.get("rows") or []) if isinstance(data, dict) else []
    if not classified:
        return {
            "ok": False,
            "error": "Pasá rows (facturas) o process_number. Para matching real, también padron_rows.",
        }

    padron = resolve_padron(
        padron_rows=padron_rows or None,
        use_default_file=True,
    )
    result = build_asiento_resumen_compras(
        classified,
        padron=padron,
        year_month=year_month,
        numero_asiento=int(numero_asiento or 1),
        leyenda=leyenda,
        proveedores_cuenta=proveedores_cuenta,
        iva_cuenta=iva_cuenta,
        default_cuenta=default_cuenta,
    )
    payload = build_preview_payload(result)
    payload["process_number"] = process_number
    payload["padron_size"] = len(padron)
    payload["padron_source"] = (
        "padron_rows" if padron_rows else ("default_file" if padron else "empty")
    )
    if include_xlsx:
        from facturia_matching.mcp.holistor_download import publish_xlsx

        raw = lines_to_xlsx_bytes(result.lines)
        fname = holistor_asiento_filename(
            fecha_s=(result.totals or {}).get("fecha"),
            year_month=year_month,
        )
        payload["xlsx_base64"] = base64.b64encode(raw).decode("ascii")
        payload["filename"] = fname
        payload.update(
            publish_xlsx(
                raw,
                fname,
                sheet_rows=[ln.as_dict() for ln in result.lines],
            )
        )
        payload["next_step"] = (
            "Mostrá lines (Cuenta/Debe/Haber), totales y download_url "
            "como link. Al abrirlo se descarga el Excel, sin espera. "
            "Si balanced=true, ese archivo va a Holistor → Útiles → Importar → Asiento → Validar. "
            "No inventes otra planilla y no menciones un vencimiento."
        )
    else:
        payload["next_step"] = (
            "Mostrá lines y totales. Para el XLSX pedí include_xlsx=true "
            "o usá download_holistor_asientos(preview_id=...)."
        )
    return payload
