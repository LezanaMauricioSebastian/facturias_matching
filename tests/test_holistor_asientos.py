"""Asiento resumen Holistor (compras ARCA → plantilla Importar asientos)."""

from __future__ import annotations

import io
from decimal import Decimal
from pathlib import Path

from facturia_matching.padron.holistor_asientos import (
    HOLISTOR_ASIENTO_COLUMNS,
    build_asiento_resumen_compras,
    lines_to_xlsx_bytes,
    load_padron_proveedores_cuentas,
    parse_money,
    resolve_padron,
)
from facturia_matching.padron.holistor_plan import (
    default_plan_path,
    imputable_accounts,
    is_imputable,
)

_FIXTURE = Path(__file__).resolve().parents[1] / "docs" / "fixtures" / "holistor"
_PADRON = _FIXTURE / "padron_proveedores_cuentas.csv"


def test_plan_cuentas_demo_imputables():
    assert default_plan_path().is_file()
    rows = imputable_accounts()
    assert len(rows) >= 100
    assert is_imputable("1.1.4.02.001")  # IVA crédito
    assert is_imputable("1.1.5.01.000")  # Mercaderías
    assert is_imputable("2.1.1.01.001")  # Proveedor 1
    assert not is_imputable("2.1.1.01.000")  # padre no imputable


def test_parse_money_es_ar():
    assert parse_money("$1.234,56") == Decimal("1234.56")
    assert parse_money("1234.56") == Decimal("1234.56")


def test_asiento_resumen_balanced_with_padron():
    padron = load_padron_proveedores_cuentas(_PADRON)
    rows = [
        {
            "fecha": "05/01/2026",
            "cuit": "30712345678",
            "proveedor": "AGUIAR S.A.",
            "neto": "100000",
            "iva": "21000",
            "total": "121000",
        },
        {
            "fecha": "12/01/2026",
            "cuit": "30787654321",
            "proveedor": "BOLS PLUS S.R.L.",
            "neto": "10000",
            "iva": "2100",
            "total": "12100",
        },
        {
            "fecha": "20/01/2026",
            "cuit": "30555555555",
            "proveedor": "POSNER S.A.",
            "neto": "5000",
            "iva": "1050",
            "total": "6050",
            "tipo_comprobante": "Nota de Crédito",
        },
    ]
    result = build_asiento_resumen_compras(
        rows,
        padron=padron,
        year_month="2026-01",
        numero_asiento=1,
    )
    assert result.balanced, result.warnings
    assert result.totals["fecha"] == "31/01/2026"
    codes = {ln.cuenta_cod for ln in result.lines}
    assert "1.1.5.01.000" in codes  # mercadería Aguiar
    assert "4.2.2.03.000" in codes  # embalaje Bols
    assert "1.1.4.02.001" in codes  # IVA
    assert "2.1.1.01.001" in codes  # proveedores
    # NC Posner baja gastos admin
    admin = next(ln for ln in result.lines if ln.cuenta_cod == "4.2.3.05.000")
    assert admin.haber == Decimal("5000.00")
    xlsx = lines_to_xlsx_bytes(result.lines)
    assert xlsx[:2] == b"PK"  # zip/xlsx
    assert len(result.lines[0].as_row_list()) == len(HOLISTOR_ASIENTO_COLUMNS)


