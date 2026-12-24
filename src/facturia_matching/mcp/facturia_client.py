"""Cliente HTTP a FacturIA (alta de proceso + erp-import init)."""

from __future__ import annotations

import json
import mimetypes
import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

import requests

from facturia_matching.facturia.erp_import_webhook import resolve_facturia_base_url
from facturia_matching.infra.settings import facturia_settings
from facturia_matching.mcp.auth_context import facturia_cookie_header

# Contrato Ga: jpg/jpeg/png/pdf, máx 5 MB, field name files[]
_MAX_UPLOAD_BYTES = 5 * 1024 * 1024
_ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".pdf"}


class FacturiaApiError(RuntimeError):
    def __init__(self, message: str, *, status_code: Optional[int] = None, body: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.body = body


class FacturiaApiClient:
    """
    Endpoints FacturIA:

    - POST /api/process                         → alta + OCR (multipart files[])
    - POST /api/process/arca                    → alta ARCA (exige cuit_delegado)
    - GET  /api/arca                            → conexiones ARCA de la empresa
    - GET  /api/process/{id}/erp-import/init    → import_id + callback_token
    - POST /api/erp-imports/webhook             → lo dispara matching UI tras import
    """

    def __init__(
        self,
        base_url: Optional[str] = None,
        *,
        timeout: float = 60.0,
        session: Optional[requests.Session] = None,
    ):
        self.base_url = (base_url or resolve_facturia_base_url()).rstrip("/")
        self.timeout = timeout
        self.session = session or requests.Session()

    def _url(self, path: str) -> str:
        return urljoin(self.base_url + "/", path.lstrip("/"))

    def _auth_headers(self, *, accept: str = "application/json") -> Dict[str, str]:
        headers: Dict[str, str] = {"Accept": accept}
        cfg = facturia_settings()
        bearer = cfg.api_token
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        # Prefer cookie de la sesión OAuth del contador; fallback env.
        cookie = facturia_cookie_header() or cfg.api_cookie
        if cookie:
            if not cookie.lower().startswith("ci_session=") and "=" not in cookie.split(";")[0]:
                cookie = f"ci_session={cookie}"
            headers["Cookie"] = cookie
        return headers

    def _require_auth(self) -> Dict[str, str]:
        headers = self._auth_headers()
        if "Authorization" not in headers and "Cookie" not in headers:
            raise FacturiaApiError(
                "Falta auth FacturIA: conectá el MCP con login FacturIA (OAuth) "
                "o seteá FACTURIA_API_TOKEN / FACTURIA_API_COOKIE."
            )
        return headers

    def create_process(
        self,
        *,
        description: str,
        filename: str,
        content: bytes,
        content_type: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        POST /api/process (multipart).

        Form: description + files[] (jpg/jpeg/png/pdf, ≤ 5 MB).
        Respuesta típica:
          { "status": true, "data": { "process_number": 1045, "status": "pending", ... } }
        """
        headers = self._require_auth()
        desc = (description or "").strip() or "Subida MCP"
        name = (filename or "factura.jpg").strip() or "factura.jpg"
        data = content or b""
        if not data:
            raise FacturiaApiError("Archivo vacío")
        if len(data) > _MAX_UPLOAD_BYTES:
            raise FacturiaApiError(
                f"Archivo demasiado grande ({len(data)} bytes). Máximo 5 MB."
            )
        ext = ""
        if "." in name:
            ext = "." + name.rsplit(".", 1)[-1].lower()
        if ext not in _ALLOWED_EXT:
            raise FacturiaApiError(
                f"Formato no permitido ({ext or 'sin extensión'}). Usá jpg, jpeg, png o pdf."
            )
        ctype = content_type or mimetypes.guess_type(name)[0] or "application/octet-stream"
        resp = self.session.post(
            self._url("/api/process"),
            headers=headers,
            data={"description": desc},
            files=[("files[]", (name, data, ctype))],
            timeout=self.timeout,
        )
        try:
            payload = resp.json() if resp.content else None
        except ValueError:
            payload = resp.text
        if resp.status_code >= 400:
            raise FacturiaApiError(
                f"POST /api/process falló ({resp.status_code}): {payload}",
                status_code=resp.status_code,
                body=payload,
            )
        return payload if isinstance(payload, dict) else {"raw": payload}

    def create_arca_process(
        self,
        *,
        fecha_desde: str,
        fecha_hasta: str,
        cuit_delegado: str = "",
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        POST /api/process/arca (JSON).

        Alta del proceso masivo de comprobantes recibidos. El body lleva fechas
        ``YYYY-MM-DD`` (el ``input type=date`` de FacturIA). ``DD/MM/YYYY`` se
        convierte antes de postear: FacturIA responde 400 si se las mandás así.
        ``cuit_delegado`` es obligatorio en FacturIA; si falta responde
        «Faltan parámetros requeridos». El MCP lo completa desde ``GET /api/arca``
        cuando hay una sola conexión validada.
        """
        headers = self._require_auth()
        body: Dict[str, str] = {
            "fecha_desde": normalize_arca_date(fecha_desde),
            "fecha_hasta": normalize_arca_date(fecha_hasta),
        }
        cuit = normalize_cuit_delegado(cuit_delegado)
        if cuit:
            body["cuit_delegado"] = cuit
        resp = self.session.post(
            self._url("/api/process/arca"),
            headers=headers,
            json=body,
            timeout=timeout if timeout is not None else max(self.timeout, 180.0),
        )
        try:
            payload = resp.json() if resp.content else None
        except ValueError:
            payload = resp.text
        if resp.status_code >= 400:
            raise FacturiaApiError(
                f"POST /api/process/arca falló ({resp.status_code}): {payload}",
                status_code=resp.status_code,
                body=payload,
            )
        return payload if isinstance(payload, dict) else {"raw": payload}

    def list_arca_connections(self) -> List[Dict[str, Any]]:
        """Filas de ``GET /api/arca`` (conexiones ARCA de la empresa de la sesión)."""
        headers = self._require_auth()
        resp = self.session.get(
            self._url("/api/arca"),
            headers=headers,
            timeout=self.timeout,
        )
        try:
            payload = resp.json() if resp.content else None
        except ValueError:
            payload = resp.text
        if resp.status_code >= 400:
            raise FacturiaApiError(
                f"GET /api/arca falló ({resp.status_code}): {payload}",
                status_code=resp.status_code,
                body=payload,
            )
        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
        return []

    def list_process_records(self, process_number: str = "") -> List[Dict[str, Any]]:
        """Filas de ``GET /api/process``. Con número, pide ese proceso si el listado lo filtra."""
        headers = self._require_auth()
        params = {"process_number": process_number} if str(process_number or "").strip() else None
        resp = self.session.get(
            self._url("/api/process"),
            headers=headers,
            params=params,
            timeout=self.timeout,
        )
        try:
            payload = resp.json() if resp.content else None
        except ValueError:
            payload = resp.text
        if resp.status_code >= 400:
            raise FacturiaApiError(
                f"GET /api/process falló ({resp.status_code}): {payload}",
                status_code=resp.status_code,
                body=payload,
            )
        return [item for item in _process_list_rows(payload) if isinstance(item, dict)]

    def get_process_record(self, process_number: str | int) -> Optional[Dict[str, Any]]:
        """Fila de ``GET /api/process`` con ese ``process_number`` de empresa."""
        want = str(process_number or "").strip()
        if not want:
            return None
        for item in self.list_process_records():
            if record_matches_process_number(item, want):
                return item
        return None

    def session_company_id(self) -> Optional[str]:
        """Empresa de la sesión FacturIA (``GET /api/users/getuserdata``)."""
        headers = self._require_auth()
        resp = self.session.get(
            self._url("/api/users/getuserdata"),
            headers=headers,
            timeout=self.timeout,
        )
        try:
            payload = resp.json() if resp.content else None
        except ValueError:
            payload = resp.text
        if resp.status_code >= 400:
            raise FacturiaApiError(
                f"GET /api/users/getuserdata falló ({resp.status_code}): {payload}",
                status_code=resp.status_code,
                body=payload,
            )
        data = payload.get("data") if isinstance(payload, dict) else None
        raw = None
        if isinstance(data, dict):
            raw = data.get("company_id")
        if raw in (None, "") and isinstance(payload, dict):
            raw = payload.get("company_id")
        text = str(raw or "").strip()
        return text or None

    def erp_import_init(self, process_id: str | int) -> Dict[str, Any]:
        """
        GET /api/process/{process_id}/erp-import/init

        Crea fila en process_erp_imports y debería devolver import_id + token
        (callback_token) para el deep-link / webhook.
        """
        pid = str(process_id).strip()
        if not pid:
            raise FacturiaApiError("process_id vacío")
        headers = self._require_auth()
        resp = self.session.get(
            self._url(f"/api/process/{pid}/erp-import/init"),
            headers=headers,
            timeout=self.timeout,
        )
        try:
            data = resp.json() if resp.content else None
        except ValueError:
            data = resp.text
        if resp.status_code >= 400:
            raise FacturiaApiError(
                f"erp-import/init falló ({resp.status_code}): {data}",
                status_code=resp.status_code,
                body=data,
            )
        return data if isinstance(data, dict) else {"raw": data}


_DMY_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_ISO_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def normalize_arca_date(raw: str) -> str:
    """Normaliza a ``YYYY-MM-DD``. Acepta también ``DD/MM/YYYY``."""
    s = (raw or "").strip()
    dmy = _DMY_RE.match(s)
    iso = _ISO_RE.match(s)
    if dmy:
        day, month, year = int(dmy.group(1)), int(dmy.group(2)), int(dmy.group(3))
    elif iso:
        year, month, day = int(iso.group(1)), int(iso.group(2)), int(iso.group(3))
    else:
        raise FacturiaApiError(f"Fecha inválida ({raw!r}). Usá DD/MM/YYYY o YYYY-MM-DD.")
    try:
        date(year, month, day)
    except ValueError as exc:
        raise FacturiaApiError(f"Fecha inválida ({raw!r}).") from exc
    return f"{year:04d}-{month:02d}-{day:02d}"


def rows_from_facturia_record(record: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Una fila de matching por factura ARCA (el json trae ``items`` vacíos)."""
    if not isinstance(record, dict):
        return []
    raw = record.get("json_data")
    if raw in (None, ""):
        raw = record.get("jsonData") if record.get("jsonData") not in (None, "") else record.get("json")
    obj: Any = raw
    for _ in range(2):
        if isinstance(obj, str):
            try:
                obj = json.loads(obj)
            except ValueError:
                return []
        else:
            break
    if not isinstance(obj, dict):
        return []
    out: List[Dict[str, Any]] = []
    for idx, wrap in enumerate(obj.get("facturas") or []):
        body = wrap.get("json") if isinstance(wrap, dict) else None
        fac = body.get("factura") if isinstance(body, dict) else None
        if not isinstance(fac, dict):
            continue
        prov = fac.get("proveedor") if isinstance(fac.get("proveedor"), dict) else {}
        nombre = str(prov.get("razon_social") or prov.get("nombre") or "").strip()
        iva = fac.get("iva_total")
        if iva in (None, ""):
            iva = fac.get("iva")
        out.append(
            {
                "__comprobante_idx": idx,
                "invoice_date": fac.get("fecha") or "",
                "l10n_latam_document_number": fac.get("numero_factura") or "",
                "partner_id": nombre,
                "__excel_proveedor": nombre,
                "cuit_proveedor": str(prov.get("cuit") or "").strip(),
                "tipo_comprobante": fac.get("tipo_comprobante") or "",
                "__fac_total": fac.get("total"),
                "__fac_subtotal": fac.get("subtotal"),
                "__fac_iva_monto": iva if iva not in (None, "") else 0,
                "invoice_line_ids/name": nombre,
                "invoice_line_ids/account_id": "",
                "invoice_line_ids/quantity": 1,
                "invoice_line_ids/price_unit": fac.get("total"),
            }
        )
    return out


# Un fallo de AFIP reciente no se reintenta solo: cada alta vuelve a abrir el login.
_RECENT_ARCA_FAILURE = timedelta(hours=2)
_AFIP_TIMEOUT_MESSAGE = (
    "AFIP no respondió: el login de ARCA cortó por timeout. "
    "No es que el período no tenga comprobantes. No inicies otro proceso ahora."
)


def parse_facturia_json(record: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Objeto de ``json_data``. ``{}`` si viene vacío o no parsea."""
    if not isinstance(record, dict):
        return {}
    obj: Any = record.get("json_data")
    for _ in range(2):
        if isinstance(obj, str):
            if not obj.strip():
                return {}
            try:
                obj = json.loads(obj)
            except ValueError:
                return {}
        else:
            break
    return obj if isinstance(obj, dict) else {}


def arca_invoice_count(record: Optional[Dict[str, Any]]) -> int:
    facturas = parse_facturia_json(record).get("facturas")
    return len(facturas) if isinstance(facturas, list) else 0


def arca_process_window(record: Optional[Dict[str, Any]]) -> Optional[Tuple[str, str, str]]:
    """``(desde ISO, hasta ISO, cuit)`` si el proceso es un alta ARCA."""
    obj = parse_facturia_json(record)
    desde = str(obj.get("fecha_desde") or "").strip()
    hasta = str(obj.get("fecha_hasta") or "").strip()
    if not desde or not hasta:
        return None
    try:
        cuit = normalize_cuit_delegado(str(obj.get("cuit_delegado") or ""))
        return normalize_arca_date(desde), normalize_arca_date(hasta), cuit
    except FacturiaApiError:
        return None


def _process_number_int(record: Dict[str, Any]) -> int:
    try:
        return int(str(record.get("process_number") or "0").strip() or 0)
    except (TypeError, ValueError):
        return 0


def _record_moment(record: Dict[str, Any]) -> Optional[datetime]:
    for key in ("updated_at", "created_at"):
        raw = str(record.get(key) or "").strip()
        if len(raw) < 19:
            continue
        try:
            return datetime.strptime(raw[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return None


def arca_failure_message(record: Optional[Dict[str, Any]]) -> Optional[str]:
    """Texto para el contador si ARCA falló sin facturas. None si hay comprobantes o sigue en curso."""
    if not isinstance(record, dict) or arca_invoice_count(record) > 0:
        return None
    obj = parse_facturia_json(record)
    stats = obj.get("estadisticas") if isinstance(obj.get("estadisticas"), dict) else {}
    errors = obj.get("facturas_errores") if isinstance(obj.get("facturas_errores"), list) else []
    status = str(record.get("status") or "").strip().lower()
    failed = status in {"failed", "error"} or str(stats.get("status") or "").lower() == "error" or bool(errors)
    if not failed:
        return None
    detail = ""
    for err in errors:
        if not isinstance(err, dict):
            continue
        vals = err.get("validaciones") or []
        if isinstance(vals, list) and vals:
            detail = str(vals[0] or "")
            break
    low = detail.lower()
    if "timeout" in low or "auth.afip" in low or "afip.gob.ar" in low:
        return _AFIP_TIMEOUT_MESSAGE
    if detail.strip():
        first = detail.strip().splitlines()[0][:240]
        return (
            f"ARCA no pudo bajar los comprobantes ({first}). "
            "No es que el período esté vacío. No inicies otro proceso ahora."
        )
    return (
        "ARCA falló y no trajo comprobantes. "
        "No es que el período esté vacío. No inicies otro proceso ahora."
    )


def _same_arca_window(
    record: Dict[str, Any],
    *,
    fecha_desde: str,
    fecha_hasta: str,
    cuit: str,
) -> bool:
    window = arca_process_window(record)
    if not window:
        return False
    desde, hasta, got_cuit = window
    if desde != fecha_desde or hasta != fecha_hasta:
        return False
    if cuit and got_cuit and got_cuit != cuit:
        return False
    return True


def pick_reusable_arca_process(
    records: List[Dict[str, Any]],
    *,
    fecha_desde: str,
    fecha_hasta: str,
    cuit: str = "",
) -> Optional[Dict[str, Any]]:
    """El success más nuevo con facturas para el mismo CUIT y fechas. No vuelve a pegarle a AFIP."""
    best: Optional[Dict[str, Any]] = None
    best_pn = -1
    for rec in records:
        if not isinstance(rec, dict):
            continue
        if str(rec.get("status") or "").strip().lower() != "success":
            continue
        if arca_invoice_count(rec) <= 0:
            continue
        if not _same_arca_window(rec, fecha_desde=fecha_desde, fecha_hasta=fecha_hasta, cuit=cuit):
            continue
        pn = _process_number_int(rec)
        if pn >= best_pn:
            best = rec
            best_pn = pn
    return best


def pick_recent_arca_failure(
    records: List[Dict[str, Any]],
    *,
    fecha_desde: str,
    fecha_hasta: str,
    cuit: str = "",
    now: Optional[datetime] = None,
) -> Optional[Dict[str, Any]]:
    """Fallo del mismo período en las últimas horas. Sin fecha, no bloquea un reintento."""
    moment = now or datetime.now()
    best: Optional[Dict[str, Any]] = None
    best_pn = -1
    for rec in records:
        if not isinstance(rec, dict) or not arca_failure_message(rec):
            continue
        if not _same_arca_window(rec, fecha_desde=fecha_desde, fecha_hasta=fecha_hasta, cuit=cuit):
            continue
        when = _record_moment(rec)
        if when is None or moment - when > _RECENT_ARCA_FAILURE:
            continue
        pn = _process_number_int(rec)
        if pn >= best_pn:
            best = rec
            best_pn = pn
    return best


def normalize_cuit_delegado(raw: str) -> str:
    """Dígitos del CUIT delegado. Vacío si no vino."""
    digits = re.sub(r"\D+", "", str(raw or ""))
    if not digits:
        return ""
    if len(digits) not in (10, 11):
        raise FacturiaApiError("cuit_delegado debe tener 11 dígitos.")
    return digits


def _is_validated_arca_connection(conn: Dict[str, Any]) -> bool:
    raw = conn.get("validado")
    if raw in (True, 1, "1"):
        return True
    if isinstance(raw, str) and raw.strip().lower() in {"true", "yes", "si", "sí"}:
        return True
    return False


def validated_cuit_delegados(connections: Optional[List[Dict[str, Any]]]) -> List[str]:
    """CUIT únicos con ``validado`` (mismo criterio que el select de Upload en FacturIA)."""
    out: List[str] = []
    seen: set[str] = set()
    for conn in connections or []:
        if not isinstance(conn, dict) or not _is_validated_arca_connection(conn):
            continue
        try:
            cuit = normalize_cuit_delegado(str(conn.get("cuit_delegado") or ""))
        except FacturiaApiError:
            continue
        if not cuit or cuit in seen:
            continue
        seen.add(cuit)
        out.append(cuit)
    return out


def _positive_int(raw: Any) -> Optional[int]:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _process_payload_candidates(payload: Any) -> List[Dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    candidates: List[Dict[str, Any]] = [payload]
    for key in ("data", "result", "payload", "process"):
        nested = payload.get(key)
        if isinstance(nested, dict):
            candidates.append(nested)
    return candidates


def extract_process_meta(payload: Any) -> Dict[str, Optional[int]]:
    """
    Separa el número de proceso de la UI / empresa del id interno global.

    En MySQL FacturIA:
    - ``process_number``: correlativo **por company_id** (el que ve el usuario en la lista)
    - ``id``: PK **global** del ambiente (no usar como process_number del matching)
    """
    process_number: Optional[int] = None
    global_id: Optional[int] = None
    company_id: Optional[int] = None
    for data in _process_payload_candidates(payload):
        if process_number is None:
            for key in ("process_number", "processNumber", "user_process_number"):
                process_number = _positive_int(data.get(key))
                if process_number is not None:
                    break
        if global_id is None:
            # Nunca tratar estos como process_number de la UI.
            for key in ("id", "process_id", "processId"):
                # Si el payload ya trajo process_number, `id` es el global.
                # Si solo trae process_id y no process_number, igual lo guardamos
                # como global_id (no como process_number).
                global_id = _positive_int(data.get(key))
                if global_id is not None:
                    break
        if company_id is None:
            for key in ("company_id", "empresa_id", "empresa", "companyId"):
                company_id = _positive_int(data.get(key))
                if company_id is not None:
                    break
    return {
        "process_number": process_number,
        "process_id": global_id,
        "company_id": company_id,
    }


_PROCESS_LIST_KEYS = (
    "Rows",
    "rows",
    "data",
    "Data",
    "result",
    "processes",
    "process",
    "items",
    "list",
    "records",
    "historial",
    "history",
)


def _json_list(chunk: Any) -> Optional[List[Any]]:
    if isinstance(chunk, str) and chunk.strip()[:1] in "[{":
        try:
            chunk = json.loads(chunk)
        except ValueError:
            return None
    if isinstance(chunk, list):
        return chunk
    if isinstance(chunk, dict) and chunk and all(str(key).isdigit() for key in chunk):
        return [chunk[key] for key in sorted(chunk, key=lambda item: int(item))]
    return None


def _process_list_rows(payload: Any, _depth: int = 0) -> List[Any]:
    """Filas de GET /api/process, también anidadas o con el JSON en string."""
    if _depth > 4:
        return []
    if isinstance(payload, str):
        listed = _json_list(payload)
        return listed or []
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for key in _PROCESS_LIST_KEYS:
        if key not in payload:
            continue
        chunk = payload.get(key)
        listed = _json_list(chunk)
        if listed and any(isinstance(item, dict) for item in listed):
            return listed
        if isinstance(chunk, dict):
            nested = _process_list_rows(chunk, _depth + 1)
            if nested:
                return nested
    return []


def record_matches_process_number(item: Any, want: str) -> bool:
    """El número de la UI, aunque la fila use processNumber."""
    target = str(want or "").strip()
    if not target or not isinstance(item, dict):
        return False
    found = extract_process_number(item)
    if found is not None and str(found) == target:
        return True
    return str(item.get("process_number") or "").strip() == target


def extract_process_number(payload: Any) -> Optional[int]:
    """
    Número de proceso de la empresa/usuario (UI), no el id global.

    No usa ``id`` / ``process_id`` como fallback: son la PK general.
    """
    meta = extract_process_meta(payload)
    return meta.get("process_number")


def resolve_process_number_from_global_id(global_id: int) -> Dict[str, Optional[int]]:
    """Si la API solo devolvió el id global, resuelve process_number + company_id en MySQL."""
    from facturia_matching.infra.config import (
        PROCESS_SCHEMA,
        _mysql_table_ref,
        get_mysql_connection,
        get_mysql_table_columns,
    )
    from facturia_matching.persistence.back_check import PROCESS_TABLE

    cols = {c.lower() for c in (get_mysql_table_columns(PROCESS_TABLE, PROCESS_SCHEMA) or [])}
    table_ref = _mysql_table_ref(PROCESS_SCHEMA, PROCESS_TABLE)
    where = ["`id` = %s"]
    if "deleted_at" in cols:
        where.append("`deleted_at` IS NULL")
    conn = get_mysql_connection()
    try:
        cur = conn.cursor(dictionary=True)
        try:
            cur.execute(
                f"SELECT `id`, `process_number`, `company_id` FROM {table_ref} "
                f"WHERE {' AND '.join(where)} LIMIT 1",
                (int(global_id),),
            )
            row = cur.fetchone()
            if not row:
                return {
                    "process_number": None,
                    "process_id": int(global_id),
                    "company_id": None,
                }
            return {
                "process_number": _positive_int(row.get("process_number")),
                "process_id": _positive_int(row.get("id")) or int(global_id),
                "company_id": _positive_int(row.get("company_id")),
            }
        finally:
            cur.close()
    finally:
        conn.close()


def coerce_process_number_meta(payload: Any) -> Dict[str, Optional[int]]:
    """
    Meta de alta: siempre prioriza process_number (empresa/UI).
    Si la API solo mandó id global, intenta resolverlo en MySQL.
    """
    meta = extract_process_meta(payload)
    if meta.get("process_number") is not None:
        return meta
    gid = meta.get("process_id")
    if gid is None:
        return meta
    try:
        resolved = resolve_process_number_from_global_id(int(gid))
    except Exception:
        return meta
    return {
        "process_number": resolved.get("process_number"),
        "process_id": resolved.get("process_id") or gid,
        "company_id": resolved.get("company_id") or meta.get("company_id"),
    }


def extract_init_callback(payload: Any) -> Tuple[Optional[int], str]:
    """Normaliza import_id + token desde respuesta de init (formas flexibles)."""
    if not isinstance(payload, dict):
        return None, ""
    candidates = [payload]
    for key in ("data", "result", "payload", "erp_import"):
        nested = payload.get(key)
        if isinstance(nested, dict):
            candidates.append(nested)

    import_id = None
    token = ""
    for data in candidates:
        for key in ("import_id", "erp_import_id", "process_erp_import_id", "id"):
            raw = data.get(key)
            if raw is None or isinstance(raw, bool):
                continue
            try:
                value = int(str(raw).strip())
            except ValueError:
                continue
            if value > 0:
                import_id = value
                break
        for key in ("token", "callback_token", "erp_token", "erp_import_token"):
            raw = data.get(key)
            if raw is not None and str(raw).strip():
                token = str(raw).strip()
                break
        if import_id is not None and token:
            break
    return import_id, token
