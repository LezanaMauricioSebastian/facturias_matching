"""Asiento resumen mensual Holistor (Importar → Asientos).

CSV canónico / filas clasificadas → líneas Debe/Haber → XLSX plantilla Holistor.
"""

from __future__ import annotations

import csv
import io
import os
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from openpyxl import Workbook

from facturia_matching.padron.holistor.holistor_plan import (
    account_by_code,
    is_imputable,
    materialize_plan,
    plan_loaded,
    resolve_integration,
    resolve_plan_selection,
    role_code,
)
from facturia_matching.padron.holistor.paths import resolve_holistor_file

HOLISTOR_ASIENTO_COLUMNS: List[str] = [
    "Fecha",
    "Orden",
    "Leyenda",
    "Número Asiento",
    "Tipo Cód.",
    "Cuenta Cód.",
    "Debe",
    "Haber",
    "Fecha Alternativa",
    "CC Cód.",
    "Anticuación",
    "Unidades",
    "Concepto",
]

HOLISTOR_TIPOS: Dict[str, str] = {
    "HAPE": "Apertura",
    "HAUT": "Automático",
    "HCIE": "Cierre",
    "HCMV": "Costo",
    "HIMPO": "Importado",
    "HIVC": "IVA Compras",
    "HIVV": "IVA Ventas",
    "HOTR": "Otro",
    "HRPG": "Refundición de Pérdidas y Ganancias",
    "HRT6": "Ajuste por Inflación",
    "HSYJ": "Sueldos y Jornales",
    "HUSR": "Manual",
}

_MONEY_Q = Decimal("0.01")
_NUM_RE = re.compile(
    r"[-+]?\d{1,3}(?:[.\s]\d{3})*(?:,\d+)?|"
    r"[-+]?\d+(?:,\d+)?|"
    r"[-+]?\d+(?:\.\d+)?"
)


def _env(name: str, *aliases: str, default: str = "") -> str:
    for key in (name, *aliases):
        val = (os.getenv(key) or "").strip()
        if val:
            return val
    return default


def default_proveedores_cuenta(path: Optional[Path] = None) -> str:
    """Env pisa al plan. Sin env, la cuenta «Proveedor 1» imputable de ese plan."""
    env = _env("HOLISTOR_PROVEEDORES_CUENTA", default="")
    if env:
        return env
    return role_code("proveedores", path)


def default_iva_cuenta(path: Optional[Path] = None) -> str:
    """Env pisa al plan. Sin env, «IVA Crédito Fiscal» de ese plan."""
    env = _env("HOLISTOR_IVA_CUENTA", default="")
    if env:
        return env
    return role_code("iva", path)


def default_mercaderia_cuenta(path: Optional[Path] = None) -> str:
    """Env pisa al plan. Sin env, alias MERC o descripción Mercaderías."""
    env = _env("HOLISTOR_MERCADERIA_CUENTA", default="")
    if env:
        return env
    return role_code("mercaderia", path)


def default_tipo_asiento() -> str:
    return _env("HOLISTOR_TIPO_ASIENTO", default="HIVC")


def parse_money(raw: Any) -> Decimal:
    if raw is None or raw == "":
        return Decimal("0")
    if isinstance(raw, Decimal):
        return raw.quantize(_MONEY_Q, rounding=ROUND_HALF_UP)
    if isinstance(raw, (int, float)):
        return Decimal(str(raw)).quantize(_MONEY_Q, rounding=ROUND_HALF_UP)
    s = str(raw).strip().replace("$", "").replace(" ", "")
    if not s:
        return Decimal("0")
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return Decimal(s).quantize(_MONEY_Q, rounding=ROUND_HALF_UP)
    except Exception:
        m = _NUM_RE.search(str(raw))
        return parse_money(m.group(0)) if m else Decimal("0")


def format_holistor_money(amount: Decimal) -> str:
    """Holistor suele aceptar decimal con coma; exportamos string es-AR sin símbolo."""
    n = amount.quantize(_MONEY_Q, rounding=ROUND_HALF_UP)
    neg = n < 0
    n = abs(n)
    ints, frac = f"{n:.2f}".split(".")
    groups: List[str] = []
    while ints:
        groups.insert(0, ints[-3:])
        ints = ints[:-3]
    body = ".".join(groups) + "," + frac
    return ("-" if neg else "") + body


def parse_date(raw: Any) -> Optional[date]:
    if raw is None or raw == "":
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = str(raw).strip()
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d/%m/%y", "%d-%m-%y"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def month_end(d: date) -> date:
    if d.month == 12:
        return date(d.year, 12, 31)
    first_next = date(d.year, d.month + 1, 1)
    return first_next.fromordinal(first_next.toordinal() - 1)


def format_date_holistor(d: date) -> str:
    return d.strftime("%d/%m/%Y")


_MES_NOMBRES = (
    "enero febrero marzo abril mayo junio julio agosto "
    "septiembre octubre noviembre diciembre"
).split()