def test_download_rows_roundtrip_uses_lines_to_xlsx_bytes():
    """El link MCP firma as_dict(); al bajar debe aplicar el mismo XLSX válido."""
    from datetime import date
    from io import BytesIO

    from openpyxl import load_workbook

    from facturia_matching.padron.holistor_asientos import (
        lines_from_export_dicts,
        lines_to_xlsx_bytes,
    )

    serialized = [
        {
            "Fecha": "28/02/2026",
            "Orden": 1,
            "Leyenda": "Compras ARCA febrero 2026",
            "Número Asiento": 1,
            "Tipo Cód.": "HIVC",
            "Cuenta Cód.": "1.1.5.01.000",
            "Debe": "174.309,84",
            "Haber": "",
            "Fecha Alternativa": "",
            "CC Cód.": "",
            "Anticuación": "",
            "Unidades": "",
            "Concepto": "Mercaderías",
        },
        {
            "Fecha": "28/02/2026",
            "Orden": 2,
            "Leyenda": "Compras ARCA febrero 2026",
            "Número Asiento": 1,
            "Tipo Cód.": "HIVC",
            "Cuenta Cód.": "1.1.4.02.001",
            "Debe": "28.940,49",
            "Haber": "",
            "Fecha Alternativa": "",
            "CC Cód.": "",
            "Anticuación": "",
            "Unidades": "",
            "Concepto": "IVA Crédito Fiscal",
        },
        {
            "Fecha": "28/02/2026",
            "Orden": 3,
            "Leyenda": "Compras ARCA febrero 2026",
            "Número Asiento": 1,
            "Tipo Cód.": "HIVC",
            "Cuenta Cód.": "2.1.1.01.001",
            "Debe": "",
            "Haber": "203.250,33",
            "Fecha Alternativa": "",
            "CC Cód.": "",
            "Anticuación": "",
            "Unidades": "",
            "Concepto": "Proveedores",
        },
    ]
    rebuilt = lines_from_export_dicts(serialized)
    assert len(rebuilt) == 3
    assert rebuilt[0].debe == Decimal("174309.84")
    wb = load_workbook(BytesIO(lines_to_xlsx_bytes(rebuilt)))
    ws = wb["Asientos"]
    assert ws.cell(2, 1).value.date() == date(2026, 2, 28)
    assert ws.cell(2, 6).value == "11501000"
    assert ws.cell(3, 6).value == "11402001"
    assert ws.cell(4, 6).value == "21101001"
    assert ws.cell(2, 7).value == 174309.84
    assert ws.cell(4, 8).value == 203250.33
    assert ws.cell(2, 2).value == ws.cell(3, 2).value == ws.cell(4, 2).value == 1


def test_xlsx_uses_excel_date_and_non_negative_numbers():
    """Holistor Validar rechaza fecha texto / montos es-AR / signos negativos."""
    from datetime import date

    from openpyxl import load_workbook

    from facturia_matching.padron.holistor_asientos import format_cuenta_cod_export

    assert format_cuenta_cod_export("1.1.5.01.000") == "11501000"
    assert format_cuenta_cod_export("1.1.4.02.001") == "11402001"

    result = build_asiento_resumen_compras(
        [
            {
                "fecha": "05/01/2026",
                "cuit": "30712345678",
                "proveedor": "AGUIAR S.A.",
                "neto": "100000",
                "iva": "21000",
                "total": "121000",
            },
            {
                "fecha": "20/01/2026",
                "cuit": "30555555555",
                "proveedor": "POSNER S.A.",
                "neto": "5000",
                "iva": "1050",
                "total": "6050",
                "tipo_comprobante": "Nota de Crédito",
            },
        ],
        padron=load_padron_proveedores_cuentas(_PADRON),
        year_month="2026-01",
    )
    assert result.balanced, result.warnings
    assert len(result.lines) >= 2
    # Internamente seguimos numerando líneas 1..N; el XLSX no debe partir el asiento.
    assert [ln.orden for ln in result.lines] == list(range(1, len(result.lines) + 1))
    wb = load_workbook(io.BytesIO(lines_to_xlsx_bytes(result.lines)))
    ws = wb["Asientos"]
    ordens = []
    numeros = []
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row, max_col=8):
        fecha, orden, _ley, num, _tipo, cuenta, debe, haber = row
        assert isinstance(fecha.value, date)
        assert fecha.number_format == "DD/MM/YYYY"
        assert isinstance(cuenta.value, str)
        assert "." not in str(cuenta.value)
        assert str(cuenta.value).isdigit()
        ordens.append(orden.value)
        numeros.append(num.value)
        for cell in (debe, haber):
            if cell.value is None:
                continue
            assert isinstance(cell.value, (int, float))
            assert cell.value >= 0
            assert not isinstance(cell.value, str)
    assert ordens and len(set(ordens)) == 1
    assert set(numeros) == set(ordens)


