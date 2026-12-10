"""Cuerpos de tools MCP. server.py los registra y conserva ASGI/OAuth."""

from __future__ import annotations

import base64
import os
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests

from facturia_matching.mcp.api_client import MatchingApiClient, MatchingApiError
from facturia_matching.mcp.confirm import ConfirmStore, ConfirmationError
from facturia_matching.mcp.facturia_client import (
    FacturiaApiClient,
    FacturiaApiError,
    arca_failure_message,
    arca_invoice_count,
    arca_process_window,
    coerce_process_number_meta,
    extract_init_callback,
    extract_process_number,
    record_matches_process_number,
    normalize_arca_date,
    normalize_cuit_delegado,
    pick_recent_arca_failure,
    pick_reusable_arca_process,
    rows_from_facturia_record,
    validated_cuit_delegados,
)
from facturia_matching.mcp.preview import build_label_indexes, build_match_preview


def _api():
    from facturia_matching.mcp import server as _srv

    return _srv._api()


def _facturia_api():
    from facturia_matching.mcp import server as _srv

    return _srv._facturia_api()


def _err(exc: Exception) -> Dict[str, Any]:
    from facturia_matching.mcp import server as _srv

    return _srv._err(exc)


def _resolve_preview_labels(*args, **kwargs):
    from facturia_matching.mcp import server as _srv

    return _srv._resolve_preview_labels(*args, **kwargs)


def _persist_preview_rows(*args, **kwargs):
    from facturia_matching.mcp import server as _srv

    return _srv._persist_preview_rows(*args, **kwargs)


class _StoreProxy:
    def __getattr__(self, name: str):
        from facturia_matching.mcp import server as _srv

        return getattr(_srv._store, name)


_store = _StoreProxy()

def _decode_file_payload(
    *,
    file_base64: Optional[str],
    filename: Optional[str],
    file_url: Optional[str],
) -> Tuple[str, bytes, Optional[str]]:
    """Devuelve (filename, bytes, content_type)."""
    url = (file_url or "").strip()
    b64 = (file_base64 or "").strip()
    name = (filename or "").strip()

    if url:
        resp = requests.get(url, timeout=60)
        if resp.status_code >= 400:
            raise FacturiaApiError(
                f"No se pudo descargar file_url ({resp.status_code})",
                status_code=resp.status_code,
            )
        data = resp.content or b""
        if not name:
            path = urlparse(url).path or ""
            name = path.rsplit("/", 1)[-1] or "factura.jpg"
        ctype = resp.headers.get("content-type")
        return name, data, ctype

    if not b64:
        raise FacturiaApiError("Pasá file_base64 (imagen/PDF) o file_url")

    # data URL: data:image/jpeg;base64,....
    ctype = None
    if b64.startswith("data:") and "," in b64:
        header, b64 = b64.split(",", 1)
        if ";base64" in header and header.startswith("data:"):
            ctype = header[5:].split(";", 1)[0] or None
    try:
        raw = base64.b64decode(b64, validate=False)
    except Exception as exc:
        raise FacturiaApiError(f"file_base64 inválido: {exc}") from exc
    if not name:
        if ctype and "pdf" in ctype:
            name = "factura.pdf"
        elif ctype and "png" in ctype:
            name = "factura.png"
        else:
            name = "factura.jpg"
    return name, raw, ctype


def tool_prepare_invoice_upload(
    description: str = "Subida MCP",
) -> Dict[str, Any]:
    """
    DEFAULT para cualquier factura nueva o pedido de carga.
    Devuelve el link estable de FacturIA (/client/facturias) para subir ahí.
    Llamala de entrada (sin preguntar cómo subir). Después pedí el process_number.
    """
    from facturia_matching.facturia.erp_import_webhook import resolve_facturia_base_url
    from facturia_matching.mcp.auth_context import get_auth_context

    ctx = get_auth_context()
    username = (ctx.username if ctx else "") or ""
    # Staging → facturia-staging… ; prod → facturia.sudata.co
    base = resolve_facturia_base_url().rstrip("/")
    url = f"{base}/client/facturias"
    return {
        "ok": True,
        "upload_url": url,
        "facturia_base": base,
        "username": username,
        "description": (description or "").strip() or "Subida MCP",
        "next_step": (
            "Mostrá upload_url al usuario con user_message_es; "
            "cuando suba en FacturIA, pedile el process_number (el de su lista)."
        ),
        "user_message_es": (
            "Abrí FacturIA, subí la factura ahí y pegame el número de proceso:\n" + url
        ),
    }