def mes_nombre(d: date) -> str:
    return _MES_NOMBRES[d.month - 1]


def holistor_asiento_filename(
    *,
    fecha: Optional[date] = None,
    fecha_s: Optional[str] = None,
    year_month: Optional[str] = None,
    meses: Optional[Sequence[str]] = None,
    ext: str = "xlsx",
) -> str:
    """Nombre de descarga: un mes → ``holistor_asiento_febrero.xlsx``; varios → ``holistor_asientos.xlsx``."""
    suffix = (ext or "xlsx").lstrip(".") or "xlsx"
    month_keys = [str(m).strip() for m in (meses or ()) if str(m).strip()]
    if len(month_keys) > 1:
        return f"holistor_asientos.{suffix}"
    if len(month_keys) == 1 and not year_month:
        year_month = month_keys[0]
    d = fecha
    if d is None and fecha_s:
        d = parse_date(fecha_s)
    if d is None and year_month:
        try:
            y, m = year_month.split("-", 1)
            d = date(int(y), int(m), 1)
        except ValueError:
            d = None
    mes = mes_nombre(d) if d else "asiento"
    return f"holistor_asiento_{mes}.{suffix}"


def _norm_cuit(raw: Any) -> str:
    return re.sub(r"\D+", "", str(raw or ""))


# AFIP códigos frecuentes de nota de crédito (compras / ventas).
_AFIP_CREDIT_NOTE_CODES = {
    "3",
    "8",
    "13",
    "21",
    "28",
    "33",
    "43",
    "44",
    "45",
    "49",
    "53",
    "61",
    "63",
    "70",
    "83",
    "90",
    "110",
    "113",
    "203",
    "208",
    "213",
}


def _truthy_flag(raw: Any) -> bool:
    if raw is True or raw == 1:
        return True
    s = str(raw or "").strip().lower()
    return s in {"1", "true", "yes", "si", "sí", "nc", "credit_note"}


def _is_credit_note(row: Mapping[str, Any]) -> bool:
    """Detecta NC por flag, texto, código AFIP o voucher_type."""
    for key in (
        "es_nc",
        "is_credit_note",
        "is_nc",
        "nota_credito",
        "credit_note",
    ):
        if key in row and _truthy_flag(row.get(key)):
            return True

    for key in (
        "tipo_comprobante",
        "tipo",
        "doc_type",
        "Tipo",
        "voucher_type",
        "comprobante_tipo",
        "tipo_cbte",
        "CbteTipo",
        "cbte_tipo",
        "__fac_tipo",
    ):
        val = str(row.get(key) or "").strip().lower()
        if not val:
            continue
        if val in _AFIP_CREDIT_NOTE_CODES:
            return True
        if val in {"nc", "n/c", "n.c.", "n.c", "credit_note", "creditnote", "nota_credito"}:
            return True
        # ARCA manda «NC B», «NC A», «NCB» (no el texto «nota de crédito»).
        compact = val.replace(" ", "").replace("-", "").replace("_", "")
        if compact in {"nc", "nca", "ncb", "ncc", "ncm", "nce"}:
            return True
        if "credit" in val:
            return True
        if "crédito" in val or "credito" in val:
            return True
        if "nota" in val and "cred" in val:
            return True

    letra = str(row.get("letra") or row.get("Letra") or "").strip().upper()
    if letra == "NC":
        return True
    return False


def _normalize_nc_amounts(
    row: Mapping[str, Any],
    total: Decimal,
    neto: Decimal,
    iva: Decimal,
) -> Tuple[bool, Decimal, Decimal, Decimal]:
    """Una sola inversión: abs(montos) + flag NC.

    Evita el doble negativo cuando Claude manda NC tipada **y** importes < 0.
    """
    typed = _is_credit_note(row)
    signed = total < 0 or (neto < 0 and iva <= 0)
    is_nc = typed or signed
    return is_nc, abs(total), abs(neto), abs(iva)


@dataclass
class PadronCuentaRow:
    cuit: str = ""
    razon_social: str = ""
    cuenta_cod: str = ""
    cuenta_nombre: str = ""
    concepto_default: str = ""


def padron_row_from_mapping(raw: Mapping[str, Any]) -> PadronCuentaRow:
    return PadronCuentaRow(
        cuit=_norm_cuit(
            raw.get("cuit")
            or raw.get("CUIT")
            or raw.get("cuit_proveedor")
            or raw.get("vat")
            or raw.get("Vat")
        ),
        razon_social=str(
            raw.get("razon_social")
            or raw.get("proveedor")
            or raw.get("nombre")
            or raw.get("name")
            or ""
        ).strip(),
        cuenta_cod=str(
            raw.get("cuenta_cod")
            or raw.get("cuenta_contable")
            or raw.get("Cuenta Cód.")
            or raw.get("account_code")
            or ""
        ).strip(),
        cuenta_nombre=str(
            raw.get("cuenta_nombre") or raw.get("cuenta") or raw.get("account_name") or ""
        ).strip(),
        concepto_default=str(
            raw.get("concepto_default") or raw.get("concepto") or ""
        ).strip(),
    )


