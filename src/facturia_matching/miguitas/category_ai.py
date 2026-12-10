"""Sugerencia de categoría y centro de costo Miguitas vía DeepSeek.

Activo por defecto si hay ``DEEPSEEK_API_KEY`` (desactivar con
``MIGUITAS_CATEGORY_AI_ENABLED=0``). Solo elige nombres del catálogo activo.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

import requests

from facturia_matching.infra.env import env_strip
from facturia_matching.infra.normalization import normalize

logger = logging.getLogger(__name__)

_DEFAULT_MODEL = "deepseek-flash"
_DEFAULT_BASE_URL = "https://api.deepseek.com"
# cache_key -> {categoria, centro_costo} | None
_CACHE: Dict[Tuple[str, str, str, str], Optional[Dict[str, Optional[str]]]] = {}


def is_miguitas_category_ai_enabled() -> bool:
    """ON por defecto cuando hay API key; apagar con MIGUITAS_CATEGORY_AI_ENABLED=0."""
    flag = env_strip("MIGUITAS_CATEGORY_AI_ENABLED", "1").lower()
    if flag in ("0", "false", "no", "off"):
        return False
    return bool(env_strip("DEEPSEEK_API_KEY"))


def clear_miguitas_category_ai_cache() -> None:
    _CACHE.clear()


def _call_deepseek(prompt: str) -> str:
    api_key = env_strip("DEEPSEEK_API_KEY")
    if not api_key:
        return ""
    base = (env_strip("DEEPSEEK_BASE_URL") or _DEFAULT_BASE_URL).rstrip("/")
    model = env_strip("DEEPSEEK_MODEL") or _DEFAULT_MODEL
    try:
        r = requests.post(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.1,
                # deepseek-flash gasta tokens en reasoning; 250 dejaba content vacío.
                "max_tokens": 800,
            },
            timeout=40,
        )
        r.raise_for_status()
        msg = (((r.json() or {}).get("choices") or [{}])[0].get("message") or {})
        content = str(msg.get("content") or "").strip()
        if content:
            return content
        # A veces el JSON queda solo en reasoning_content.
        return str(msg.get("reasoning_content") or "").strip()
    except Exception:
        logger.exception("miguitas gasto AI call failed")
        return ""


def _resolve_name(raw: str, allowed: List[str]) -> Optional[str]:
    name = normalize(str(raw or ""))
    if not name or not allowed:
        return None
    by_u = {normalize(c).upper(): c for c in allowed}
    hit = by_u.get(name.upper())
    if hit:
        return hit
    for c in allowed:
        cu = normalize(c).upper()
        if name.upper() in cu or cu in name.upper():
            return c
    return None


def _extract_json_obj(raw: str) -> Dict[str, Any]:
    if not raw:
        return {}
    m = re.search(r"\{[^{}]*\}", raw, re.S)
    if not m:
        m = re.search(r"\{.*\}", raw, re.S)
    try:
        data = json.loads(m.group(0) if m else raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


# Heurística si DeepSeek falla: (keywords en ítems/proveedor → candidatos de categoría, más específico primero).
_CATEGORY_HINTS: Tuple[Tuple[Tuple[str, ...], Tuple[str, ...]], ...] = (
    (("gaseosa", "coca", "sprite", "fanta", "pepsi", "schweppes", "seven up", "7up"), ("Gaseosas", "Bebidas")),
    (("cerveza", "birra", "heineken", "quilmes", "brahma", "stella"), ("Cervezas", "Bebidas")),
    (("aquarius", "agua sabor", "saborizada", "levite", "ser"), ("Agua Saborizada", "Agua", "Bebidas")),
    (("agua", "benedictino", "villavicencio", "eco de los andes"), ("Agua", "Bebidas")),
    (("bebida", "refresco", "jugo", "soda"), ("Bebidas",)),
    (("carne", "vacuno", "asado", "nalga"), ("Carnes",)),
    (("pollo", "aves"), ("Pollo", "Carnes")),
    (("fiambre", "jamon", "jamón", "salame"), ("Fiambres",)),
    (("queso",), ("Quesos",)),
    (("pan", "factura", "medialuna"), ("Panificados",)),
    (("verdura", "fruta", "lechuga", "tomate"), ("Verduras", "Frescos")),
    (("flete", "transporte", "logistica", "logística"), ("Fletes", "Envíos")),
    (("alquiler", "expensa"), ("Alquileres y expensas",)),
)


def _hint_categoria(proveedor: str, item_descs: List[str], cats: List[str]) -> Optional[str]:
    blob = " ".join([normalize(proveedor)] + [normalize(d) for d in item_descs[:20]]).upper()
    if not blob:
        return None
    for keys, candidates in _CATEGORY_HINTS:
        if any(k.upper() in blob for k in keys):
            for cand in candidates:
                hit = _resolve_name(cand, cats)
                if hit:
                    return hit
    return None


def suggest_gasto_clasificacion(
    *,
    proveedor: str,
    item_descs: List[str],
    categorias: List[str],
    centros_costo: List[str],
    need_categoria: bool = True,
    need_centro: bool = True,
) -> Dict[str, Optional[str]]:
    """Devuelve ``{"categoria": nombre|None, "centro_costo": nombre|None}`` de las listas."""
    empty: Dict[str, Optional[str]] = {"categoria": None, "centro_costo": None}
    if not is_miguitas_category_ai_enabled():
        return empty
    cats = [c for c in categorias if (c or "").strip()]
    ccs = [c for c in centros_costo if (c or "").strip()]
    if need_categoria and not cats:
        need_categoria = False
    if need_centro and not ccs:
        need_centro = False
    if not need_categoria and not need_centro:
        return empty

    desc_key = "|".join(normalize(d).upper() for d in item_descs[:8] if normalize(d))
    cache_key = (
        normalize(proveedor).upper(),
        desc_key,
        "|".join(normalize(c).upper() for c in cats[:40]),
        "|".join(normalize(c).upper() for c in ccs[:40]),
    )
    if cache_key in _CACHE:
        cached = _CACHE[cache_key] or empty
        return {
            "categoria": cached.get("categoria") if need_categoria else None,
            "centro_costo": cached.get("centro_costo") if need_centro else None,
        }

    lines = "\n".join(f"- {d}" for d in item_descs[:12] if d) or "- (sin ítems)"
    parts = [
        "Clasificá el gasto de esta factura argentina para un ERP de gastos.",
        "Elegí SOLO valores literales de las listas permitidas (copiá el nombre exacto).",
        "Preferí la categoría más específica (ej. Gaseosas antes que Bebidas).",
        'Respondé ÚNICAMENTE JSON: {"categoria":"...","centro_costo":"..."}',
        "",
        f'Proveedor: "{normalize(proveedor) or "(desconocido)"}"',
        "",
        f"Ítems:\n{lines}",
        "",
    ]
    if need_categoria:
        parts.append("Categorías permitidas (obligatorio elegir UNA; nunca null):")
        parts.extend(f"- {c}" for c in cats[:60])
        parts.append("")
    if need_centro:
        parts.append(
            "Centros de costo permitidos (obligatorio elegir UNO; nunca null; "
            "si dudás usá Administración / Deposito / el más genérico de la lista):"
        )
        parts.extend(f"- {c}" for c in ccs[:40])
        parts.append("")

    raw = _call_deepseek("\n".join(parts))
    out: Dict[str, Optional[str]] = {"categoria": None, "centro_costo": None}
    data = _extract_json_obj(raw)
    if data:
        if need_categoria:
            out["categoria"] = _resolve_name(str(data.get("categoria") or ""), cats)
        if need_centro:
            out["centro_costo"] = _resolve_name(str(data.get("centro_costo") or ""), ccs)
    elif raw:
        logger.info("miguitas gasto AI parse failed raw=%s", raw[:200])

    if need_categoria and not out.get("categoria"):
        out["categoria"] = _hint_categoria(proveedor, item_descs, cats)

    # Fallback: primer centro genérico si el modelo devolvió null.
    if need_centro and not out.get("centro_costo") and ccs:
        preferred = None
        for cand in ("Administracion", "Administración", "Deposito", "Depósito", "Centro de Produccion"):
            preferred = _resolve_name(cand, ccs)
            if preferred:
                break
        out["centro_costo"] = preferred or ccs[0]

    # Solo cachear si resolvió lo pedido (evitar clavar None tras un fallo de red/tokens).
    if (not need_categoria or out.get("categoria")) and (not need_centro or out.get("centro_costo")):
        _CACHE[cache_key] = dict(out)
    return out


def suggest_categoria_nombre(
    *,
    proveedor: str,
    item_descs: List[str],
    categorias: List[str],
) -> Optional[str]:
    """Compat: solo categoría."""
    return suggest_gasto_clasificacion(
        proveedor=proveedor,
        item_descs=item_descs,
        categorias=categorias,
        centros_costo=[],
        need_categoria=True,
        need_centro=False,
    ).get("categoria")