def test_padron_rows_inline_general_estudio():
    """Cualquier estudio: padrón inline, sin depender del fixture Tambo."""
    padron = resolve_padron(
        padron_rows=[
            {
                "cuit": "30111222333",
                "razon_social": "ACME SA",
                "cuenta_cod": "4.2.2.10.000",
                "cuenta_nombre": "Gastos varios comercialización",
            }
        ]
    )
    result = build_asiento_resumen_compras(
        [
            {
                "fecha": "03/03/2026",
                "cuit": "30111222333",
                "proveedor": "ACME SA",
                "neto": "2000",
                "iva": "420",
                "total": "2420",
            }
        ],
        padron=padron,
        year_month="2026-03",
        proveedores_cuenta="2.1.1.01.001",
        iva_cuenta="1.1.4.02.001",
    )
    assert result.balanced
    assert not result.unclassified
    assert any(ln.cuenta_cod == "4.2.2.10.000" and ln.debe == Decimal("2000.00") for ln in result.lines)


def test_fac_aliases_and_account_id():
    result = build_asiento_resumen_compras(
        [
            {
                "fecha": "01/04/2026",
                "cuit": "30999888777",
                "Nombre de Proveedor": "SERVICIOS XYZ",
                "__fac_subtotal": "1000",
                "__fac_iva_monto": "210",
                "invoice_line_ids/account_id": "4.2.2.13.000",
            }
        ],
        padron=[],
        year_month="2026-04",
    )
    assert result.balanced
    assert not result.unclassified
    assert any(ln.cuenta_cod == "4.2.2.13.000" for ln in result.lines)


def test_credit_note_inverts_even_with_negative_amounts():
    """NC tipada + montos negativos no debe doble-invertir."""
    padron = resolve_padron(
        padron_rows=[
            {
                "cuit": "30555555555",
                "razon_social": "POSNER S.A.",
                "cuenta_cod": "4.2.3.05.000",
                "cuenta_nombre": "Gastos Varios de Administración",
            },
            {
                "cuit": "30712345678",
                "razon_social": "AGUIAR S.A.",
                "cuenta_cod": "1.1.5.01.000",
                "cuenta_nombre": "Mercaderías",
            },
        ]
    )
    base_fc = {
        "fecha": "05/01/2026",
        "cuit": "30712345678",
        "proveedor": "AGUIAR S.A.",
        "neto": "100000",
        "iva": "21000",
        "total": "121000",
    }
    for nc_row in (
        {
            "fecha": "20/01/2026",
            "cuit": "30555555555",
            "proveedor": "POSNER S.A.",
            "neto": "5000",
            "iva": "1050",
            "total": "6050",
            "tipo_comprobante": "Nota de Crédito",
        },
        {
            "fecha": "20/01/2026",
            "cuit": "30555555555",
            "proveedor": "POSNER S.A.",
            "neto": "-5000",
            "iva": "-1050",
            "total": "-6050",
            "tipo_comprobante": "Nota de Crédito",
        },
        {
            "fecha": "20/01/2026",
            "cuit": "30555555555",
            "proveedor": "POSNER S.A.",
            "neto": "-5000",
            "iva": "-1050",
            "total": "-6050",
            # sin tipo: solo signos
        },
        {
            "fecha": "20/01/2026",
            "cuit": "30555555555",
            "proveedor": "POSNER S.A.",
            "neto": "5000",
            "iva": "1050",
            "total": "6050",
            "tipo_comprobante": "credit_note",
        },
        {
            "fecha": "20/01/2026",
            "cuit": "30555555555",
            "proveedor": "POSNER S.A.",
            "neto": "5000",
            "iva": "1050",
            "total": "6050",
            "es_nc": True,
        },
    ):
        result = build_asiento_resumen_compras(
            [base_fc, nc_row],
            padron=padron,
            year_month="2026-01",
        )
        assert result.balanced, (nc_row, result.warnings, result.totals)
        admin = next(ln for ln in result.lines if ln.cuenta_cod == "4.2.3.05.000")
        assert admin.haber == Decimal("5000.00"), nc_row
        assert admin.debe == Decimal("0")
        # Aguiar 121.000 − NC 6.050 → Debe/Haber 119.950
        assert result.totals["debe"] == "119.950,00"
        assert result.totals["haber"] == "119.950,00"