def padron_from_rows(rows: Sequence[Mapping[str, Any]]) -> List[PadronCuentaRow]:
    """Padrón inline (cualquier estudio): lista de dicts → filas tipadas."""
    out: List[PadronCuentaRow] = []
    for raw in rows or ():
        if not isinstance(raw, Mapping):
            continue
        row = padron_row_from_mapping(raw)
        if row.cuenta_cod and (row.cuit or row.razon_social):
            out.append(row)
    return out


def load_padron_proveedores_cuentas(path: Path) -> List[PadronCuentaRow]:
    rows: List[PadronCuentaRow] = []
    with Path(path).open(newline="", encoding="utf-8") as f:
        for raw in csv.DictReader(f):
            rows.append(padron_row_from_mapping(raw))
    return rows


def resolve_padron(
    *,
    padron_rows: Optional[Sequence[Mapping[str, Any]]] = None,
    padron_path: Optional[str | Path] = None,
    use_default_file: bool = True,
) -> List[PadronCuentaRow]:
    """Prioridad: ``padron_rows`` → path explícito → archivo default (si existe)."""
    if padron_rows:
        return padron_from_rows(padron_rows)
    if padron_path:
        p = Path(padron_path)
        return load_padron_proveedores_cuentas(p) if p.is_file() else []
    if use_default_file:
        p = default_padron_path()
        return load_padron_proveedores_cuentas(p) if p.is_file() else []
    return []


def match_cuenta_for_row(
    row: Mapping[str, Any],
    padron: Sequence[PadronCuentaRow],
) -> Tuple[str, str, str]:
    """Devuelve (cuenta_cod, cuenta_nombre, match_source)."""
    explicit = str(
        row.get("cuenta_cod")
        or row.get("cuenta_contable")
        or row.get("Cuenta Cód.")
        or row.get("invoice_line_ids/account_id")
        or row.get("account_id")
        or ""
    ).strip()
    if explicit:
        name = str(row.get("cuenta_nombre") or row.get("cuenta") or "").strip()
        return explicit, name, "explicit"

    cuit = _norm_cuit(
        row.get("cuit")
        or row.get("CUIT")
        or row.get("cuit_proveedor")
        or row.get("vat")
        or row.get("Vat")
        or row.get("__fac_cuit")
    )
    if cuit:
        for p in padron:
            if p.cuit and p.cuit == cuit and p.cuenta_cod:
                return p.cuenta_cod, p.cuenta_nombre, "cuit"

    nombre = str(
        row.get("proveedor_match")
        or row.get("proveedor")
        or row.get("Nombre de Proveedor")
        or row.get("__excel_proveedor")
        or row.get("partner_name")
        or row.get("razon_social")
        or ""
    ).strip().lower()
    if nombre:
        for p in padron:
            rs = p.razon_social.lower()
            if not rs:
                continue
            if rs == nombre or rs in nombre or nombre in rs:
                if p.cuenta_cod:
                    return p.cuenta_cod, p.cuenta_nombre, "nombre"
    return "", "", ""


@dataclass
class AsientoLine:
    fecha: str
    orden: int
    leyenda: str
    numero_asiento: int
    tipo_cod: str
    cuenta_cod: str
    debe: Decimal = Decimal("0")
    haber: Decimal = Decimal("0")
    concepto: str = ""
    fecha_alternativa: str = ""
    cc_cod: str = ""
    anticuacion: str = ""
    unidades: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "Fecha": self.fecha,
            "Orden": self.orden,
            "Leyenda": self.leyenda,
            "Número Asiento": self.numero_asiento,
            "Tipo Cód.": self.tipo_cod,
            "Cuenta Cód.": self.cuenta_cod,
            "Debe": format_holistor_money(self.debe) if self.debe else "",
            "Haber": format_holistor_money(self.haber) if self.haber else "",
            "Fecha Alternativa": self.fecha_alternativa,
            "CC Cód.": self.cc_cod,
            "Anticuación": self.anticuacion,
            "Unidades": self.unidades,
            "Concepto": self.concepto,
        }

    def as_row_list(self) -> List[Any]:
        d = self.as_dict()
        return [d[c] for c in HOLISTOR_ASIENTO_COLUMNS]


@dataclass
class BuildResult:
    lines: List[AsientoLine] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    unclassified: List[Dict[str, Any]] = field(default_factory=list)
    totals: Dict[str, str] = field(default_factory=dict)

    @property
    def balanced(self) -> bool:
        debe = sum((ln.debe for ln in self.lines), Decimal("0"))
        haber = sum((ln.haber for ln in self.lines), Decimal("0"))
        return debe == haber


