"""Coincidir con / Sugerir para cualquier columna vinculada del template.

Si el texto de la factura ya es un valor de la lista (mayúsculas, acentos,
S.A./S.R.L.), gana ese (coincidencia exacta / wire). Si Coincidir con es
CUIT/CUIL/DNI, el hit exacto del documento de la factura gana al nombre.

Concepto / categoría: sin tilde → historial de Gastos + fuzzy (≥ 72); con
tilde → IA primero (si no es exacto, se ajusta al más cercano).

Resto de columnas vinculadas (Sucursal, Forma de pago, Proveedor, …): con
tilde → IA / matching / memoria; sin tilde → no autocompletar (solo wire o
clave exacta del Sheet, p. ej. CUIT→nombre; el dropdown sigue para elegir a
mano). Campo vacío + tilde (Concepto static '', Sucursal, …) igual llama
DeepSeek con el JSON FacturIAs; sin contexto de factura no inventa.

Mes / Mes de pago se derivan de la fecha del comprobante (no IA/historial).
Estado de Deuda con default estático listado (Pagado) se conserva; sin señal
no se inventa otro valor del catálogo.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from rapidfuzz import fuzz

from facturia_matching.infra.normalization import normalize

DecisionKey = Tuple[int, str]


def _log_proveedor_drop(query: str, picked: str, path: str) -> None:
    return


def history_keys(col: Dict[str, Any]) -> List[str]:
    """Nombres con los que esta columna puede aparecer en la hoja Gastos."""
    parts = (
        col.get("header_label"),
        col.get("lookup_match_column"),
        col.get("lookup_return_column"),
    )
    blob = " ".join(str(p or "") for p in parts).casefold()
    for src, dst in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u")):
        blob = blob.replace(src, dst)
    keys: List[str] = []
    if "categoria" in blob:
        keys.append("categoria")
    if "concepto" in blob:
        keys.append("concepto")
    if "proveedor" in blob or "razon social" in blob:
        keys.append("proveedor")
    if "forma de pago" in blob or "formapago" in blob:
        keys.append("forma_pago")
    for part in parts:
        name = " ".join(normalize(part).lower().split())
        if name and name not in keys:
            keys.append(name)
    return keys


def _value_from_record(record: Dict[str, Any], keys: Sequence[str]) -> str:
    valores = record.get("valores") if isinstance(record.get("valores"), dict) else {}
    for key in keys:
        raw = str(record.get(key) or "").strip()
        if not raw:
            raw = str(valores.get(key) or "").strip()
        if raw:
            return raw
    return ""


def dominant_from_history(
    records: Optional[Sequence[Dict[str, Any]]],
    col: Dict[str, Any],
    proveedor: str,
    allowed: Sequence[str],
) -> str:
    """Valor más usado de esta columna para ese proveedor, si está en la lista."""
    from facturia_matching.padron.excel.concept_ai import _resolve_from_list
    from facturia_matching.padron.excel.excel import company_key

    prov_q = company_key(proveedor) or normalize(proveedor).upper()
    if not prov_q or not records:
        return ""
    keys = history_keys(col)
    pool: List[Dict[str, Any]] = []
    fuzzy_pool: List[Dict[str, Any]] = []
    for record in records:
        raw_name = record.get("proveedor") or ""
        rp = company_key(raw_name) or normalize(raw_name).upper()
        if not rp:
            continue
        if rp == prov_q:
            pool.append(record)
        elif min(len(prov_q), len(rp)) >= 4 and float(fuzz.token_set_ratio(prov_q, rp)) >= 90.0:
            fuzzy_pool.append(record)
    pool = pool or fuzzy_pool
    counts: Dict[str, int] = {}
    display: Dict[str, str] = {}
    for record in pool:
        raw = _value_from_record(record, keys)
        if not raw:
            continue
        canon = _resolve_from_list(raw, list(allowed)) if allowed else raw
        if allowed and not canon:
            continue
        label = canon or raw
        key = normalize(label).upper()
        counts[key] = counts.get(key, 0) + 1
        display[key] = label
    if not counts:
        return ""
    best = max(counts, key=lambda item: counts[item])
    return display.get(best) or ""


def fuzzy_lookup_value(
    col: Dict[str, Any],
    *,
    raw: str,
    descripcion: str,
    proveedor: str,
    options: Sequence[str],
    lookups: Optional[Dict[Any, Any]],
    records: Optional[Sequence[Dict[str, Any]]],
    header_excel: Optional[Dict[str, Any]],
    line_excel: Optional[Dict[str, Any]],
) -> str:
    """Nombre de la lista si la factura ya lo trae; si no, historial y fuzzy.

    Razón social: «LA ALEMANA S.R.L» es «La Alemana». El historial de otro
    proveedor (p. ej. Gran Crianza) no reemplaza ese nombre. Si ninguna
    opción es esa empresa, queda la más parecida de la lista.
    """
    from facturia_matching.padron.excel.excel import match_one, wire_listed_value
    from facturia_matching.padron.excel.template_lookup import (
        column_role,
        pipeline_suggestion,
        suggest_for,
    )

    role = column_role(col)
    # Si el texto de la factura ya es un valor de la lista (mismas letras,
    # ignorando mayúsculas, acentos y S.A./S.R.L.), se usa ese. El historial
    # no lo pisa: «EFECTIVO» es «Efectivo», no «(vacío)».
    listed_query = raw or (proveedor if role == "proveedor" else "")
    listed = wire_listed_value(listed_query, options) if str(listed_query or "").strip() else ""
    if listed:
        return listed

    def _keep(value: str) -> str:
        if role != "proveedor":
            return str(value or "").strip()
        from facturia_matching.padron.excel.excel import accept_proveedor_pick

        return accept_proveedor_pick(raw, value)

    hist = dominant_from_history(records, col, proveedor, options)
    if hist:
        kept = _keep(hist)
        if kept:
            return kept
        if role == "proveedor":
            _log_proveedor_drop(raw, hist, "historial")
    exact = suggest_for(col, raw, lookups)
    if exact:
        # Clave exacta de la lista (CUIT→nombre): no es fuzzy de razón social.
        if role == "proveedor":
            return str(exact).strip()
        kept = _keep(exact)
        if kept:
            return kept
    queries = (raw, proveedor) if role == "proveedor" else (raw, descripcion, proveedor)
    for query in queries:
        hit = match_one(query, list(options)) if str(query or "").strip() else None
        if not hit:
            continue
        kept = _keep(hit[0])
        if kept:
            return kept
        if role == "proveedor":
            _log_proveedor_drop(raw, hit[0], "fuzzy")

    piped = pipeline_suggestion(col, header_excel, line_excel)
    if not piped:
        return ""
    from facturia_matching.padron.excel.concept_ai import _resolve_from_list

    resolved = _resolve_from_list(piped, list(options)) or ""
    kept = _keep(resolved)
    if role == "proveedor" and resolved and not kept:
        _log_proveedor_drop(raw, resolved, "pipeline")
    return kept


def _snap_listed_value(raw: str, options: Sequence[str]) -> str:
    """Opción más cercana de la lista. La IA ya eligió; solo hay que clavarla."""
    from facturia_matching.padron.excel.excel import fold_text

    query = fold_text(raw)
    if not query or not options:
        return ""
    best: Optional[Tuple[Tuple[float, int], str]] = None
    for opt in options:
        label = str(opt or "").strip()
        if not label:
            continue
        score = float(fuzz.token_set_ratio(query, fold_text(label)))
        rank = (score, -len(label))
        if best is None or rank > best[0]:
            best = (rank, label)
    if best is None or best[0][0] <= 0:
        return ""
    return best[1]


def suggest_lookup_columns(
    *,
    columns: Sequence[Dict[str, Any]],
    proveedor: str,
    descripciones: Sequence[str],
    examples: Sequence[Dict[str, Any]],
    company_id: int = 0,
) -> Dict[str, str]:
    """Una llamada: cada columna tildada elige un valor de su lista."""
    from facturia_matching.padron.excel.concept_ai import (
        _call_deepseek,
        _parse_json_array,
        _resolve_from_list,
        is_concept_ai_enabled,
    )

    pending = [c for c in columns if c.get("options")]
    if not pending or not is_concept_ai_enabled():
        return {}
    prompt = _build_prompt(
        proveedor=proveedor,
        descripciones=list(descripciones or []),
        columns=pending,
        examples=list(examples or []),
    )
    try:
        raw = _call_deepseek(prompt, max_tokens=min(80 * len(pending) + 64, 800))
        parsed = _parse_json_array(raw)
    except Exception:
        return {}
    by_name = {str(c.get("name") or ""): list(c.get("options") or []) for c in pending}
    out: Dict[str, str] = {}
    for i, obj in enumerate(parsed):
        name = str(obj.get("col") or obj.get("columna") or obj.get("name") or "").strip()
        if not name and i < len(pending):
            name = str(pending[i].get("name") or "")
        options = by_name.get(name) or []
        if not options:
            for label, opts in by_name.items():
                if normalize(label).upper() == normalize(name).upper():
                    name = label
                    options = opts
                    break
        answer = str(obj.get("valor") or obj.get("value") or "")
        value = _resolve_from_list(answer, options)
        if not value and options:
            value = _snap_listed_value(answer, options)
        if name and value:
            out[name] = value
    return out


def _build_prompt(
    *,
    proveedor: str,
    descripciones: Sequence[str],
    columns: Sequence[Dict[str, Any]],
    examples: Sequence[Dict[str, Any]],
) -> str:
    lines = [
        "Sos un asistente que completa columnas de una planilla de gastos.",
        "Para cada columna elegí UN valor, SOLO de su lista permitida.",
        "Si el historial del cliente ya usó un valor para este proveedor, preferilo.",
        'Respondé ÚNICAMENTE un JSON array (sin markdown):',
        '[{"col":"nombre de la columna","valor":"..."}]',
        "",
        f'Proveedor: "{normalize(proveedor) or "(desconocido)"}"',
        "",
        "Texto de la factura:",
    ]
    for desc in descripciones:
        text = normalize(desc)
        if text:
            lines.append(f'- "{text}"')
    lines.append("")
    lines.append("Columnas a completar:")
    for col in columns:
        lines.append(f'- {col.get("name")}:')
        raw = normalize(col.get("raw") or "")
        if raw:
            lines.append(f'  Texto de la factura: "{raw}"')
        for opt in col.get("options") or []:
            lines.append(f"  - {opt}")
    if examples:
        lines.append("")
        lines.append("Historial del cliente (lo que ya cargó):")
        for ex in examples[:20]:
            bits = []
            for key in ("proveedor", "concepto", "categoria", "descripcion"):
                val = str(ex.get(key) or "").strip()
                if val:
                    bits.append(f'{key}="{val}"')
            valores = ex.get("valores") if isinstance(ex.get("valores"), dict) else {}
            for key, val in valores.items():
                text = str(val or "").strip()
                if text and key not in ("proveedor", "concepto", "categoria", "descripcion"):
                    bits.append(f'{key}="{text}"')
            if bits:
                lines.append("  - " + " ".join(bits))
    return "\n".join(lines)


def _is_forma_pago_col(col: Dict[str, Any]) -> bool:
    from facturia_matching.padron.excel.template_lookup import column_role

    return column_role(col) == "forma_pago"


def _fold_header_part(raw: Any) -> str:
    label = str(raw or "").strip().casefold()
    for src, dst in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u")):
        label = label.replace(src, dst)
    return " ".join(label.split())


def _mes_kind(col: Dict[str, Any]) -> str:
    """``mes`` / ``mes_pago`` si la columna es Mes o Mes de pago; si no, ``""``."""
    for part in (
        col.get("header_label"),
        col.get("lookup_match_column"),
        col.get("lookup_return_column"),
    ):
        key = _fold_header_part(part)
        if key == "mes de pago":
            return "mes_pago"
        if key == "mes":
            return "mes"
    return ""


def _is_estado_deuda_col(col: Dict[str, Any]) -> bool:
    for part in (
        col.get("header_label"),
        col.get("lookup_match_column"),
        col.get("lookup_return_column"),
    ):
        key = _fold_header_part(part)
        if key == "estado" or ("estado" in key and ("deuda" in key or "pago" in key)):
            return True
    return False


def _month_listed_from_factura(
    col: Dict[str, Any],
    fac: Dict[str, Any],
    options: Sequence[str],
) -> Optional[str]:
    """Mes listado desde la fecha de la factura, o ``""`` si no hay fecha.

    ``None`` si la columna no es Mes / Mes de pago. No usa IA ni historial.
    Mes de pago: fecha de pago; si falta, la misma fecha del comprobante.
    """
    kind = _mes_kind(col)
    if not kind:
        return None
    from facturia_matching.padron.excel.excel import wire_listed_value
    from facturia_matching.padron.excel.pepe_schema import month_name_es_from_date
    from facturia_matching.padron.excel.process_to_invoice import factura_to_invoice_input

    inv = factura_to_invoice_input(fac if isinstance(fac, dict) else {})
    if kind == "mes_pago":
        name = month_name_es_from_date(str(inv.get("fecha_pago") or ""))
        if not name:
            name = month_name_es_from_date(str(inv.get("fecha") or ""))
    else:
        name = month_name_es_from_date(str(inv.get("fecha") or ""))
    if not name:
        return ""
    return wire_listed_value(name, options) or ""


def _static_listed_value(col: Dict[str, Any], options: Sequence[str]) -> str:
    """Default estático del template si ya es un valor de la lista (p. ej. Pagado)."""
    if str(col.get("source_type") or "").strip().lower() != "static":
        return ""
    raw = str(col.get("source_value") or "").strip()
    if not raw:
        return ""
    from facturia_matching.padron.excel.excel import wire_listed_value

    return wire_listed_value(raw, options) or ""


def _ordered_linked(columns: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Forma de pago al final: usa el concepto/producto ya decidido como clave."""
    from facturia_matching.padron.excel.template_lookup import lookup_key

    linked = [c for c in columns if lookup_key(c)]
    head = [c for c in linked if not _is_forma_pago_col(c)]
    tail = [c for c in linked if _is_forma_pago_col(c)]
    return head + tail


