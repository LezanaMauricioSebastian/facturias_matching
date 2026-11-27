"""Match de una fila de factura contra líneas de OC. Enrich queda en match.py."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from facturia_matching.odoo.purchase_matching._util import (
    _is_content_row,
    _normalize,
    _normalize_key,
    _parse_amount,
    _pkg,
)
from facturia_matching.odoo.purchase_matching.oc import (
    _min_match_score,
    _po_cache,
    partner_has_confirmed_pos,
    score_oc_candidates,
)
from facturia_matching.odoo.purchase_matching.scoring import (
    _matchable_po_lines,
)
from facturia_matching.odoo.purchase_matching.uom import (
    _apply_uom_scaling,
    _apply_uom_scaling_for_product,
    _compose_match_note,
    _product_uom_cache,
    _resolve_invoice_qty_um,
    _uom_cache,
    _uom_model_relative_cache,
)

def _empty_purchase_fields() -> Dict[str, str]:
    return {
        "__oc_name": "",
        "__oc_partner_ref": "",
        "__oc_line_name": "",
        "__oc_match_score": "",
        "__oc_match_note": "",
        "__qty_pedido": "",
        "__qty_recibido": "",
        "__qty_facturado_po": "",
        "__um_proveedor": "",
        "__um_empresa": "",
        "__um_empresa_id": "",
        "__qty_original": "",
        "__qty_escalada": "",
        "__um_factor": "",
        "__um_note": "",
        "__oc_order_id": "",
        "__oc_line_id": "",
        "__selected_oc_order_id": "",
        "__selected_oc_name": "",
        "__product_suggested": "",
        "__overwrite_oc_price": "",
    }


def _suggest_product_from_pool(
    codigo: str,
    descripcion: str,
    qty: Optional[float],
    pool: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Fuzzy de la etiqueta contra los productos de las OC del proveedor.

    Devuelve el mejor producto (sin vincular línea OC) cuando supera el umbral.
    Se usa para sugerir producto cuando no hubo match de OC en la línea.
    """
    best: Optional[Dict[str, Any]] = None
    best_score = 0.0
    for po in _matchable_po_lines(pool):
        product_id = po.get("product_id")
        if not product_id:
            continue
        sc = _pkg()._line_match_score(codigo=codigo, descripcion=descripcion, qty=qty, po_line=po)
        if sc > best_score:
            best_score = sc
            best = po
    if not best or best_score < _min_match_score(codigo):
        return None
    return {
        "product_id": int(best["product_id"]),
        "score": best_score,
        "line_name": best.get("line_name") or "",
    }


def _best_po_line_by_score(
    po_lines: List[Dict[str, Any]],
    *,
    codigo: str,
    descripcion: str,
    qty: Optional[float],
) -> Tuple[Optional[Dict[str, Any]], float]:
    best: Optional[Dict[str, Any]] = None
    best_score = 0.0
    for po in _matchable_po_lines(po_lines):
        sc = _pkg()._line_match_score(codigo=codigo, descripcion=descripcion, qty=qty, po_line=po)
        if sc > best_score:
            best_score = sc
            best = {**po, "score": sc}
    return best, best_score


def _best_po_line_for_product(
    po_lines: List[Dict[str, Any]],
    product_id: int,
    *,
    codigo: str,
    descripcion: str,
    qty: Optional[float],
) -> Optional[Dict[str, Any]]:
    """Mejor línea OC con el mismo product_id (producto↔producto), sin umbral de etiqueta."""
    same = [
        p
        for p in _matchable_po_lines(po_lines)
        if int(p.get("product_id") or 0) == int(product_id)
    ]
    if not same:
        return None
    best: Optional[Dict[str, Any]] = None
    best_score = -1.0
    for po in same:
        sc = _pkg()._line_match_score(codigo=codigo, descripcion=descripcion, qty=qty, po_line=po)
        if sc > best_score:
            best_score = sc
            best = {**po, "score": sc}
    return best


def _apply_oc_link_fields(result: Dict[str, Any], po: Dict[str, Any]) -> None:
    result.update(
        {
            "__oc_name": po.get("order_name") or "",
            "__oc_partner_ref": po.get("partner_ref") or "",
            "__oc_line_name": po.get("line_name") or "",
            "__oc_match_score": f"{float(po.get('score') or 0):.0f}",
            "__qty_pedido": f"{po.get('product_qty', 0):g}",
            "__qty_recibido": f"{po.get('qty_received', 0):g}",
            "__qty_facturado_po": f"{po.get('qty_invoiced', 0):g}",
            "__oc_order_id": str(po.get("order_id") or ""),
            "__oc_line_id": str(po.get("line_id") or ""),
        }
    )