def _row_amounts(row: Mapping[str, Any]) -> Tuple[Decimal, Decimal, Decimal]:
    """(total, neto, iva)."""
    total = parse_money(
        row.get("total")
        or row.get("monto")
        or row.get("Monto")
        or row.get("amount_total")
        or row.get("importe_total")
        or row.get("__fac_total")
    )
    iva = parse_money(
        row.get("iva")
        or row.get("iva_monto")
        or row.get("amount_tax")
        or row.get("IVA")
        or row.get("__fac_iva_monto")
    )
    neto = parse_money(
        row.get("neto")
        or row.get("subtotal")
        or row.get("Subtotal")
        or row.get("amount_untaxed")
        or row.get("importe_neto")
        or row.get("__fac_subtotal")
        or row.get("__fac_neto")
    )
    if neto == 0 and total:
        neto = (total - iva).quantize(_MONEY_Q, rounding=ROUND_HALF_UP)
    if total == 0 and (neto or iva):
        total = (neto + iva).quantize(_MONEY_Q, rounding=ROUND_HALF_UP)
    return total, neto, iva


def _group_rows_by_month(
    rows: Sequence[Mapping[str, Any]],
) -> Dict[Tuple[int, int], List[Mapping[str, Any]]]:
    by_month: Dict[Tuple[int, int], List[Mapping[str, Any]]] = {}
    for row in rows:
        d = parse_date(row.get("fecha") or row.get("Fecha") or row.get("invoice_date"))
        if not d:
            continue
        by_month.setdefault((d.year, d.month), []).append(row)
    return by_month