def _concepto_context(
    out: Dict[DecisionKey, str],
    idx: int,
    columns: Sequence[Dict[str, Any]],
    descripciones: Sequence[str],
) -> str:
    from facturia_matching.padron.excel.template_lookup import column_role, lookup_key

    for col in columns:
        if not lookup_key(col):
            continue
        role = column_role(col)
        name = str(col.get("header_label") or "")
        # «Descripcion linea 1» con lista Conceptos cuenta como concepto.
        if role == "concepto" or (
            not role and "descripcion" in name.casefold()
        ):
            hit = str(out.get((idx, name)) or "").strip()
            if hit:
                return hit
    return descripciones[0] if descripciones else ""


def build_lookup_decisions(
    columns: Sequence[Dict[str, Any]],
    facturas: Sequence[Dict[str, Any]],
    by_idx: Dict[int, List[Dict[str, Any]]],
    lookups: Optional[Dict[Any, Any]],
    gastos_records: Optional[Sequence[Dict[str, Any]]] = None,
    company_id: int = 0,
    template_id: int = 0,
    sheet_memory: Optional[Dict[str, Dict[str, str]]] = None,
) -> Dict[DecisionKey, str]:
    """Valor por (comprobante, columna) para cada columna con Coincidir con."""
    from facturia_matching.infra.normalization import normalize as norm
    from facturia_matching.padron.excel.gastos_history import top_k_examples
    from facturia_matching.padron.excel.template_lookup import (
        column_role,
        lookup_key,
        options_for,
        suggest_enabled,
    )
    from facturia_matching.persistence.template_sheet_memory import (
        fetch_sheet_memory_index,
        lookup_sheet_memory,
    )

    linked = _ordered_linked(columns)
    if not linked:
        return {}
    memory = sheet_memory
    if memory is None and company_id and template_id:
        memory = fetch_sheet_memory_index(int(company_id), int(template_id))
    memory = memory or {}
    out: Dict[DecisionKey, str] = {}

    def _decide_column(
        *,
        col: Dict[str, Any],
        idx: int,
        fac: Dict[str, Any],
        header_excel: Dict[str, Any],
        excel_lines: List[Dict[str, Any]],
        proveedor: str,
        items: List[Any],
        descripciones: List[str],
        ai_columns: List[Dict[str, Any]],
        allow_forma_memory: bool,
    ) -> None:
        name = str(col.get("header_label") or "")
        options = options_for(col, lookups)
        if not options:
            return
        # Mes / Mes de pago: siempre desde la fecha del comprobante (marzo ≠ IA/historial).
        month_pick = _month_listed_from_factura(col, fac, options)
        if month_pick is not None:
            out[(idx, name)] = month_pick
            return
        raw = _raw_for(col, fac, items[:1][0] if items else {}, header_excel)
        from facturia_matching.padron.excel.template_lookup import document_lookup_hit

        # Coincidir con CUIT: el documento de la factura gana al nombre OCR.
        cuit_hit = document_lookup_hit(col, fac, lookups)
        if cuit_hit:
            out[(idx, name)] = cuit_hit
            return
        from facturia_matching.padron.excel.excel import wire_listed_value

        wired = wire_listed_value(raw, options) if str(raw or "").strip() else ""
        if not wired and column_role(col) == "proveedor":
            wired = wire_listed_value(proveedor, options)
        if wired:
            out[(idx, name)] = wired
            if column_role(col) == "proveedor":
                from facturia_matching.padron.excel.excel import accept_proveedor_pick

                same = bool(accept_proveedor_pick(raw, wired))
                _log_proveedor_drop(raw, wired, "wire_ok" if same else "wire")
            return
        # Default estático listado (Estado de Deuda = Pagado): no lo pisa IA/historial.
        static_pick = _static_listed_value(col, options)
        if static_pick:
            out[(idx, name)] = static_pick
            return
        # Estado sin OCR/estático: vacío. No inventar Debe por historial ni DeepSeek.
        if _is_estado_deuda_col(col):
            out[(idx, name)] = ""
            return
        if column_role(col) == "proveedor" and not str(raw or "").strip():
            # Sin razón social no se completa con «Otros» ni con otra empresa.
            out[(idx, name)] = ""
            _log_proveedor_drop(raw, "", "sin_nombre")
            return
        role = column_role(col)
        # Sin tilde fuera de concepto/categoría: no IA, no historial/fuzzy, no
        # memoria. Solo wire (arriba) o clave exacta del Sheet (CUIT→nombre).
        if not suggest_enabled(col) and role not in ("concepto", "categoria"):
            from facturia_matching.padron.excel.template_lookup import (
                lookup_raw_key,
                suggest_for,
            )

            key = lookup_raw_key(col, fac, raw)
            out[(idx, name)] = str(suggest_for(col, key, lookups) or "").strip()
            return
        if (
            suggest_enabled(col)
            and allow_forma_memory
            and _is_forma_pago_col(col)
            and memory
        ):
            concept = _concepto_context(out, idx, columns, descripciones)
            learned = lookup_sheet_memory(
                memory,
                field="forma_pago",
                concepto=concept,
                proveedor=proveedor,
                descripciones=list(descripciones) + ([concept] if concept else []),
                allowed=options,
            )
            if learned:
                out[(idx, name)] = learned
                return
        desc = descripciones[0] if descripciones else ""
        # Concepto static '': raw del campo vacío (no copiar ítem / descripcion_linea_1).
        # El batch de IA igual recibe `descripciones` como contexto del JSON FacturIAs.
        match_desc = _match_descripcion(col, role, desc)
        has_field_text = bool(
            str(raw or "").strip()
            or (role == "proveedor" and str(proveedor or "").strip())
            or (role in ("concepto", "categoria") and str(match_desc or "").strip())
        )
        invoice_context = bool(
            str(proveedor or "").strip()
            or any(str(d or "").strip() for d in descripciones)
        )
        if suggest_enabled(col):
            # Vacío + tilde (Concepto/Categoría/Sucursal, …): DeepSeek elige de la
            # lista con proveedor + ítems del JSON. Sin ningún contexto de factura
            # no inventar: solo historial/fuzzy (suele quedar vacío).
            if not has_field_text and not invoice_context:
                out[(idx, name)] = fuzzy_lookup_value(
                    col,
                    raw=raw,
                    descripcion=match_desc,
                    proveedor=proveedor,
                    options=options,
                    lookups=lookups,
                    records=gastos_records,
                    header_excel=header_excel,
                    line_excel=excel_lines[0] if excel_lines else {},
                )
                return
            ai_columns.append(
                {
                    "name": name,
                    "options": options,
                    "col": col,
                    "raw": raw,
                    "invoice_name": raw if role == "proveedor" else "",
                }
            )
            return
        # Concepto / categoría sin tilde: historial + fuzzy (sigue pudiendo llenar).
        out[(idx, name)] = fuzzy_lookup_value(
            col,
            raw=raw,
            descripcion=match_desc,
            proveedor=proveedor,
            options=options,
            lookups=lookups,
            records=gastos_records,
            header_excel=header_excel,
            line_excel=excel_lines[0] if excel_lines else {},
        )

    for idx, fac in enumerate(facturas or []):
        if not isinstance(fac, dict):
            fac = {}
        excel_lines = by_idx.get(idx) or []
        header_excel = excel_lines[0] if excel_lines else {}
        proveedor = _proveedor_for_history(fac, header_excel, linked, lookups)
        items = fac.get("items") if isinstance(fac.get("items"), list) else []
        descripciones = [
            norm((it or {}).get("descripcion"))
            for it in items
            if isinstance(it, dict) and norm((it or {}).get("descripcion"))
        ]
        non_forma = [c for c in linked if not _is_forma_pago_col(c)]
        forma_cols = [c for c in linked if _is_forma_pago_col(c)]
        # 1) Concepto/proveedor/categoría (incl. IA) para tener la clave de producto.
        ai_columns: List[Dict[str, Any]] = []
        for col in non_forma:
            _decide_column(
                col=col,
                idx=idx,
                fac=fac,
                header_excel=header_excel,
                excel_lines=excel_lines,
                proveedor=proveedor,
                items=items,
                descripciones=descripciones,
                ai_columns=ai_columns,
                allow_forma_memory=False,
            )
        if ai_columns:
            examples = top_k_examples(
                list(gastos_records or []),
                proveedor=proveedor,
                descripcion=descripciones[0] if descripciones else "",
                k=15,
            )
            picked = suggest_lookup_columns(
                columns=ai_columns,
                proveedor=proveedor,
                descripciones=descripciones,
                examples=examples,
                company_id=company_id,
            )
            _apply_ai_picks(
                out,
                idx=idx,
                specs=ai_columns,
                picked=picked,
                proveedor=proveedor,
                descripciones=descripciones,
                lookups=lookups,
                gastos_records=gastos_records,
                header_excel=header_excel,
                excel_lines=excel_lines,
            )
        # 2) Forma de pago: memoria por producto, luego IA/fuzzy.
        ai_forma: List[Dict[str, Any]] = []
        for col in forma_cols:
            _decide_column(
                col=col,
                idx=idx,
                fac=fac,
                header_excel=header_excel,
                excel_lines=excel_lines,
                proveedor=proveedor,
                items=items,
                descripciones=descripciones,
                ai_columns=ai_forma,
                allow_forma_memory=True,
            )
        if ai_forma:
            concept = _concepto_context(out, idx, columns, descripciones)
            examples = top_k_examples(
                list(gastos_records or []),
                proveedor=proveedor,
                descripcion=concept or (descripciones[0] if descripciones else ""),
                k=15,
            )
            picked = suggest_lookup_columns(
                columns=ai_forma,
                proveedor=proveedor,
                descripciones=descripciones,
                examples=examples,
                company_id=company_id,
            )
            _apply_ai_picks(
                out,
                idx=idx,
                specs=ai_forma,
                picked=picked,
                proveedor=proveedor,
                descripciones=descripciones,
                lookups=lookups,
                gastos_records=gastos_records,
                header_excel=header_excel,
                excel_lines=excel_lines,
            )
    return out