def tool_upload_invoice_process(
    description: str = "Subida MCP",
    file_base64: Optional[str] = None,
    filename: Optional[str] = None,
    file_url: Optional[str] = None,
    wait_seconds: int = 90,
) -> Dict[str, Any]:
    """
    Sube foto/PDF a FacturIA (POST /api/process) con la sesión del login OAuth.
    Pasá file_base64 (o data-URL) + filename, o file_url.
    Devuelve process_number. Si wait_seconds>0, espera OCR vía matching UI.
    """
    try:
        name, content, ctype = _decode_file_payload(
            file_base64=file_base64, filename=filename, file_url=file_url
        )
        raw = _facturia_api().create_process(
            description=description,
            filename=name,
            content=content,
            content_type=ctype,
        )
    except FacturiaApiError as exc:
        return _err(exc)
    except Exception as exc:
        return _err(exc)

    meta = coerce_process_number_meta(raw)
    pn = meta.get("process_number")
    if pn is None:
        return {
            "ok": False,
            "error": (
                "Alta OK pero sin process_number de empresa/usuario. "
                "No usamos el id global de FacturIA como número de proceso."
            ),
            "process_id_global": meta.get("process_id"),
            "raw": raw,
        }

    emp = resolve_session_empresa()
    if not emp and meta.get("company_id") is not None:
        emp = str(meta["company_id"])

    out: Dict[str, Any] = {
        "ok": True,
        # Número que ve el contador en FacturIA (correlativo por empresa).
        "process_number": pn,
        # PK interna global del ambiente — no usar en matching/UI.
        "process_id_global": meta.get("process_id"),
        "empresa": emp,
        "company_id": meta.get("company_id"),
        "facturia_status": (
            (raw.get("data") or {}).get("status") if isinstance(raw.get("data"), dict) else None
        ),
        "files_count": (
            (raw.get("data") or {}).get("files_count") if isinstance(raw.get("data"), dict) else None
        ),
        "message": raw.get("message") if isinstance(raw, dict) else None,
        "facturia_base": _facturia_api().base_url,
        "note": (
            "process_number es el de la empresa/usuario (UI). "
            "process_id_global es el id interno general — no confundirlos."
        ),
    }

    wait = max(0, min(int(wait_seconds or 0), 300))
    if wait <= 0:
        out["ready"] = False
        out["next_step"] = (
            f"Proceso {pn} creado (OCR pending). "
            "Cuando esté listo: wait_process_ready y después "
            f"preview_invoice_match(process_number=\"{pn}\") sin destination."
        )
        return out

    ready = tool_wait_process_ready(
        process_number=str(pn),
        timeout_seconds=wait,
    )
    out["ready"] = bool(ready.get("ready"))
    out["wait"] = ready
    if out["ready"]:
        out["next_step"] = _preview_then_ask_destination_step(pn)
    else:
        status = str(ready.get("facturia_status") or "").strip().lower()
        if status:
            out["facturia_status"] = status
        out["next_step"] = _next_step_after_wait(
            pn,
            ready,
            (
                f"Proceso {pn} aún sin OCR completo. Reintentá wait_process_ready "
                "o pedile al contador que avise cuando FacturIA termine."
            ),
        )
    return out


def resolve_session_empresa(explicit: Optional[str] = None) -> Optional[str]:
    """Empresa de la sesión. Un id pasado a mano se ignora."""
    del explicit
    from facturia_matching.mcp.session_company import session_company_id

    return session_company_id()