def test_demo_month_nc_totals():
    """Caso demo completo: Debe/Haber 180.450 con NC Posner al Haber."""
    padron = resolve_padron(
        padron_rows=[
            {"cuit": "30712345678", "razon_social": "AGUIAR", "cuenta_cod": "1.1.5.01.000"},
            {"cuit": "30666666666", "razon_social": "HARDCORE", "cuenta_cod": "1.1.5.01.000"},
            {"cuit": "30787654321", "razon_social": "BOLS", "cuenta_cod": "4.2.2.03.000"},
            {"cuit": "30555555555", "razon_social": "POSNER", "cuenta_cod": "4.2.3.05.000"},
        ]
    )
    result = build_asiento_resumen_compras(
        [
            {"fecha": "05/01/2026", "cuit": "30712345678", "neto": "100000", "iva": "21000", "total": "121000"},
            {"fecha": "08/01/2026", "cuit": "30666666666", "neto": "40000", "iva": "8400", "total": "48400"},
            {"fecha": "12/01/2026", "cuit": "30787654321", "neto": "10000", "iva": "2100", "total": "12100"},
            {
                "fecha": "20/01/2026",
                "cuit": "30555555555",
                "neto": "5000",
                "iva": "1050",
                "total": "6050",
                "tipo_comprobante": "Nota de Crédito",
            },
        ],
        padron=padron,
        year_month="2026-01",
    )
    assert result.balanced
    assert result.totals["debe"] == "180.450,00"
    assert result.totals["haber"] == "180.450,00"
    admin = next(ln for ln in result.lines if ln.cuenta_cod == "4.2.3.05.000")
    assert admin.haber == Decimal("5000.00")
    iva = next(ln for ln in result.lines if ln.cuenta_cod == "1.1.4.02.001")
    assert iva.debe == Decimal("30450.00")
    prov = next(ln for ln in result.lines if ln.cuenta_cod == "2.1.1.01.001")
    assert prov.haber == Decimal("175450.00")


def test_unclassified_falls_back_to_default_cuenta():
    result = build_asiento_resumen_compras(
        [
            {
                "fecha": "01/02/2026",
                "proveedor": "DESCONOCIDO SA",
                "cuit": "30111111111",
                "neto": "1000",
                "iva": "210",
                "total": "1210",
            }
        ],
        padron=[],
        year_month="2026-02",
        default_cuenta="1.1.5.01.000",
    )
    assert result.balanced
    assert result.unclassified
    assert any(ln.cuenta_cod == "1.1.5.01.000" for ln in result.lines)


def test_mcp_export_includes_xlsx_with_inline_padron():
    from facturia_matching.mcp.tools_holistor import tool_export_holistor_asientos

    out = tool_export_holistor_asientos(
        rows=[
            {
                "fecha": "05/01/2026",
                "cuit": "30712345678",
                "proveedor": "AGUIAR S.A.",
                "neto": "100000",
                "iva": "21000",
                "total": "121000",
            },
            {
                "fecha": "08/01/2026",
                "cuit": "30666666666",
                "proveedor": "HARDCORE ALIMENTOS S.A.",
                "neto": "40000",
                "iva": "8400",
                "total": "48400",
            },
            {
                "fecha": "12/01/2026",
                "cuit": "30787654321",
                "proveedor": "BOLS PLUS S.R.L.",
                "neto": "10000",
                "iva": "2100",
                "total": "12100",
            },
            {
                "fecha": "20/01/2026",
                "cuit": "30555555555",
                "proveedor": "POSNER S.A.",
                "neto": "5000",
                "iva": "1050",
                "total": "6050",
                "tipo_comprobante": "Nota de Crédito",
            },
        ],
        padron_rows=[
            {
                "cuit": "30712345678",
                "razon_social": "AGUIAR S.A.",
                "cuenta_cod": "1.1.5.01.000",
                "cuenta_nombre": "Mercaderías",
            },
            {
                "cuit": "30666666666",
                "razon_social": "HARDCORE ALIMENTOS S.A.",
                "cuenta_cod": "1.1.5.01.000",
                "cuenta_nombre": "Mercaderías",
            },
            {
                "cuit": "30787654321",
                "razon_social": "BOLS PLUS S.R.L.",
                "cuenta_cod": "4.2.2.03.000",
                "cuenta_nombre": "Gastos de Embalaje y Fletes",
            },
            {
                "cuit": "30555555555",
                "razon_social": "POSNER S.A.",
                "cuenta_cod": "4.2.3.05.000",
                "cuenta_nombre": "Gastos Varios de Administración",
            },
        ],
        year_month="2026-01",
        leyenda="Compras ARCA enero 2026 (demo)",
        include_xlsx=True,
    )
    assert out["ok"] is True
    assert out["balanced"] is True
    assert out["unclassified"] == []
    assert out["padron_source"] == "padron_rows"
    assert out["xlsx_base64"]
    assert out["filename"] == "holistor_asiento_enero.xlsx"
    assert out.get("download_url")
    assert len(out["lines"]) >= 4