def build_asiento_resumen_compras(
    rows: Sequence[Mapping[str, Any]],
    *,
    padron: Sequence[PadronCuentaRow] = (),
    fecha: Optional[date] = None,
    numero_asiento: int = 1,
    tipo_cod: Optional[str] = None,
    leyenda: Optional[str] = None,
    proveedores_cuenta: Optional[str] = None,
    iva_cuenta: Optional[str] = None,
    default_cuenta: Optional[str] = None,
    year_month: Optional[str] = None,
    plan_path: Optional[Path] = None,
    empresa: Optional[str] = None,
    plan: Optional[str] = None,
    company_id: Optional[int | str] = None,
) -> BuildResult:
    """Agrega filas clasificadas a asiento(s) resumen Holistor.

    year_month: ``YYYY-MM`` para un solo mes. Si None, arma **todos** los meses
    del preview en un solo resultado (varios asientos / números / fechas) listo
    para un único XLSX de Importar → Asiento.

    ``plan`` / ``empresa`` eligen el plan de cuentas (Sheets FacturIA o fallback local).
    Sin empresa ni plan se usa el plan legado (demo / ``HOLISTOR_PLAN_CUENTAS``).
    """
    result = BuildResult()
    plan_slug = ""
    if plan_path is None and ((plan and str(plan).strip()) or (empresa and str(empresa).strip())):
        rec, err = resolve_plan_selection(
            empresa=str(empresa or "").strip(),
            plan=str(plan or "").strip(),
            company_id=company_id,
        )
        resolved = materialize_plan(record=rec, company_id=company_id) if rec else None
        if rec is None or resolved is None:
            who = str(plan or empresa or "").strip()
            msg = str((err or {}).get("error") or f"No hay plan de cuentas para {who}.")
            result.warnings.append(msg)
            return result
        plan_path = resolved
        plan_slug = str(rec["slug"])

    # Sin year_month: un asiento por mes, mismo archivo (Holistor separa por fecha/número).
    if not (year_month or "").strip():
        by_month = _group_rows_by_month(rows)
        if len(by_month) > 1:
            merged = BuildResult()
            month_keys: List[str] = []
            start_n = int(numero_asiento or 1)
            for offset, ((y, m), month_rows) in enumerate(sorted(by_month.items())):
                ym = f"{y:04d}-{m:02d}"
                month_keys.append(ym)
                part = build_asiento_resumen_compras(
                    month_rows,
                    padron=padron,
                    numero_asiento=start_n + offset,
                    tipo_cod=tipo_cod,
                    leyenda=leyenda,
                    proveedores_cuenta=proveedores_cuenta,
                    iva_cuenta=iva_cuenta,
                    default_cuenta=default_cuenta,
                    year_month=ym,
                    plan_path=plan_path,
                    company_id=company_id,
                )
                merged.lines.extend(part.lines)
                merged.warnings.extend(part.warnings)
                merged.unclassified.extend(part.unclassified)
                if not plan_slug:
                    plan_slug = str((part.totals or {}).get("empresa") or "")
            debe = sum((ln.debe for ln in merged.lines), Decimal("0"))
            haber = sum((ln.haber for ln in merged.lines), Decimal("0"))
            first = month_keys[0]
            last = month_keys[-1]
            merged.totals = {
                "debe": format_holistor_money(debe),
                "haber": format_holistor_money(haber),
                "diferencia": format_holistor_money(debe - haber),
                "fecha": (merged.lines[0].fecha if merged.lines else ""),
                "leyenda": leyenda or f"Compras ARCA {first} a {last}",
                "tipo_cod": (tipo_cod or default_tipo_asiento()).strip() or "HIVC",
                "filas_origen": str(sum(len(v) for v in by_month.values())),
                "empresa": plan_slug,
                "meses": ",".join(month_keys),
                "asientos": str(len(month_keys)),
            }
            if debe != haber:
                merged.warnings.append(
                    f"Asiento descuadrado: Debe {merged.totals['debe']} ≠ Haber {merged.totals['haber']}"
                )
            return merged

    tipo = (tipo_cod or default_tipo_asiento()).strip() or "HIVC"
    prov_cta = cuenta_cod_sin_rotulo(proveedores_cuenta or default_proveedores_cuenta(plan_path))
    iva_cta = cuenta_cod_sin_rotulo(iva_cuenta or default_iva_cuenta(plan_path))
    fallback_cta = cuenta_cod_sin_rotulo(default_cuenta or default_mercaderia_cuenta(plan_path))

    filtered: List[Mapping[str, Any]] = []
    inferred_month: Optional[Tuple[int, int]] = None
    if year_month:
        try:
            y, m = year_month.split("-", 1)
            inferred_month = (int(y), int(m))
        except ValueError:
            result.warnings.append(f"year_month inválido: {year_month}")

    for row in rows:
        d = parse_date(row.get("fecha") or row.get("Fecha") or row.get("invoice_date"))
        if inferred_month and d and (d.year, d.month) != inferred_month:
            continue
        if d and inferred_month is None and year_month is None:
            inferred_month = (d.year, d.month)
        filtered.append(row)

    if not filtered:
        result.warnings.append("No hay filas para el período.")
        return result

    if fecha is None:
        if inferred_month:
            fecha = month_end(date(inferred_month[0], inferred_month[1], 1))
        else:
            fechas = [
                parse_date(r.get("fecha") or r.get("Fecha") or r.get("invoice_date"))
                for r in filtered
            ]
            fechas = [d for d in fechas if d]
            fecha = month_end(max(fechas)) if fechas else date.today()

    fecha_s = format_date_holistor(fecha)
    ley = leyenda or f"Compras ARCA {mes_nombre(fecha)} {fecha.year}"

    total_proveedores = Decimal("0")
    total_iva = Decimal("0")
    por_cuenta: Dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    cuenta_names: Dict[str, str] = {}

    for row in filtered:
        total, neto, iva = _row_amounts(row)
        is_nc, total, neto, iva = _normalize_nc_amounts(row, total, neto, iva)
        sign = Decimal("-1") if is_nc else Decimal("1")
        total_proveedores += sign * total
        total_iva += sign * iva

        cuenta_cod, cuenta_nombre, src = match_cuenta_for_row(row, padron)
        cuenta_cod = cuenta_cod_sin_rotulo(cuenta_cod)
        if not cuenta_cod:
            if not fallback_cta:
                result.unclassified.append(
                    {
                        "proveedor": (
                            row.get("proveedor_match")
                            or row.get("proveedor")
                            or row.get("Nombre de Proveedor")
                        ),
                        "cuit": row.get("cuit") or row.get("CUIT"),
                        "total": str(total),
                        "motivo": "sin_match_padron",
                    }
                )
                result.warnings.append(
                    "Fila sin cuenta y sin default_cuenta: no se imputó el neto."
                )
                continue
            cuenta_cod = fallback_cta
            cuenta_nombre = cuenta_nombre or descripcion_cuenta(fallback_cta, plan_path)
            src = "default"
            result.unclassified.append(
                {
                    "proveedor": (
                        row.get("proveedor_match")
                        or row.get("proveedor")
                        or row.get("Nombre de Proveedor")
                    ),
                    "cuit": row.get("cuit") or row.get("CUIT"),
                    "total": str(total),
                    "tipo": row.get("tipo_comprobante") or row.get("tipo") or "",
                    "motivo": "sin_match_padron",
                }
            )
        # Solo validar imputable si hay plan cargado (evita falsos positivos en Cloud Run).
        if plan_loaded(plan_path) and cuenta_cod and not is_imputable(cuenta_cod, plan_path):
            result.warnings.append(
                f"Cuenta {cuenta_cod} no figura como imputable en el plan de cuentas."
            )
        por_cuenta[cuenta_cod] += sign * neto
        if cuenta_nombre:
            cuenta_names[cuenta_cod] = cuenta_nombre
        elif src:
            cuenta_names.setdefault(cuenta_cod, src)

    # Armar líneas: Debe (cuentas + IVA) / Haber (proveedores)
    lines: List[AsientoLine] = []
    orden = 1
    for cta, monto in sorted(por_cuenta.items(), key=lambda kv: kv[0]):
        if monto == 0:
            continue
        if monto > 0:
            lines.append(
                AsientoLine(
                    fecha=fecha_s,
                    orden=orden,
                    leyenda=ley,
                    numero_asiento=numero_asiento,
                    tipo_cod=tipo,
                    cuenta_cod=cta,
                    debe=monto,
                    concepto=concepto_sin_parentesis(cuenta_names.get(cta, ""), cta, plan_path),
                )
            )
        else:
            # NC neta: cuenta al haber
            lines.append(
                AsientoLine(
                    fecha=fecha_s,
                    orden=orden,
                    leyenda=ley,
                    numero_asiento=numero_asiento,
                    tipo_cod=tipo,
                    cuenta_cod=cta,
                    haber=abs(monto),
                    concepto=concepto_sin_parentesis(cuenta_names.get(cta, ""), cta, plan_path),
                )
            )
        orden += 1

    if total_iva != 0 and not iva_cta:
        result.warnings.append(
            "El plan no tiene una cuenta imputable «IVA Crédito Fiscal»."
        )
    elif total_iva != 0:
        if total_iva > 0:
            lines.append(
                AsientoLine(
                    fecha=fecha_s,
                    orden=orden,
                    leyenda=ley,
                    numero_asiento=numero_asiento,
                    tipo_cod=tipo,
                    cuenta_cod=iva_cta,
                    debe=total_iva,
                    concepto="IVA Crédito Fiscal",
                )
            )
        else:
            lines.append(
                AsientoLine(
                    fecha=fecha_s,
                    orden=orden,
                    leyenda=ley,
                    numero_asiento=numero_asiento,
                    tipo_cod=tipo,
                    cuenta_cod=iva_cta,
                    haber=abs(total_iva),
                    concepto="IVA Crédito Fiscal",
                )
            )
        orden += 1

    if total_proveedores != 0 and not prov_cta:
        result.warnings.append(
            "El plan no tiene una cuenta imputable «Proveedor 1»."
        )
    elif total_proveedores != 0:
        if total_proveedores > 0:
            lines.append(
                AsientoLine(
                    fecha=fecha_s,
                    orden=orden,
                    leyenda=ley,
                    numero_asiento=numero_asiento,
                    tipo_cod=tipo,
                    cuenta_cod=prov_cta,
                    haber=total_proveedores,
                    concepto="Proveedores",
                )
            )
        else:
            lines.append(
                AsientoLine(
                    fecha=fecha_s,
                    orden=orden,
                    leyenda=ley,
                    numero_asiento=numero_asiento,
                    tipo_cod=tipo,
                    cuenta_cod=prov_cta,
                    debe=abs(total_proveedores),
                    concepto="Proveedores",
                )
            )

    result.lines = lines
    debe = sum((ln.debe for ln in lines), Decimal("0"))
    haber = sum((ln.haber for ln in lines), Decimal("0"))
    ym_key = ""
    if year_month and inferred_month:
        ym_key = f"{inferred_month[0]:04d}-{inferred_month[1]:02d}"
    elif inferred_month:
        ym_key = f"{inferred_month[0]:04d}-{inferred_month[1]:02d}"
    result.totals = {
        "debe": format_holistor_money(debe),
        "haber": format_holistor_money(haber),
        "diferencia": format_holistor_money(debe - haber),
        "fecha": fecha_s,
        "leyenda": ley,
        "tipo_cod": tipo,
        "filas_origen": str(len(filtered)),
        "empresa": plan_slug,
        "meses": ym_key,
        "asientos": "1" if lines else "0",
    }
    if debe != haber:
        result.warnings.append(
            f"Asiento descuadrado: Debe {result.totals['debe']} ≠ Haber {result.totals['haber']}"
        )
    if plan_loaded(plan_path):
        for cta in (prov_cta, iva_cta):
            if cta and not is_imputable(cta, plan_path):
                result.warnings.append(
                    f"Cuenta sistema {cta} no imputable en el plan de cuentas."
                )
    return result