def load_facturia_match_rows(process_number: str) -> List[Dict[str, Any]]:
    """Facturas del proceso en FacturIA, si el matching local todavía no las tiene."""
    return list(facturia_process_view(process_number)["rows"])


def _fetch_process_list(process_number: str = "") -> Tuple[List[Dict[str, Any]], str]:
    try:
        rows = _facturia_api().list_process_records(process_number=process_number)
    except Exception as exc:
        return [], str(exc)
    return (rows if isinstance(rows, list) else []), ""


def _listed_processes(process_number: str = "") -> List[Dict[str, Any]]:
    rows, _err = _fetch_process_list(process_number)
    return rows


def _find_process_record(
    records: List[Dict[str, Any]], process_number: str
) -> Optional[Dict[str, Any]]:
    want = str(process_number or "").strip()
    for item in records:
        if record_matches_process_number(item, want):
            return item
    return None


def _snapshot_process(
    process_number: str,
) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], str]:
    """Listado de FacturIA. Si esa página no trae el número, pide ese proceso."""
    records, err = _fetch_process_list()
    want = str(process_number or "").strip()
    record = _find_process_record(records, want)
    if record is None and want:
        extra, filtered_err = _fetch_process_list(want)
        found = _find_process_record(extra, want)
        if found is not None:
            record = found
        elif filtered_err:
            err = err or filtered_err
    return record, records, err


_IN_PROGRESS_STATUSES = frozenset({"partial", "pending", "processing"})
_READY_STATUSES = frozenset({"success", "completed", "completo", "completado", "done", "ok", "exitoso"})


def _preview_then_ask_destination_step(process_number: Any) -> str:
    return (
        f"Proceso {process_number} listo. "
        f"Llamá preview_invoice_match(process_number=\"{process_number}\") "
        "SIN destination: muestra el resumen y el menú. "
        "Mostrá ese resumen al contador y recién ahí preguntá el destino "
        "(odoo, csv, planilla u holistor). No asumas un destino. "
        "Si ya lo dijo en el pedido, usá ese destination en el preview. "
        "No inicies otro proceso ARCA."
    )


def _ask_destination_step(process_number: Any) -> str:
    """Compat: mismo copy que el flujo preview → destino."""
    return _preview_then_ask_destination_step(process_number)


def _wait_for_success_message(process_number: Any, status: str) -> str:
    st = (status or "en curso").strip()
    return (
        f"FacturIA respondió: el proceso {process_number} está en {st}. "
        "Hay que esperar a que pase a success. "
        "No es un timeout del backend ni un proceso sin filas."
    )


def _wait_for_success_step(process_number: Any) -> str:
    return (
        f"No vuelvas a llamar wait_process_ready para el proceso {process_number} "
        "en este turno. Decile al contador que FacturIA todavía no tiene las facturas "
        "y que avise para revisar de nuevo. No pidas resubir ni digas que el servidor no contestó."
    )


def _normalize_process_status(raw: Any) -> str:
    text = str(raw or "").strip().lower()
    if not text or text in {"true", "false", "none", "null"}:
        return ""
    for token in (
        "success",
        "completed",
        "completo",
        "completado",
        "exitoso",
        "done",
        "partial",
        "pending",
        "processing",
        "failed",
        "error",
        "ok",
    ):
        if token == "ok":
            if text == "ok":
                return token
            continue
        if token in text:
            return token
    return text


def _status_of_record(record: Optional[Dict[str, Any]]) -> Optional[str]:
    if not isinstance(record, dict):
        return None
    for key in ("status", "process_status", "estado", "state"):
        status = _normalize_process_status(record.get(key))
        if status:
            return status
    return None


def facturia_process_view(process_number: str) -> Dict[str, Any]:
    """Estado y filas de un proceso. Un GET del listado y, si falta, uno por número."""
    record, records, list_error = _snapshot_process(process_number)
    return {
        "record": record,
        "records": records,
        "list_error": list_error,
        "status": _status_of_record(record),
        "rows": rows_from_facturia_record(record) if isinstance(record, dict) else [],
    }