def test_holistor_asiento_filename_mes():
    from datetime import date

    from facturia_matching.padron.holistor_asientos import holistor_asiento_filename

    assert holistor_asiento_filename(fecha=date(2026, 2, 28)) == "holistor_asiento_febrero.xlsx"
    assert holistor_asiento_filename(year_month="2026-03") == "holistor_asiento_marzo.xlsx"
    assert holistor_asiento_filename(fecha_s="31/01/2026", ext="csv") == "holistor_asiento_enero.csv"


def test_arca_shape_factura_b_y_nc_b():
    """ARCA: cuit_proveedor + subtotal. B trae solo total. «NC B» resta."""
    padron = resolve_padron(
        padron_rows=[
            {"cuit": "30717479390", "razon_social": "POCAS PULGAS", "cuenta_cod": "1.1.5.01.000"},
            {"cuit": "30710859775", "razon_social": "NAK STUFF", "cuenta_cod": "4.2.2.10.000"},
            {"cuit": "30717025055", "razon_social": "CHJ", "cuenta_cod": "4.2.2.03.000"},
        ]
    )
    rows = [
        {
            "fecha": "14/09/2026",
            "tipo_comprobante": "A",
            "proveedor": "DISTRIBUIDORA POCAS PULGAS S. R. L.",
            "cuit_proveedor": "30717479390",
            "subtotal": 844140.23,
            "iva": 177269.45,
            "total": 1021409.68,
        },
        {
            "fecha": "16/09/2026",
            "tipo_comprobante": "B",
            "proveedor": "CHJ SA",
            "cuit_proveedor": "30717025055",
            "subtotal": 0,
            "iva": 0,
            "total": 241430.82,
        },
        {
            "fecha": "19/09/2026",
            "tipo_comprobante": "B",
            "proveedor": "NAK STUFF S.R.L.",
            "cuit_proveedor": "30710859775",
            "subtotal": 0,
            "iva": 0,
            "total": 81316.74,
        },
        {
            "fecha": "19/09/2026",
            "tipo_comprobante": "NC B",
            "proveedor": "NAK STUFF S.R.L.",
            "cuit_proveedor": "30710859775",
            "subtotal": 0,
            "iva": 0,
            "total": 81316.74,
        },
    ]
    result = build_asiento_resumen_compras(rows, padron=padron, year_month="2026-09")
    assert result.balanced
    by_cuenta = {ln.cuenta_cod: (ln.debe, ln.haber) for ln in result.lines}
    # A: neto 844140.23 a mercadería. B CHJ: total entero a fletes.
    # NAK B y NC B se cancelan.
    assert by_cuenta["1.1.5.01.000"][0] == Decimal("844140.23")
    assert by_cuenta["4.2.2.03.000"][0] == Decimal("241430.82")
    assert "4.2.2.10.000" not in by_cuenta
    assert by_cuenta["1.1.4.02.001"][0] == Decimal("177269.45")
    assert by_cuenta["2.1.1.01.001"][1] == Decimal("1021409.68") + Decimal("241430.82")
