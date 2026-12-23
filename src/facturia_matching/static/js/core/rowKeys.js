/** Claves de fila UI. Mismos strings que core/row_contract.py. No renombrar. */

export const KEY_DOCUMENT_NUMBER = "l10n_latam_document_number";
export const KEY_COMPROBANTE_IDX = "__comprobante_idx";
export const KEY_LINE_IDX = "__line_idx";

export const KEY_PARTNER_ID = "partner_id";
export const KEY_CUIT = "CUIT";
export const KEY_DOCUMENT_TYPE = "l10n_latam_document_type_id";
export const KEY_INVOICE_DATE = "invoice_date";
export const KEY_INVOICE_DATE_DUE = "invoice_date_due";
export const KEY_JOURNAL_ID = "journal_id";
export const KEY_RUBRO = "x_studio_category";

export const KEY_LINE_NAME = "invoice_line_ids/name";
export const KEY_LINE_PRODUCT = "invoice_line_ids/product_id";
export const KEY_LINE_ACCOUNT = "invoice_line_ids/account_id";
export const KEY_LINE_QTY = "invoice_line_ids/quantity";
export const KEY_LINE_PRICE = "invoice_line_ids/price_unit";
export const KEY_LINE_PURCHASE = "invoice_line_ids/purchase_line_id";
export const KEY_IVA_PCT = "iva_pct";
export const KEY_IVA_MONTO = "iva_monto";

export const KEY_FAC_SUBTOTAL = "__fac_subtotal";
export const KEY_FAC_TOTAL = "__fac_total";
export const KEY_FAC_IVA_MONTO = "__fac_iva_monto";
export const KEY_FAC_IVA_MONTOS = "__fac_iva_montos";
export const KEY_FAC_IVA_MONTO_MANUAL = "__fac_iva_monto_manual";
export const KEY_FAC_REFERENCIA = "__fac_referencia";
export const KEY_FAC_ARCHIVO = "__fac_archivo";
export const KEY_FAC_PERCEPCIONES = "__fac_percepciones";
export const KEY_FAC_ITEM_CANTIDAD = "__fac_item_cantidad";
export const KEY_IVA_MONTO_MANUAL = "__iva_monto_manual";
export const KEY_SOLO_ENCABEZADO = "__solo_encabezado";

export const KEY_OTROS_IMPUESTOS = "otros_impuestos";
export const KEY_OTROS_IMPUESTOS_MONTO = "otros_impuestos_monto";
export const KEY_PADRON_OTHER_TAX_IDS = "_padron_other_tax_ids";

export const KEY_UM_EMPRESA = "__um_empresa";
export const KEY_UM_PROVEEDOR = "__um_proveedor";
export const KEY_UM_EMPRESA_ID = "__um_empresa_id";
export const KEY_QTY_PEDIDO = "__qty_pedido";
export const KEY_QTY_RECIBIDO = "__qty_recibido";
export const KEY_QTY_ORIGINAL = "__qty_original";
export const KEY_QTY_ESCALADA = "__qty_escalada";
export const KEY_UM_FACTOR = "__um_factor";
export const KEY_UM_NOTE = "__um_note";
export const KEY_OC_MATCH_NOTE = "__oc_match_note";
export const KEY_OC_LINE_ID = "__oc_line_id";
export const KEY_OC_ORDER_ID = "__oc_order_id";
export const KEY_SELECTED_OC_NAME = "__selected_oc_name";
export const KEY_PRODUCT_SUGGESTED = "__product_suggested";
export const KEY_OVERWRITE_OC_PRICE = "__overwrite_oc_price";
export const KEY_NOMBRE_PRODUCTO = "Nombre de producto";

export function otrosImpuestoKey(n) {
  return n === 1 ? KEY_OTROS_IMPUESTOS : `otros_impuestos_${n}`;
}

export function otrosImpuestoMontoKey(n) {
  return n === 1 ? KEY_OTROS_IMPUESTOS_MONTO : `otros_impuestos_${n}_monto`;
}