def _facturia_process_status(process_number: str) -> Optional[str]:
    return facturia_process_view(process_number)["status"]


def _next_step_after_wait(process_number: Any, ready: Dict[str, Any], fallback: str) -> str:
    status = str(ready.get("facturia_status") or "").strip().lower()
    if status in _IN_PROGRESS_STATUSES:
        return str(ready.get("error") or _wait_for_success_message(process_number, status))
    if status in _READY_STATUSES or ready.get("ready"):
        return str(
            ready.get("next_step") or _preview_then_ask_destination_step(process_number)
        )
    return fallback


def _ready_from_rows(
    pn: str,
    empresa: Optional[str],
    rows: List[Dict[str, Any]],
    *,
    attempts: int,
    facturia_status: str = "",
) -> Dict[str, Any]:
    ready_out: Dict[str, Any] = {
        "ok": True,
        "ready": True,
        "process_number": pn,
        "empresa": empresa,
        "row_count": len(rows),
        "attempts": attempts,
        "next_step": _preview_then_ask_destination_step(pn),
    }
    if facturia_status:
        ready_out["facturia_status"] = facturia_status
    return ready_out


_MISSING = object()


def holistor_empty_block(
    process_number: str,
    *,
    record: Any = _MISSING,
    records: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """Si ARCA falló o todavía no trajo facturas, no armar un preview de 0 comprobantes."""
    pn = str(process_number or "").strip()
    if record is _MISSING:
        record, listed, _err = _snapshot_process(pn)
        if records is None:
            records = listed
    if not isinstance(record, dict):
        return None
    if records is None:
        records = [record]
    window = arca_process_window(record)
    alternative = None
    if window:
        alternative = pick_reusable_arca_process(
            records,
            fecha_desde=window[0],
            fecha_hasta=window[1],
            cuit=window[2],
        )
        if alternative and str(alternative.get("process_number")) == pn:
            alternative = None
    message = arca_failure_message(record)
    if message:
        out: Dict[str, Any] = {
            "ok": False,
            "process_number": pn,
            "error": message,
            "next_step": (
                "No inicies otro proceso. No le digas al contador que no hay comprobantes "
                "ni le pidas revisar el CUIT."
            ),
        }
        if alternative:
            alt_pn = _process_number_of(alternative)
            out["use_process_number"] = alt_pn
            out["row_count"] = arca_invoice_count(alternative)
            out["next_step"] = _preview_then_ask_destination_step(alt_pn)
        return out
    status = str(record.get("status") or "").strip().lower()
    if arca_invoice_count(record) == 0 and status == "success":
        return {
            "ok": False,
            "process_number": pn,
            "error": "ARCA terminó y no encontró comprobantes en esas fechas.",
            "next_step": "No inicies otro proceso ni armes un Excel vacío.",
        }
    if arca_invoice_count(record) == 0:
        return {
            "ok": False,
            "process_number": pn,
            "error": "ARCA todavía no devolvió los comprobantes de este proceso.",
            "next_step": (
                "Reintentá preview_invoice_match una sola vez. "
                "No inicies otro proceso y no confirmes un asiento vacío."
            ),
        }
    return None


def _process_number_of(record: Dict[str, Any]) -> int:
    try:
        return int(str(record.get("process_number") or "0").strip() or 0)
    except (TypeError, ValueError):
        return 0


def tool_start_arca_process(
    fecha_desde: str,
    fecha_hasta: str,
    cuit_delegado: str = "",
    wait_seconds: int = 0,
) -> Dict[str, Any]:
    """
    Alta de proceso ARCA sin salir de Claude (POST /api/process/arca).

    fecha_desde / fecha_hasta: YYYY-MM-DD o DD/MM/YYYY (se envía YYYY-MM-DD).
    cuit_delegado: CUIT ya delegado en FacturIA. Opcional si hay una sola
    conexión validada (GET /api/arca); si hay varias, el tool devuelve candidates.
    Devuelve el process_number enseguida. No espera el OCR adentro.
    Cuando esté listo o reused: preview_invoice_match SIN destination (resumen + menú);
    recién después preguntá el destino. Si el contador ya lo dijo, usalo.
    No lo llames de nuevo si ya devolvió un número. No abras el link de subida de fotos.
    """
    try:
        desde = normalize_arca_date(fecha_desde)
        hasta = normalize_arca_date(fecha_hasta)
        cuit = normalize_cuit_delegado(cuit_delegado) if str(cuit_delegado or "").strip() else ""
    except FacturiaApiError as exc:
        return _err(exc)

    if not cuit:
        try:
            connections = _facturia_api().list_arca_connections()
        except FacturiaApiError as exc:
            return _err(exc)
        except Exception as exc:
            return _err(exc)
        cuits = validated_cuit_delegados(connections)
        if len(cuits) == 1:
            cuit = cuits[0]
        elif len(cuits) > 1:
            return {
                "ok": False,
                "error": (
                    "Hay varias conexiones ARCA validadas. "
                    "Pasá cuit_delegado con uno de candidates."
                ),
                "candidates": cuits,
                "next_step": (
                    "Mostrá la lista al contador, pedile cuál CUIT usar "
                    "y volvé a llamar start_arca_process con ese cuit_delegado."
                ),
            }
        else:
            return {
                "ok": False,
                "error": (
                    "No hay conexión ARCA validada en FacturIA. "
                    "Pasá cuit_delegado o validá una conexión en FacturIA."
                ),
                "next_step": (
                    "Pedile al contador el CUIT delegado (una vez) "
                    "o que valide la conexión en FacturIA, y reintentá."
                ),
            }

    records = _listed_processes()
    reused = pick_reusable_arca_process(
        records, fecha_desde=desde, fecha_hasta=hasta, cuit=cuit
    )
    if reused:
        pn_reused = _process_number_of(reused)
        emp = resolve_session_empresa()
        count = arca_invoice_count(reused)
        return {
            "ok": True,
            "reused": True,
            "ready": True,
            "process_number": pn_reused,
            "row_count": count,
            "empresa": emp,
            "company_id": emp,
            "needs_preview": True,
            "facturia_base": _facturia_api().base_url,
            "message": (
                f"Ya están los comprobantes en el proceso {pn_reused}. "
                "No se volvió a consultar ARCA."
            ),
            "next_step": _preview_then_ask_destination_step(pn_reused),
        }
    failed = pick_recent_arca_failure(
        records, fecha_desde=desde, fecha_hasta=hasta, cuit=cuit
    )
    if failed:
        return {
            "ok": False,
            "process_number": _process_number_of(failed),
            "error": arca_failure_message(failed),
            "next_step": (
                "No inicies otro proceso. Decile al contador que AFIP no respondió. "
                "No digas que el período está vacío ni le pidas revisar el CUIT."
            ),
        }

    try:
        raw = _facturia_api().create_arca_process(
            fecha_desde=desde,
            fecha_hasta=hasta,
            cuit_delegado=cuit,
        )
    except FacturiaApiError as exc:
        return _err(exc)
    except Exception as exc:
        return _err(exc)

    meta = coerce_process_number_meta(raw)
    pn = meta.get("process_number")
    if pn is None:
        return {
            "ok": False,
            "error": (
                "ARCA respondió sin process_number de empresa/usuario. "
                "No uses el id global."
            ),
            "facturia": raw if isinstance(raw, dict) else {"raw": str(raw)[:500]},
        }

    emp = resolve_session_empresa()
    if not emp and meta.get("company_id") is not None:
        emp = str(meta["company_id"])

    out: Dict[str, Any] = {
        "ok": True,
        "process_number": pn,
        "process_id_global": meta.get("process_id"),
        "company_id": meta.get("company_id"),
        "message": raw.get("message") if isinstance(raw, dict) else None,
        "facturia_base": _facturia_api().base_url,
        "empresa": emp,
        "needs_preview": True,
    }
    if emp and out.get("company_id") is None:
        out["company_id"] = emp

    try:
        wait = max(0, min(int(wait_seconds or 0), 20))
    except (TypeError, ValueError):
        wait = 0
    if wait <= 0:
        out["ready"] = False
        out["next_step"] = (
            f"Proceso ARCA {pn} creado. El OCR puede seguir. "
            "No lo trates como terminado y no preguntes el destino todavía. "
            "Si FacturIA ya lo marcó success o reused, no llames wait_process_ready: "
            f"llamá preview_invoice_match(process_number=\"{pn}\") SIN destination "
            "(resumen + menú) y recién ahí preguntá odoo/csv/planilla/holistor. "
            "Si el contador ya dijo el destino, usalo en el preview. "
            "Si sigue en partial, pending o processing sin facturas, "
            "reintentá wait_process_ready más tarde."
        )
        return out

    ready = tool_wait_process_ready(
        process_number=str(pn),
        timeout_seconds=wait,
    )
    out["ready"] = bool(ready.get("ready"))
    out["wait"] = ready
    if out["ready"]:
        out["next_step"] = _preview_then_ask_destination_step(pn)
    else:
        status = str(ready.get("facturia_status") or "").strip().lower()
        if status:
            out["facturia_status"] = status
        out["next_step"] = _next_step_after_wait(
            pn,
            ready,
            f"Proceso ARCA {pn} todavía sin filas. Reintentá wait_process_ready.",
        )
    return out


def matching_proceso(
    process_number: str,
    empresa: Optional[str],
    **kwargs: Any,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Filas del matching de la empresa de la sesión. No busca en otra empresa."""
    try:
        first = _api().get_proceso(process_number, empresa=empresa, **kwargs)
    except Exception as exc:
        return None, str(exc)
    if not isinstance(first, dict):
        return None, "El matching no devolvió el proceso."
    return first, None


def tool_wait_process_ready(
    process_number: str,
    timeout_seconds: int = 120,
    poll_seconds: int = 5,
) -> Dict[str, Any]:
    """
    Si FacturIA dice success (o completed), ready=true: llamá preview_invoice_match
    SIN destination (resumen + menú) y recién después preguntá el destino.
    No vuelvas a llamar este tool.
    partial, pending o processing con facturas en el listado o en el matching: también listo.
    Esos estados sin facturas en los dos: una sola lectura. FacturIA ya respondió.
    No esperes adentro ni vuelvas a llamar wait_process_ready en este turno.
    Si el listado no trae el proceso y el matching dice que no está en la empresa, no es el OCR.
    Un timeout de 127.0.0.1:8080 es el matching local, no FacturIA.
    """
    pn = str(process_number or "").strip()
    if not pn:
        return {"ok": False, "error": "Falta process_number"}
    empresa = resolve_session_empresa()
    # timeout_seconds / poll_seconds quedan en la firma para no romper llamadas
    # viejas. Una espera adentro de 120s hace que el modelo vuelva a llamar el tool.
    del timeout_seconds, poll_seconds
    last_error = ""
    last_status = ""
    attempts = 1
    proceso = None
    view = facturia_process_view(pn)
    status = str(view.get("status") or "")
    rows = list(view.get("rows") or [])
    record = view.get("record")
    records = view.get("records") if isinstance(view.get("records"), list) else []
    list_error = str(view.get("list_error") or "").strip()
    if status:
        last_status = status
    if status in _IN_PROGRESS_STATUSES and rows:
        # partial/pending puede traer facturas aunque el estado no sea success.
        return _ready_from_rows(
            pn, empresa, rows, attempts=attempts, facturia_status=status
        )
    if status in _READY_STATUSES and rows:
        # success ya está listo. ready=false hacía que el modelo siguiera esperando
        # aunque FacturIA hubiera marcado el proceso.
        ready_out = _ready_from_rows(
            pn, empresa, rows, attempts=attempts, facturia_status=status
        )
        ready_out["message"] = (
            f"El proceso {pn} está en {status}. Está listo. "
            "Llamá preview_invoice_match sin destination. "
            "No vuelvas a llamar wait_process_ready."
        )
        return ready_out
    # El listado no trajo filas. El matching se carga en proceso si la
    # base es loopback. success con json vacío en el listado igual entra acá:
    # la UI ya puede tener las filas generadas en MySQL.
    if not rows:
        proceso, err = matching_proceso(pn, empresa)
        if err:
            last_error = (
                "No pude leer las filas del proceso en el matching "
                f"({err}). No es FacturIA."
            )
            rows = []
        elif isinstance(proceso, dict):
            rows = list(proceso.get("rows") or [])
            owner = proceso.get("empresa") or proceso.get("company_id")
            if owner is not None:
                empresa = str(owner)
            if not rows and proceso.get("found") is False and not status:
                who = empresa or "de la sesión"
                last_error = str(
                    proceso.get("message")
                    or f"El proceso {pn} no está en la empresa {who}."
                )
    if rows:
        ready_out = _ready_from_rows(
            pn, empresa, rows, attempts=attempts, facturia_status=last_status or status
        )
        note = proceso.get("empresa_note") if isinstance(proceso, dict) else None
        if note:
            ready_out["message"] = str(note)
        return ready_out
    if status in _IN_PROGRESS_STATUSES and not last_error:
        # El listado no trae facturas y el matching tampoco. FacturIA ya
        # respondió: no dormir el timeout acá. Claude si no, vuelve a llamar
        # el tool y la charla queda en un loop de 2 min.
        return {
            "ok": True,
            "ready": False,
            "process_number": pn,
            "attempts": attempts,
            "facturia_status": status,
            "error": _wait_for_success_message(pn, status),
            "next_step": _wait_for_success_step(pn),
            "hint": (
                "FacturIA respondió y todavía no hay facturas. "
                "No es un timeout del matching."
            ),
        }
    blocked = holistor_empty_block(pn, record=record, records=records)
    if blocked and blocked.get("error") and "todavía no devolvió" not in str(blocked.get("error")):
        blocked["ready"] = False
        blocked["attempts"] = attempts
        return blocked
    if status in _READY_STATUSES:
        ready_out = _ready_from_rows(
            pn, empresa, rows, attempts=attempts, facturia_status=status
        )
        ready_out["message"] = (
            f"El proceso {pn} está en {status}. Está listo. "
            "Llamá preview_invoice_match sin destination. "
            "No vuelvas a llamar wait_process_ready."
        )
        return ready_out
    if not last_error:
        if list_error:
            last_error = (
                f"No pude leer el listado de FacturIA ({list_error}). "
                "No es un proceso sin facturas."
            )
        elif status:
            last_error = (
                f"FacturIA respondió estado {status} para el proceso {pn} "
                "y no hay facturas."
            )
        else:
            last_error = (
                f"El listado de FacturIA no trae facturas del proceso {pn} "
                "y el matching tampoco."
            )
    absent = "no está" in last_error.lower()
    if absent:
        next_step = (
            f"No vuelvas a llamar wait_process_ready para el proceso {pn}. "
            f"{last_error} No es el OCR."
        )
        hint = "El proceso no está en la empresa de esta sesión."
    else:
        next_step = (
            f"No vuelvas a llamar wait_process_ready para el proceso {pn} en este turno. "
            "Decile al contador que FacturIA todavía no devolvió facturas "
            "y que avise para revisar de nuevo."
        )
        hint = "No es un período vacío. No llames el tool otra vez ahora."
    return {
        "ok": True,
        "ready": False,
        "process_number": pn,
        "attempts": attempts,
        "facturia_status": last_status or None,
        "error": last_error or "timeout",
        "next_step": next_step,
        "hint": hint,
    }