def _xlsx_money_cell(amount: Decimal) -> Optional[float]:
    """Holistor Validar: montos como número ≥ 0 (no string es-AR ni signos)."""
    n = amount.quantize(_MONEY_Q, rounding=ROUND_HALF_UP)
    if n == 0:
        return None
    return float(abs(n))


def cuenta_cod_sin_rotulo(codigo: str) -> str:
    """Saca el nombre entre paréntesis. El chat lo muestra; el Excel no."""
    raw = str(codigo or "").strip()
    return re.sub(r"\s*\([^)]*\)\s*", "", raw).strip()


def descripcion_cuenta(codigo: str, path: Optional[Path] = None) -> str:
    """Nombre del plan para ese código. Vacío si el plan no lo trae."""
    acc = account_by_code(cuenta_cod_sin_rotulo(codigo), path)
    if not acc:
        return ""
    return str(acc.get("descripcion") or "").strip()


def concepto_sin_parentesis(
    texto: str,
    codigo: str = "",
    path: Optional[Path] = None,
) -> str:
    """Texto de Concepto para el archivo: el nombre, sin ``(…)``."""
    raw = str(texto or "").strip()
    if raw in ("default", "cuit", "nombre") or "(" in raw:
        plan = descripcion_cuenta(codigo, path)
        if plan:
            return plan
        raw = re.sub(r"\s*\([^)]*\)", "", raw).strip()
        if raw in ("default", "cuit", "nombre"):
            return ""
    return raw