def match_invoice_row(
    row: Dict[str, Any],
    po_lines: List[Dict[str, Any]],
    uom_catalog: Dict[str, Dict[str, Any]],
    *,
    suggest_pool: Optional[List[Dict[str, Any]]] = None,
    learned_product_id: Optional[int] = None,
    learned_uom_id: Optional[int] = None,
) -> Dict[str, Any]:
    codigo = _normalize(row.get("__item_codigo") or row.get("invoice_line_ids/name"))
    desc = _normalize(row.get("invoice_line_ids/name") or row.get("Nombre de producto"))
    qty, um_raw = _resolve_invoice_qty_um(row, desc, repair_row=True)

    best, best_score = _best_po_line_by_score(
        po_lines, codigo=codigo, descripcion=desc, qty=qty
    )

    result: Dict[str, Any] = _empty_purchase_fields()
    result["__um_proveedor"] = um_raw
    result["__qty_original"] = "" if qty is None else str(qty)
    result["__qty_escalada"] = "" if qty is None else str(qty)

    min_score = _min_match_score(codigo)
    product_raw = _normalize(row.get("invoice_line_ids/product_id"))
    # Prioridad: producto ya en fila > memoria (elección confirmada) > match OC > fuzzy.
    # Memoria gana al match OC para no pisar lo que el operador ya decidió.

    def _link_oc_keep_product(
        *,
        product_id: int,
        oc_note: str,
        target_uom_id: Optional[int],
        keep_qty: bool,
        product_suggested: str = "",
    ) -> Dict[str, Any]:
        uom_info = _apply_uom_scaling_for_product(
            row,
            invoice_qty=qty,
            invoice_um_raw=um_raw,
            product_id=product_id,
            uom_catalog=uom_catalog,
            target_uom_id=target_uom_id,
        )
        if keep_qty and uom_info.get("um_note") == "Re-escalado":
            if product_suggested == "memory" and target_uom_id:
                keep_note = "UM aprendida sin re-escalar qty"
            elif target_uom_id:
                keep_note = "UM guardada sin re-escalar qty"
            else:
                keep_note = "UM sugerida sin re-escalar qty"
            uom_info = {
                **uom_info,
                "qty_escalada": result["__qty_original"],
                "um_factor": "",
                "um_note": keep_note,
            }
        note = oc_note
        if target_uom_id and (uom_info.get("um_empresa") or ""):
            note = _compose_match_note(note, f"UM {uom_info.get('um_empresa')}")
        out = {
            "__um_proveedor": uom_info.get("um_proveedor") or um_raw,
            "__um_empresa": uom_info.get("um_empresa") or "",
            "__um_empresa_id": uom_info.get("um_empresa_id") or "",
            "__qty_original": uom_info.get("qty_original") or result["__qty_original"],
            "__qty_escalada": uom_info.get("qty_escalada") or result["__qty_escalada"],
            "__um_factor": uom_info.get("um_factor") or "",
            "__um_note": uom_info.get("um_note") or "",
            "__product_suggested": product_suggested,
        }
        result.update(out)
        oc_link = _best_po_line_for_product(
            po_lines,
            product_id,
            codigo=codigo,
            descripcion=desc,
            qty=qty,
        )
        if not oc_link and best and best_score >= min_score:
            oc_link = best
            if int(oc_link.get("product_id") or 0) != product_id:
                oc_link = None
        if oc_link:
            _apply_oc_link_fields(result, oc_link)
            note = _compose_match_note(
                note,
                f"OC {oc_link.get('order_name') or ''} · {oc_link.get('line_name') or ''}".strip(
                    " ·"
                ),
            )
        result["__oc_match_note"] = _compose_match_note(note, result.get("__um_note") or "")
        return result

    # Producto ya en fila (operador / autosave): no pisar con match por etiqueta OC.
    if product_raw.isdigit():
        confirmed_id = int(product_raw)
        saved_uom_raw = _normalize(row.get("__um_empresa_id"))
        target_uom = int(saved_uom_raw) if saved_uom_raw.isdigit() else None
        return _link_oc_keep_product(
            product_id=confirmed_id,
            oc_note="Producto confirmado en fila",
            target_uom_id=target_uom,
            keep_qty=bool(target_uom),
            product_suggested="",
        )

    if (
        learned_product_id is not None
        and int(learned_product_id) > 0
    ):
        learned_id = int(learned_product_id)
        product_raw = str(learned_id)
        row["invoice_line_ids/product_id"] = product_raw
        target_uom = (
            int(learned_uom_id)
            if learned_uom_id is not None and int(learned_uom_id) > 0
            else None
        )
        return _link_oc_keep_product(
            product_id=learned_id,
            oc_note="Producto aprendido (proceso pasado)",
            target_uom_id=target_uom,
            keep_qty=True,
            product_suggested="memory",
        )

    if not best or best_score < min_score:
        suggested: Optional[Dict[str, Any]] = None
        if not product_raw.isdigit() and suggest_pool:
            suggested = _suggest_product_from_pool(codigo, desc, qty, suggest_pool)
            if suggested:
                product_raw = str(suggested["product_id"])
                row["invoice_line_ids/product_id"] = product_raw
        if product_raw.isdigit():
            uom_info = _apply_uom_scaling_for_product(
                row,
                invoice_qty=qty,
                invoice_um_raw=um_raw,
                product_id=int(product_raw),
                uom_catalog=uom_catalog,
            )
            # Sugerencia fuzzy (sin OC): stamp UM pero no reescribir cantidad.
            # UM factura suele ser ambigua (UNID/KG) y el re-escalado a packs
            # de peso inventa qtys (20 → 0.32 en Sal fina / PDF Mauri).
            if suggested and uom_info.get("um_note") == "Re-escalado":
                uom_info = {
                    **uom_info,
                    "qty_escalada": result["__qty_original"],
                    "um_factor": "",
                    "um_note": "UM sugerida sin re-escalar qty",
                }
            result.update(
                {
                    "__um_proveedor": uom_info.get("um_proveedor") or um_raw,
                    "__um_empresa": uom_info.get("um_empresa") or "",
                    "__um_empresa_id": uom_info.get("um_empresa_id") or "",
                    "__qty_original": uom_info.get("qty_original") or result["__qty_original"],
                    "__qty_escalada": uom_info.get("qty_escalada") or result["__qty_escalada"],
                    "__um_factor": uom_info.get("um_factor") or "",
                    "__um_note": uom_info.get("um_note") or "",
                }
            )
            if (
                not suggested
                and uom_info.get("um_note") == "Re-escalado"
                and uom_info.get("qty_escalada")
            ):
                row["invoice_line_ids/quantity"] = uom_info["qty_escalada"]
        if suggested:
            result["__product_suggested"] = f"{suggested['score']:.0f}"
            result["__oc_match_note"] = _compose_match_note(
                f"Producto sugerido (fuzzy {suggested['score']:.0f}%)",
                result.get("__um_note") or "",
            )
        else:
            result["__oc_match_note"] = _compose_match_note(
                "Sin match OC" if po_lines else "Sin OC en Odoo",
                result.get("__um_note") or "",
            )
        return result

    # TODO / invariante: UM inferida = lista/default del *producto* (uom_po_id),
    # no la UM de la línea OC. La OC sigue vinculada vía __oc_line_id.
    product_id = best.get("product_id")
    if product_id:
        uom_info = _apply_uom_scaling_for_product(
            row,
            invoice_qty=qty,
            invoice_um_raw=um_raw,
            product_id=int(product_id),
            uom_catalog=uom_catalog,
        )
    else:
        uom_info = _apply_uom_scaling(
            row,
            invoice_qty=qty,
            invoice_um_raw=um_raw,
            po_uom_id=best.get("product_uom_id"),
            po_uom_name=best.get("product_uom_name") or "",
            uom_catalog=uom_catalog,
        )

    oc_note = f"OC {best.get('order_name') or ''} · {best.get('line_name') or ''}".strip(" ·")
    _apply_oc_link_fields(result, best)
    result.update(
        {
            "__um_proveedor": uom_info.get("um_proveedor") or um_raw,
            "__um_empresa": uom_info.get("um_empresa") or "",
            "__um_empresa_id": uom_info.get("um_empresa_id") or "",
            "__qty_original": uom_info.get("qty_original") or result["__qty_original"],
            "__qty_escalada": uom_info.get("qty_escalada") or result["__qty_escalada"],
            "__um_factor": uom_info.get("um_factor") or "",
            "__um_note": uom_info.get("um_note") or "",
        }
    )

    if uom_info.get("um_note") == "Re-escalado" and uom_info.get("qty_escalada"):
        row["invoice_line_ids/quantity"] = uom_info["qty_escalada"]

    if product_id:
        row["invoice_line_ids/product_id"] = str(product_id)

    result["__oc_match_note"] = _compose_match_note(oc_note, result.get("__um_note") or "")

    return result