def _apply_ai_picks(
    out: Dict[DecisionKey, str],
    *,
    idx: int,
    specs: Sequence[Dict[str, Any]],
    picked: Dict[str, str],
    proveedor: str,
    descripciones: Sequence[str],
    lookups: Optional[Dict[Any, Any]],
    gastos_records: Optional[Sequence[Dict[str, Any]]],
    header_excel: Dict[str, Any],
    excel_lines: Sequence[Dict[str, Any]],
) -> None:
    """IA de cualquier columna tildada; si no deja valor, el más parecido."""
    from facturia_matching.padron.excel.excel import (
        _is_generic_proveedor,
        closest_proveedor_option,
        fold_text,
        match_one,
    )
    from facturia_matching.padron.excel.template_lookup import column_role

    desc = descripciones[0] if descripciones else ""
    line = excel_lines[0] if excel_lines else {}
    for spec in specs:
        name = str(spec.get("name") or "")
        value = str(picked.get(name) or "")
        col = spec.get("col") if isinstance(spec.get("col"), dict) else {}
        options = list(spec.get("options") or [])
        raw = str(spec.get("raw") or "")
        if column_role(col) == "proveedor":
            raw = str(spec.get("invoice_name") or raw)
        role = column_role(col)
        match_desc = _match_descripcion(col, role, desc)
        query = raw or ("" if role == "proveedor" else match_desc)
        generic = _is_generic_proveedor(value) or (
            role in ("concepto", "categoria")
            and fold_text(value) in {"OTRO", "OTROS", "OTRA", "OTRAS"}
        )
        if value and generic and str(query or "").strip():
            hit = match_one(query, options)
            if hit and not _is_generic_proveedor(hit[0]):
                value = hit[0]
            elif role in ("concepto", "categoria"):
                # «Servicio QA…» no llega a min_score 72 vs «Servicios»; usar el más cercano.
                closer = closest_proveedor_option(query, options)
                if closer and fold_text(closer) not in {"OTRO", "OTROS", "OTRA", "OTRAS"}:
                    value = closer
        if not value:
            value = fuzzy_lookup_value(
                col,
                raw=raw,
                descripcion=match_desc,
                proveedor=proveedor,
                options=options,
                lookups=lookups,
                records=gastos_records,
                header_excel=header_excel,
                line_excel=line,
            )
        if not value and str(query or "").strip():
            value = closest_proveedor_option(query, options)
        # La celda solo puede mostrar un valor de ESTA lista. «Bebidas» o
        # «Insumos» son conceptos: si llegaron acá, se ajustan a la categoría.
        if options and value:
            from facturia_matching.padron.excel.concept_ai import _resolve_from_list

            if not _resolve_from_list(value, options):
                value = _snap_listed_value(value, options) or (
                    closest_proveedor_option(query, options)
                    if str(query or "").strip()
                    else ""
                )
        out[(idx, name)] = value