def format_cuenta_cod_export(codigo: str) -> str:
    """Código de cuenta para XLSX Holistor WEB.

    La máscara ``9.9.9.99.999`` se exporta **sin puntos** (``11501000``).
    Si se manda ``1.1.5.01.000`` como celda Excel, el importador lo coerce a
    número y busca la cuenta ``1`` → «La cuenta no existe…».
    Un rótulo ``1.1.5.01.000 (Mercaderías)`` se exporta solo como código.
    """
    raw = cuenta_cod_sin_rotulo(codigo)
    if not raw:
        return ""
    if raw.isdigit():
        return raw
    parts = raw.split(".")
    if len(parts) != 5 or not all(p.isdigit() for p in parts):
        return raw
    widths = (1, 1, 1, 2, 3)
    return "".join(p.zfill(w) for p, w in zip(parts, widths))


# Encabezados del ODS oficial (Orden/Leyenda con espacio final).
_HOLISTOR_XLSX_HEADERS: List[str] = [
    "Fecha",
    "Orden ",
    "Leyenda ",
    "Número Asiento",
    "Tipo Cód.",
    "Cuenta Cód.",
    "Debe",
    "Haber",
    "Fecha Alternativa",
    "CC Cód.",
    "Anticuación",
    "Unidades",
    "Concepto",
]


def _holistor_export_orden_y_numero(ln: AsientoLine) -> Tuple[int, int]:
    """Mapeo columnas Orden / Número Asiento para Holistor WEB.

    En CTB WEB la columna **Orden** es el n° de asiento dentro de la fecha
    (lo que en UI aparece como Orden 0001). Si mandamos 1..N por línea,
    Holistor crea N asientos de una línea (desbalanceados). Todas las líneas
    del resumen mensual comparten ``numero_asiento``; el orden de línea es el
    de las filas del archivo.
    """
    n = int(ln.numero_asiento or 1)
    return n, n


def asiento_line_from_dict(raw: Mapping[str, Any]) -> AsientoLine:
    """Reconstruye una línea desde ``as_dict()`` / JSON del preview.

    El link de descarga firma filas ya serializadas (fecha texto, montos es-AR,
    cuenta con puntos). Hay que volver a ``AsientoLine`` para exportar con
    ``lines_to_xlsx_bytes`` (fecha Excel, montos ≥ 0, cuenta sin puntos).
    """
    return AsientoLine(
        fecha=str(raw.get("Fecha") or raw.get("fecha") or "").strip(),
        orden=int(raw.get("Orden") or raw.get("orden") or 1),
        leyenda=str(raw.get("Leyenda") or raw.get("leyenda") or "").strip(),
        numero_asiento=int(
            raw.get("Número Asiento") or raw.get("numero_asiento") or raw.get("Orden") or 1
        ),
        tipo_cod=str(raw.get("Tipo Cód.") or raw.get("tipo_cod") or "HIVC").strip(),
        cuenta_cod=cuenta_cod_sin_rotulo(
            str(raw.get("Cuenta Cód.") or raw.get("cuenta_cod") or "")
        ),
        debe=parse_money(raw.get("Debe") if raw.get("Debe") not in (None, "") else 0),
        haber=parse_money(raw.get("Haber") if raw.get("Haber") not in (None, "") else 0),
        concepto=concepto_sin_parentesis(
            str(raw.get("Concepto") or raw.get("concepto") or ""),
            str(raw.get("Cuenta Cód.") or raw.get("cuenta_cod") or ""),
        ),
        fecha_alternativa=str(
            raw.get("Fecha Alternativa") or raw.get("fecha_alternativa") or ""
        ).strip(),
        cc_cod=str(raw.get("CC Cód.") or raw.get("cc_cod") or "").strip(),
        anticuacion=str(raw.get("Anticuación") or raw.get("anticuacion") or "").strip(),
        unidades=str(raw.get("Unidades") or raw.get("unidades") or "").strip(),
    )


def lines_from_export_dicts(rows: Sequence[Mapping[str, Any]]) -> List[AsientoLine]:
    out: List[AsientoLine] = []
    for raw in rows or ():
        if not isinstance(raw, Mapping):
            continue
        if not any(raw.get(col) not in (None, "") for col in HOLISTOR_ASIENTO_COLUMNS):
            continue
        out.append(asiento_line_from_dict(raw))
    return out


