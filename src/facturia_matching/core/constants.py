"""UI and CSV export column definitions."""

from typing import Any, Dict, List, Optional

from facturia_matching.core.row_contract import (
    KEY_CUIT,
    KEY_DOCUMENT_NUMBER,
    KEY_DOCUMENT_TYPE,
    KEY_INVOICE_DATE,
    KEY_INVOICE_DATE_DUE,
    KEY_IVA_MONTO,
    KEY_IVA_PCT,
    KEY_JOURNAL_ID,
    KEY_LINE_ACCOUNT,
    KEY_LINE_NAME,
    KEY_LINE_PRICE,
    KEY_LINE_PRODUCT,
    KEY_LINE_QTY,
    KEY_OC_MATCH_NOTE,
    KEY_OTROS_IMPUESTOS,
    KEY_OTROS_IMPUESTOS_MONTO,
    KEY_PARTNER_ID,
    KEY_QTY_PEDIDO,
    KEY_QTY_RECIBIDO,
    KEY_RUBRO,
    KEY_UM_EMPRESA,
)

CSV_HEADER_BY_ROW_KEY: Dict[str, str] = {
    KEY_PARTNER_ID: "partner_id/.id",
    KEY_DOCUMENT_TYPE: "l10n_latam_document_type_id/.id",
    KEY_RUBRO: "x_studio_category/.id",
    KEY_JOURNAL_ID: "journal_id/.id",
    KEY_LINE_ACCOUNT: "invoice_line_ids/account_id/.id",
    KEY_LINE_PRODUCT: "invoice_line_ids/product_id/.id",
}

CSV_EXPORT_TAX_IDS_HEADER = "invoice_line_ids/tax_ids/.id"

OUTPUT_HEADERS = [
    KEY_DOCUMENT_NUMBER,
    KEY_CUIT,
    KEY_PARTNER_ID,
    KEY_DOCUMENT_TYPE,
    KEY_INVOICE_DATE,
    KEY_INVOICE_DATE_DUE,
    KEY_RUBRO,
    KEY_LINE_NAME,
    KEY_LINE_PRODUCT,
    KEY_JOURNAL_ID,
    KEY_LINE_ACCOUNT,
    KEY_LINE_QTY,
    KEY_LINE_PRICE,
    KEY_IVA_MONTO,
    KEY_IVA_PCT,
    KEY_OTROS_IMPUESTOS_MONTO,
]

IVA_SPECIAL_OPTIONS = ["IVA No Corresponde", "IVA No Gravado", "IVA Exento"]
IVA_OPTIONS = [
    *IVA_SPECIAL_OPTIONS,
    "0",
    "2,5",
    "5",
    "10,5",
    "21",
    "27",
]
OTROS_IMPUESTOS_OPTIONS = [
    "Percepción IIBB CABA Sufrida",
    "Percepción IIBB ARBA Sufrida",
    "Percepción IIBB Catamarca Sufrida",
    "Percepción IIBB Córdoba Sufrida",
    "Percepción IIBB Corrientes Sufrida",
    "Percepción IIBB Entre Ríos Sufrida",
    "Percepción IIBB Jujuy Sufrida",
    "Percepción IIBB Mendoza Sufrida",
    "Percepción IIBB La Rioja Sufrida",
    "Percepción IIBB Salta Sufrida",
    "Percepción IIBB San Juan Sufrida",
    "Percepción IIBB San Luis Sufrida",
    "Percepción IIBB Santa Fe Sufrida",
    "Percepción IIBB Santiago del Estero Sufrida",
    "Percepción IIBB Tucumán Sufrida",
    "Percepción IIBB Chaco Sufrida",
    "Percepción IIBB Chubut Sufrida",
    "Percepción IIBB Formosa Sufrida",
    "Percepción IIBB Misiones Sufrida",
    "Percepción IIBB Neuquén Sufrida",
    "Percepción IIBB La Pampa Sufrida",
    "Percepción IIBB Río Negro Sufrida",
    "Percepción IIBB Santa Cruz Sufrida",
    "Percepción IIBB Tierra del Fuego Sufrida",
    "Percepción IVA Aplicada",
    "Percepción Ganancias Aplicada",
    "Percepción Ganancias Sufrida",
    "Percepción IIBB CABA Aplicada",
    "Percepción IIBB ARBA Aplicada",
    "Percepción IIBB Catamarca Aplicada",
    "Percepción IIBB Córdoba Aplicada",
    "Percepción IIBB Corrientes Aplicada",
    "Percepción IIBB Entre Ríos Aplicada",
    "Percepción IIBB Jujuy Aplicada",
    "Percepción IIBB Mendoza Aplicada",
    "Percepción IIBB La Rioja Aplicada",
    "Percepción IIBB Salta Aplicada",
    "Percepción IIBB San Juan Aplicada",
    "Percepción IIBB San Luis Aplicada",
    "Percepción IIBB Santa Fe Aplicada",
    "Percepción IIBB Santiago del Estero Aplicada",
    "Percepción IIBB Tucumán Aplicada",
    "Percepción IIBB Chaco Aplicada",
    "Percepción IIBB Chubut Aplicada",
    "Percepción IIBB Formosa Aplicada",
    "Percepción IIBB Misiones Aplicada",
    "Percepción IIBB Neuquén Aplicada",
    "Percepción IIBB La Pampa Aplicada",
    "Percepción IIBB Río Negro Aplicada",
    "Percepción IIBB Santa Cruz Aplicada",
    "Percepción IIBB Tierra del Fuego Aplicada",
    "Percepción IVA Sufrida",
    "IVA Adicional 20%",
    "Impuesto Interno",
]
DOCUMENT_TYPES_OPTIONS = ["FACTURAS A", "FACTURAS B", "FACTURAS C", "OC-X"]