def _match_descripcion(col: Dict[str, Any], role: str, desc: str) -> str:
    """Texto de ítem usable como query fuzzy de ESTA columna (no el raw OCR).

    Concepto con origen estático: el valor del campo queda vacío (no hereda
    `descripcion_linea_1` / ítem). El prompt de DeepSeek igual recibe los
    textos de ítem vía `descripciones` del comprobante. Categoría sí puede
    usar ese texto como query fuzzy aunque su origen sea estático vacío.
    """
    if (
        role == "concepto"
        and str(col.get("source_type") or "").strip().lower() == "static"
    ):
        return ""
    return str(desc or "")


def _raw_for(
    col: Dict[str, Any],
    fac: Dict[str, Any],
    item: Dict[str, Any],
    header_excel: Dict[str, Any],
) -> str:
    from facturia_matching.padron.excel.template_entrega import _raw_source_value
    from facturia_matching.padron.excel.template_lookup import column_role

    source_type = str(col.get("source_type") or "canonical").strip().lower()
    source_key = str(col.get("source_value") or "").strip()
    item_dict = item if isinstance(item, dict) else {}
    # Estático: el valor del template es el raw (incl. vacío). No heredar
    # descripción de ítem / cabecera — eso alimentaba Concepto con OCR basura.
    if source_type == "static":
        return normalize(col.get("source_value") or "")
    raw = _raw_source_value(
        fac,
        item_dict,
        source_key,
        header_excel,
        header_excel,
        overlay=False,
    )
    from facturia_matching.padron.excel.template_lookup import lookup_raw_key

    raw = lookup_raw_key(col, fac, raw)
    if str(raw or "").strip():
        return raw
    # Plantillas tipo test_plantilla1 mapean concepto a cabecera.descripcion_linea_1
    # (vacío en OCR multi-ítem). Sin texto no hay fuzzy/IA ni memoria de forma.
    role = column_role(col)
    header = str(col.get("header_label") or "").casefold()
    # Proveedor y forma de pago no heredan la descripción del ítem.
    # Categoría sí: su origen no puede ser el de Concepto, porque la preview
    # guarda la edición sobre ese origen y las dos columnas quedarían iguales.
    if role not in ("proveedor", "forma_pago") and (
        role in ("concepto", "categoria")
        or "descripcion" in header
        or "concepto" in header
        or not source_key
    ):
        fallback = normalize(item_dict.get("descripcion") or "")
        if fallback:
            return fallback
    return raw or ""


