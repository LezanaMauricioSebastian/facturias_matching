"""Contrato de una fila UI (claves persistidas). No renombrar estos strings.

Las claves viven en MySQL ``process_conversions`` y en el JSON que la UI ya
guarda. Este módulo solo les da un nombre en código nuevo. ``total=False``:
ninguna clave es obligatoria.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional, TypedDict

# Identidad y agrupación
KEY_DOCUMENT_NUMBER = "l10n_latam_document_number"
KEY_COMPROBANTE_IDX = "__comprobante_idx"
KEY_LINE_IDX = "__line_idx"

# Cabecera (repetida o propagada)
KEY_PARTNER_ID = "partner_id"
KEY_CUIT = "CUIT"
KEY_DOCUMENT_TYPE = "l10n_latam_document_type_id"
KEY_INVOICE_DATE = "invoice_date"
KEY_INVOICE_DATE_DUE = "invoice_date_due"
KEY_JOURNAL_ID = "journal_id"
KEY_RUBRO = "x_studio_category"

# Línea
KEY_LINE_NAME = "invoice_line_ids/name"
KEY_LINE_PRODUCT = "invoice_line_ids/product_id"
KEY_LINE_ACCOUNT = "invoice_line_ids/account_id"
KEY_LINE_QTY = "invoice_line_ids/quantity"
KEY_LINE_PRICE = "invoice_line_ids/price_unit"
KEY_LINE_PURCHASE = "invoice_line_ids/purchase_line_id"
KEY_IVA_PCT = "iva_pct"
KEY_IVA_MONTO = "iva_monto"

# Montos FacturIA
KEY_FAC_SUBTOTAL = "__fac_subtotal"
KEY_FAC_TOTAL = "__fac_total"
KEY_FAC_IVA_MONTO = "__fac_iva_monto"
KEY_FAC_IVA_MONTOS = "__fac_iva_montos"
KEY_FAC_IVA_MONTO_MANUAL = "__fac_iva_monto_manual"
KEY_FAC_REFERENCIA = "__fac_referencia"
KEY_FAC_ARCHIVO = "__fac_archivo"
KEY_FAC_PERCEPCIONES = "__fac_percepciones"
KEY_FAC_ITEM_CANTIDAD = "__fac_item_cantidad"
KEY_IVA_MONTO_MANUAL = "__iva_monto_manual"
KEY_SOLO_ENCABEZADO = "__solo_encabezado"

# Otros impuestos. Slot 1 no lleva sufijo numérico.
KEY_OTROS_IMPUESTOS = "otros_impuestos"
KEY_OTROS_IMPUESTOS_MONTO = "otros_impuestos_monto"
KEY_PADRON_OTHER_TAX_IDS = "_padron_other_tax_ids"

# Purchase / UM (nombres reales persistidos; no hay __purchase_order_id en filas)
KEY_UM_EMPRESA = "__um_empresa"
KEY_UM_PROVEEDOR = "__um_proveedor"
KEY_UM_EMPRESA_ID = "__um_empresa_id"
KEY_QTY_PEDIDO = "__qty_pedido"
KEY_QTY_RECIBIDO = "__qty_recibido"
KEY_QTY_FACTURADO_PO = "__qty_facturado_po"
KEY_QTY_ORIGINAL = "__qty_original"
KEY_QTY_ESCALADA = "__qty_escalada"
KEY_UM_FACTOR = "__um_factor"
KEY_UM_NOTE = "__um_note"
KEY_OC_NAME = "__oc_name"
KEY_OC_PARTNER_REF = "__oc_partner_ref"
KEY_OC_LINE_NAME = "__oc_line_name"
KEY_OC_MATCH_SCORE = "__oc_match_score"
KEY_OC_MATCH_NOTE = "__oc_match_note"
KEY_OC_ORDER_ID = "__oc_order_id"
KEY_OC_LINE_ID = "__oc_line_id"
KEY_SELECTED_OC_ORDER_ID = "__selected_oc_order_id"
KEY_SELECTED_OC_NAME = "__selected_oc_name"
KEY_PRODUCT_SUGGESTED = "__product_suggested"
KEY_OVERWRITE_OC_PRICE = "__overwrite_oc_price"

# Etiqueta legacy que a veces convive con invoice_line_ids/name
KEY_NOMBRE_PRODUCTO = "Nombre de producto"


def otros_impuesto_key(n: int) -> str:
    """Clave de etiqueta del slot N (1 → ``otros_impuestos``)."""
    if int(n) == 1:
        return KEY_OTROS_IMPUESTOS
    return f"otros_impuestos_{int(n)}"


def otros_impuesto_monto_key(n: int) -> str:
    """Clave de monto del slot N (1 → ``otros_impuestos_monto``)."""
    if int(n) == 1:
        return KEY_OTROS_IMPUESTOS_MONTO
    return f"otros_impuestos_{int(n)}_monto"


def row_get(row: Optional[Mapping[str, Any]], key: str, default: Any = None) -> Any:
    """Lee ``key`` si ``row`` es un mapping. Si no, devuelve ``default``."""
    if not isinstance(row, Mapping):
        return default
    return row.get(key, default)


# TypedDict de clase no acepta claves con ``/``. Forma funcional, total=False.
UiRow = TypedDict(
    "UiRow",
    {
        KEY_DOCUMENT_NUMBER: str,
        KEY_COMPROBANTE_IDX: Any,
        KEY_LINE_IDX: Any,
        KEY_PARTNER_ID: str,
        KEY_CUIT: str,
        KEY_DOCUMENT_TYPE: str,
        KEY_INVOICE_DATE: str,
        KEY_INVOICE_DATE_DUE: str,
        KEY_JOURNAL_ID: str,
        KEY_RUBRO: str,
        KEY_LINE_NAME: str,
        KEY_LINE_PRODUCT: str,
        KEY_LINE_ACCOUNT: str,
        KEY_LINE_QTY: str,
        KEY_LINE_PRICE: str,
        KEY_LINE_PURCHASE: str,
        KEY_IVA_PCT: str,
        KEY_IVA_MONTO: str,
        KEY_FAC_SUBTOTAL: str,
        KEY_FAC_IVA_MONTO: str,
        KEY_FAC_IVA_MONTOS: str,
        KEY_FAC_IVA_MONTO_MANUAL: str,
        KEY_FAC_REFERENCIA: str,
        KEY_FAC_ARCHIVO: str,
        KEY_FAC_PERCEPCIONES: Any,
        KEY_FAC_ITEM_CANTIDAD: str,
        KEY_IVA_MONTO_MANUAL: Any,
        KEY_SOLO_ENCABEZADO: Any,
        KEY_OTROS_IMPUESTOS: str,
        KEY_OTROS_IMPUESTOS_MONTO: str,
        KEY_PADRON_OTHER_TAX_IDS: Any,
        KEY_UM_EMPRESA: str,
        KEY_UM_PROVEEDOR: str,
        KEY_UM_EMPRESA_ID: str,
        KEY_QTY_PEDIDO: str,
        KEY_QTY_RECIBIDO: str,
        KEY_OC_MATCH_NOTE: str,
        KEY_OC_LINE_ID: str,
        KEY_OC_ORDER_ID: str,
        KEY_SELECTED_OC_NAME: str,
        KEY_OVERWRITE_OC_PRICE: str,
        KEY_NOMBRE_PRODUCTO: str,
    },
    total=False,
)