UI_COLUMNS = [
    KEY_OTROS_IMPUESTOS,
]

PURCHASE_UI_COLUMNS = [
    KEY_QTY_PEDIDO,
    KEY_QTY_RECIBIDO,
    KEY_UM_EMPRESA,  # UM elegible (categoría del producto); default = uom_po
    KEY_OC_MATCH_NOTE,
]
# En la tabla, UM va entre Cantidad y Precio; el resto de purchase queda al final.
PURCHASE_UM_KEY = KEY_UM_EMPRESA
PURCHASE_TRAILING_COLUMNS = [KEY_QTY_PEDIDO, KEY_QTY_RECIBIDO, KEY_OC_MATCH_NOTE]

COLUMN_LABELS = {
    KEY_DOCUMENT_NUMBER: "Número de Documento",
    KEY_PARTNER_ID: "Proveedor",
    KEY_CUIT: "Cuit",
    KEY_DOCUMENT_TYPE: "Tipo de Documento",
    KEY_INVOICE_DATE: "Fecha factura",
    KEY_INVOICE_DATE_DUE: "Fecha de vencimiento",
    KEY_RUBRO: "Rubros",
    KEY_LINE_NAME: "Etiqueta",
    KEY_LINE_PRODUCT: "Producto",
    KEY_JOURNAL_ID: "Diario",
    KEY_LINE_ACCOUNT: "Cuenta",
    KEY_LINE_QTY: "Cantidad",
    KEY_LINE_PRICE: "Precio",
    KEY_IVA_PCT: "IVA",
    KEY_IVA_MONTO: "Monto IVA",
    KEY_OTROS_IMPUESTOS: "Otros Impuestos",
    KEY_OTROS_IMPUESTOS_MONTO: "Monto Otros Impuestos",
    KEY_UM_EMPRESA: "UM",
    KEY_OC_MATCH_NOTE: "Notas OC/UM",
    KEY_QTY_PEDIDO: "Cant. pedida",
    KEY_QTY_RECIBIDO: "Cant. recibida",
}


def csv_export_header(row_key: str) -> str:
    return CSV_HEADER_BY_ROW_KEY.get(row_key, row_key)


def csv_export_headers(row_keys: List[str]) -> List[str]:
    return [csv_export_header(k) for k in row_keys]


def ui_header_keys() -> List[str]:
    return list(OUTPUT_HEADERS)


def output_headers_for_profile(odoo_profile: Optional[Any] = None) -> List[str]:
    from facturia_matching.odoo.env import supports_rubro_field

    keys = ui_header_keys()
    if supports_rubro_field(odoo_profile):
        return keys
    return [k for k in keys if k != KEY_RUBRO]


def purchase_numeric_keys() -> set:
    return {KEY_QTY_PEDIDO, KEY_QTY_RECIBIDO}


def _purchase_column_def(key: str, readonly_cols: set) -> Dict[str, Any]:
    if key == PURCHASE_UM_KEY:
        return {
            "key": key,
            "label": COLUMN_LABELS.get(key, key),
            "type": "selection",
            "options_key": None,
            "readonly": False,
            "editable": True,
        }
    numeric_cols = purchase_numeric_keys()
    col_type = "numeric" if key in numeric_cols else "text"
    readonly_cols.add(key)
    return {
        "key": key,
        "label": COLUMN_LABELS.get(key, key),
        "type": col_type,
        "options_key": None,
        "readonly": True,
        "editable": False,
    }


def append_purchase_columns(columns: List[Dict[str, Any]], readonly_cols: set) -> None:
    um_def = _purchase_column_def(PURCHASE_UM_KEY, readonly_cols)
    qty_idx = next((i for i, c in enumerate(columns) if c.get("key") == KEY_LINE_QTY), -1)
    price_idx = next((i for i, c in enumerate(columns) if c.get("key") == KEY_LINE_PRICE), -1)
    if qty_idx >= 0:
        columns.insert(qty_idx + 1, um_def)
    elif price_idx >= 0:
        columns.insert(price_idx, um_def)
    else:
        columns.append(um_def)
    for key in PURCHASE_TRAILING_COLUMNS:
        columns.append(_purchase_column_def(key, readonly_cols))