def _proveedor_for_history(
    fac: Dict[str, Any],
    header_excel: Dict[str, Any],
    columns: Sequence[Dict[str, Any]],
    lookups: Optional[Dict[Any, Any]],
) -> str:
    """Proveedor del historial: el nombre de la factura si está en la lista.

    `__excel_proveedor` solo se usa cuando es la misma empresa. Si el match
    Excel dijo Gran Crianza y la factura dice La Alemana, el historial es el
    de La Alemana.
    """
    from facturia_matching.infra.normalization import normalize as norm
    from facturia_matching.padron.excel.excel import pick_listed_company, same_company
    from facturia_matching.padron.excel.template_lookup import column_role, options_for

    prov = fac.get("proveedor") if isinstance(fac.get("proveedor"), dict) else {}
    invoice_name = norm(prov.get("razon_social") or prov.get("nombre") or "")
    excel_name = str((header_excel or {}).get("__excel_proveedor") or "").strip()
    options: List[str] = []
    for col in columns:
        if column_role(col) != "proveedor":
            continue
        options = options_for(col, lookups)
        if options:
            break
    listed = pick_listed_company(invoice_name, options) if invoice_name and options else ""
    if listed:
        return listed
    if excel_name and (not invoice_name or same_company(excel_name, invoice_name)):
        return excel_name
    return invoice_name or excel_name