def lines_to_xlsx_bytes(lines: Sequence[AsientoLine]) -> bytes:
    """XLSX listo para Útiles → Importar → Asiento (Holistor acepta xls/xlsx, no ods).

    Fecha como date Excel ``DD/MM/YYYY``; Debe/Haber como float positivo
    (vacío si 0). Encabezados alineados al ODS oficial. Evita falsos
    «formato de fecha inválido» / «valor negativo» por strings es-AR.
    Cuenta sin puntos; Orden = Número Asiento = id de asiento (mismo en todas
    las líneas del mes).
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "Asientos"
    ws.append(_HOLISTOR_XLSX_HEADERS)
    for ln in lines:
        d = parse_date(ln.fecha) or ln.fecha
        debe = _xlsx_money_cell(ln.debe)
        haber = _xlsx_money_cell(ln.haber)
        orden_asiento, numero_asiento = _holistor_export_orden_y_numero(ln)
        row = [
            d,
            orden_asiento,
            ln.leyenda,
            numero_asiento,
            ln.tipo_cod,
            format_cuenta_cod_export(ln.cuenta_cod),
            debe,
            haber,
            ln.fecha_alternativa or None,
            ln.cc_cod or None,
            ln.anticuacion or None,
            ln.unidades or None,
            concepto_sin_parentesis(ln.concepto, ln.cuenta_cod) or None,
        ]
        ws.append(row)
        r = ws.max_row
        if isinstance(d, date):
            ws.cell(r, 1).number_format = "DD/MM/YYYY"
        # Cuenta como texto (máscara 9.9.9.99.999); evita coerción numérica.
        ws.cell(r, 6).number_format = "@"
        if debe is not None:
            ws.cell(r, 7).number_format = "#,##0.00"
        if haber is not None:
            ws.cell(r, 8).number_format = "#,##0.00"

    ws2 = wb.create_sheet("Tipos de asiento")
    for cod, nombre in HOLISTOR_TIPOS.items():
        ws2.append([cod, nombre])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def lines_to_csv_string(lines: Sequence[AsientoLine]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(HOLISTOR_ASIENTO_COLUMNS)
    for ln in lines:
        orden_asiento, numero_asiento = _holistor_export_orden_y_numero(ln)
        d = ln.as_dict()
        d["Orden"] = orden_asiento
        d["Número Asiento"] = numero_asiento
        d["Cuenta Cód."] = format_cuenta_cod_export(ln.cuenta_cod)
        d["Concepto"] = concepto_sin_parentesis(ln.concepto, ln.cuenta_cod)
        writer.writerow([d[c] for c in HOLISTOR_ASIENTO_COLUMNS])
    return buf.getvalue()


def line_para_chat(ln: AsientoLine) -> Dict[str, Any]:
    """Fila del preview. ``cuenta_nombre`` es para el chat; no es columna del Excel."""
    row = ln.as_dict()
    row["Cuenta Cód."] = cuenta_cod_sin_rotulo(ln.cuenta_cod)
    nombre = concepto_sin_parentesis(ln.concepto, ln.cuenta_cod) or descripcion_cuenta(
        ln.cuenta_cod
    )
    row["Concepto"] = nombre
    if nombre:
        row["cuenta_nombre"] = nombre
    return row


def apply_preview_number_format(
    payload: Dict[str, Any],
    fmt: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Reescribe Debe/Haber/totales del preview con el formato de la empresa.

    El XLSX no usa este payload: sigue exportando números. El JWT de descarga
    puede seguir firmando las filas en formato histórico; ``parse_money`` lee ambos.
    """
    from facturia_matching.core.number_format import format_money, normalize_number_format

    cfg = normalize_number_format(fmt)
    out = dict(payload or {})
    lines = []
    for row in out.get("lines") or []:
        if not isinstance(row, dict):
            lines.append(row)
            continue
        item = dict(row)
        if item.get("Debe") not in (None, ""):
            item["Debe"] = format_money(item.get("Debe"), cfg)
        if item.get("Haber") not in (None, ""):
            item["Haber"] = format_money(item.get("Haber"), cfg)
        lines.append(item)
    out["lines"] = lines
    totals = dict(out.get("totals") or {})
    for key in ("debe", "haber", "diferencia"):
        if totals.get(key) not in (None, ""):
            totals[key] = format_money(totals.get(key), cfg)
    out["totals"] = totals
    out["number_format"] = cfg
    return out


def build_preview_payload(result: BuildResult) -> Dict[str, Any]:
    return {
        "ok": result.balanced and not any("descuadrado" in w.lower() for w in result.warnings),
        "balanced": result.balanced,
        "totals": result.totals,
        "warnings": result.warnings,
        "unclassified": result.unclassified,
        "lines": [line_para_chat(ln) for ln in result.lines],
        "columns": HOLISTOR_ASIENTO_COLUMNS,
    }


def default_padron_path() -> Path:
    """Padrón CSV: ``HOLISTOR_PADRON_CUENTAS`` → package data → docs/fixtures."""
    return resolve_holistor_file(
        "padron_proveedores_cuentas.csv",
        env_var="HOLISTOR_PADRON_CUENTAS",
    )
