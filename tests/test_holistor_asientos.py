"""Asiento resumen Holistor (compras ARCA → plantilla Importar asientos)."""

from __future__ import annotations

import io
from decimal import Decimal
from pathlib import Path

from facturia_matching.padron.holistor.asientos_export import lines_to_xlsx_bytes
from facturia_matching.padron.holistor.holistor_asientos import (
    build_asiento_resumen_compras,
    HOLISTOR_ASIENTO_COLUMNS,
    load_padron_proveedores_cuentas,
    parse_money,
    resolve_padron,
)
from facturia_matching.padron.holistor.plan_rows import (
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

    from facturia_matching.padron.holistor.asientos_export import (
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

    from facturia_matching.padron.holistor.holistor_asientos import format_cuenta_cod_export

    assert format_cuenta_cod_export("1.1.5.01.000") == "11501000"
    assert format_cuenta_cod_export("1.1.4.02.001") == "11402001"
    assert format_cuenta_cod_export("1.1.5.01.000 (Mercaderías)") == "11501000"
    assert format_cuenta_cod_export("11501000 (Mercaderías)") == "11501000"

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
    merc = next(ln for ln in result.lines if ln.cuenta_cod == "1.1.5.01.000")
    assert "(" not in merc.concepto
    assert merc.concepto == "Mercaderías"


def test_chat_muestra_nombre_y_excel_no_lleva_parentesis():
    """El preview dice qué es la cuenta. El XLSX queda solo con el código."""
    from io import BytesIO

    from openpyxl import load_workbook

    from facturia_matching.padron.holistor.asientos_export import (
        asiento_line_from_dict,
        build_preview_payload,
        lines_to_xlsx_bytes,
    )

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
        default_cuenta="1.1.5.01.000 (Mercaderías)",
    )
    payload = build_preview_payload(result)
    gasto = next(row for row in payload["lines"] if row["Debe"])
    assert gasto["cuenta_nombre"] == "Mercaderías"
    assert gasto["Cuenta Cód."] == "1.1.5.01.000"
    assert "(" not in gasto["Cuenta Cód."]
    assert "(" not in (gasto["Concepto"] or "")

    rebuilt = asiento_line_from_dict(
        {"Cuenta Cód.": "1.1.4.02.001 (IVA Crédito Fiscal)", "Debe": "210,00", "Concepto": "IVA (crédito)"}
    )
    assert rebuilt.cuenta_cod == "1.1.4.02.001"
    assert "(" not in rebuilt.concepto
    wb = load_workbook(BytesIO(lines_to_xlsx_bytes(result.lines)))
    ws = wb["Asientos"]
    for row in ws.iter_rows(min_row=2, max_col=13, values_only=True):
        for value in row:
            assert "(" not in str(value or "")


def test_mcp_export_includes_xlsx_with_inline_padron(monkeypatch):
    monkeypatch.setenv("HOLISTOR_PLAN_SKIP_DRIVE", "1")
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
        empresa="tambo",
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

    from facturia_matching.padron.holistor.asientos_export import holistor_asiento_filename

    assert holistor_asiento_filename(fecha=date(2026, 2, 28)) == "holistor_asiento_febrero.xlsx"
    assert holistor_asiento_filename(year_month="2026-03") == "holistor_asiento_marzo.xlsx"
    assert holistor_asiento_filename(fecha_s="31/01/2026", ext="csv") == "holistor_asiento_enero.csv"
    assert (
        holistor_asiento_filename(meses=["2026-01", "2026-02"]) == "holistor_asientos.xlsx"
    )


def test_decir_asiento_multi_mes_un_solo_excel():
    from facturia_matching.mcp.holistor_download import (
        DOWNLOAD_LINK_LABEL,
        aviso_no_loop_por_mes,
        decir_asiento_listo,
        months_from_rows,
    )

    decir = decir_asiento_listo(meses=["2026-01", "2026-02", "2026-03"])
    assert "Un solo Excel con los 3 asientos" in decir
    assert "Holistor los separa" in decir
    assert DOWNLOAD_LINK_LABEL in decir

    rows = [
        {"fecha": "15/01/2026"},
        {"fecha": "10/02/2026"},
        {"fecha": "01/03/2026"},
    ]
    assert months_from_rows(rows) == ["2026-01", "2026-02", "2026-03"]
    aviso = aviso_no_loop_por_mes(
        year_month="2026-01",
        meses_en_preview=months_from_rows(rows),
        meses_en_resultado=["2026-01"],
    )
    assert "PROHIBIDO" in aviso
    assert "sin year_month" in aviso


def test_asiento_multi_mes_un_solo_xlsx():
    """Sin year_month: varios meses → varios asientos en un XLSX."""
    from openpyxl import load_workbook

    padron = resolve_padron(
        padron_rows=[
            {"cuit": "30712345678", "razon_social": "AGUIAR", "cuenta_cod": "1.1.5.01.000"},
            {"cuit": "30787654321", "razon_social": "BOLS", "cuenta_cod": "4.2.2.03.000"},
        ]
    )
    rows = [
        {
            "fecha": "15/01/2026",
            "cuit": "30712345678",
            "proveedor": "AGUIAR S.A.",
            "neto": "10000",
            "iva": "2100",
            "total": "12100",
        },
        {
            "fecha": "10/02/2026",
            "cuit": "30787654321",
            "proveedor": "BOLS PLUS S.R.L.",
            "neto": "5000",
            "iva": "1050",
            "total": "6050",
        },
    ]
    result = build_asiento_resumen_compras(rows, padron=padron)
    assert result.balanced, result.warnings
    assert result.totals.get("meses") == "2026-01,2026-02"
    assert result.totals.get("asientos") == "2"
    numeros = {ln.numero_asiento for ln in result.lines}
    assert numeros == {1, 2}
    fechas = {ln.fecha for ln in result.lines}
    assert "31/01/2026" in fechas
    assert "28/02/2026" in fechas
    xlsx = lines_to_xlsx_bytes(result.lines)
    wb = load_workbook(io.BytesIO(xlsx))
    ws = wb["Asientos"]
    # header + líneas de ambos meses
    assert ws.max_row > 1
    nums_xlsx = {ws.cell(r, 4).value for r in range(2, ws.max_row + 1)}
    assert nums_xlsx == {1, 2}

    solo_enero = build_asiento_resumen_compras(
        rows, padron=padron, year_month="2026-01"
    )
    assert solo_enero.totals.get("meses") == "2026-01"
    assert {ln.fecha for ln in solo_enero.lines} == {"31/01/2026"}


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


def test_catalogo_tambo_y_gruca_sin_demo():
    from facturia_matching.padron.holistor.plan_integrations import list_empresas, resolve_integration

    slugs = {item["slug"] for item in list_empresas()}
    assert "tambo" in slugs
    assert "gruca" in slugs
    assert "demo" not in slugs
    gruca = resolve_integration("grupo citmat")
    assert gruca is not None
    assert gruca["slug"] == "gruca"
    assert resolve_integration("GRUCA")["slug"] == "gruca"
    assert resolve_integration("empresa que no existe") is None


def test_asiento_gruca_usa_su_plan():
    from facturia_matching.padron.holistor.plan_rows import role_code

    plan = _FIXTURE / "plan_cuentas_gruca.csv"
    assert role_code("iva", plan) == "1.1.4.02.001"
    assert role_code("mercaderia", plan) == "1.1.5.01.000"
    assert role_code("proveedores", plan) == "2.1.1.01.001"
    result = build_asiento_resumen_compras(
        [
            {
                "fecha": "05/01/2026",
                "cuit": "30712345678",
                "proveedor": "AGUIAR S.A.",
                "neto": "100",
                "iva": "21",
                "total": "121",
            }
        ],
        year_month="2026-01",
        plan_path=plan,
    )
    assert result.balanced, result.warnings
    codes = {ln.cuenta_cod for ln in result.lines}
    assert codes == {"1.1.5.01.000", "1.1.4.02.001", "2.1.1.01.001"}


def test_plan_sin_cuentas_de_sistema_no_inventa_tambo(monkeypatch, tmp_path):
    for key in (
        "HOLISTOR_IVA_CUENTA",
        "HOLISTOR_PROVEEDORES_CUENTA",
        "HOLISTOR_MERCADERIA_CUENTA",
    ):
        monkeypatch.delenv(key, raising=False)
    plan = tmp_path / "plan_cuentas_vacio_roles.csv"
    plan.write_text(
        "codigo,descripcion,nivel,imputable,alias,capitulo\n"
        "1.1.1.01.000,Caja,4,1,CAJA,Activo\n",
        encoding="utf-8",
    )
    result = build_asiento_resumen_compras(
        [
            {
                "fecha": "05/01/2026",
                "cuit": "1",
                "proveedor": "X",
                "neto": "100",
                "iva": "21",
                "total": "121",
            }
        ],
        year_month="2026-01",
        plan_path=plan,
    )
    codes = {ln.cuenta_cod for ln in result.lines}
    assert "1.1.4.02.001" not in codes
    assert "2.1.1.01.001" not in codes
    assert "1.1.5.01.000" not in codes
    assert any("IVA Crédito Fiscal" in w for w in result.warnings)
    assert any("Proveedor 1" in w for w in result.warnings)


def test_empresa_desconocida_no_cae_al_demo():
    result = build_asiento_resumen_compras(
        [{"fecha": "05/01/2026", "neto": "10", "iva": "2", "total": "12"}],
        year_month="2026-01",
        empresa="nadie",
    )
    assert result.lines == []
    assert any("nadie" in w for w in result.warnings)


def test_dynamic_sheets_discovery_and_multiple_plans_per_empresa(monkeypatch, tmp_path):
    """Descubre planes desde integraciones Sheets FacturIA sin tocar integrations.json."""
    from facturia_matching.padron.holistor import plan_integrations, plan_selection, plan_source, plan_summary

    monkeypatch.delenv("HOLISTOR_PLAN_SKIP_DRIVE", raising=False)
    monkeypatch.delenv("HOLISTOR_PLAN_SKIP_SHEETS", raising=False)
    monkeypatch.setattr(plan_integrations, "_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(plan_source, "_CACHE_DIR", tmp_path / "cache")

    fake_integrations = [
        {
            "id": 13,
            "company_id": 37,
            "name": "plan_cuentas_tambo",
            "spreadsheet_id": "SID_TAMBO",
            "sheet_title": "plan_cuentas_tambo",
            "sheet_gid": "111",
            "selected_columns": '["codigo","descripcion","nivel","imputable","alias","capitulo"]',
            "is_active": 1,
            "deleted_at": None,
        },
        {
            "id": 14,
            "company_id": 37,
            "name": "Asiento_tipo",
            "spreadsheet_id": "SID_TIPOS",
            "sheet_title": "Tipos de asiento",
            "sheet_gid": "222",
            "selected_columns": '["cod","Asiento"]',
            "is_active": 1,
            "deleted_at": None,
        },
        {
            "id": 15,
            "company_id": 37,
            "name": "Plan_Cluentas_imputables",
            "spreadsheet_id": "SID_IMP",
            "sheet_title": "Imputables",
            "sheet_gid": "333",
            "selected_columns": '["Cuenta contable","Descripción","Nivel","Imputabilidad","Alias","Capítulo"]',
            "is_active": 1,
            "deleted_at": None,
        },
        {
            "id": 19,
            "company_id": 37,
            "name": "plan_cuentas_tambo_inversiones",
            "spreadsheet_id": "SID_TAMBO_INV",
            "sheet_title": "Inversiones",
            "sheet_gid": "444",
            "selected_columns": '["codigo","descripcion","nivel","imputable","alias","capitulo"]',
            "is_active": 1,
            "deleted_at": None,
        },
    ]

    sheet_rows_by_sid = {
        "SID_TAMBO": [
            {"codigo": "1.1.4.02.001", "descripcion": "IVA Crédito Fiscal", "nivel": "5", "imputable": "1", "alias": "", "capitulo": "Activo"},
            {"codigo": "1.1.5.01.000", "descripcion": "Mercaderías", "nivel": "4", "imputable": "1", "alias": "MERC", "capitulo": "Activo"},
            {"codigo": "2.1.1.01.001", "descripcion": "Proveedor 1", "nivel": "5", "imputable": "1", "alias": "", "capitulo": "Pasivo"},
        ],
        "SID_TAMBO_INV": [
            {"codigo": "1.2.1.01.001", "descripcion": "IVA Crédito Fiscal", "nivel": "5", "imputable": "1", "alias": "", "capitulo": "Activo"},
            {"codigo": "1.2.5.01.000", "descripcion": "Inversiones Temporarias", "nivel": "4", "imputable": "1", "alias": "MERC", "capitulo": "Activo"},
            {"codigo": "2.2.1.01.001", "descripcion": "Proveedor 1", "nivel": "5", "imputable": "1", "alias": "", "capitulo": "Pasivo"},
        ],
        "SID_IMP": [
            {"Cuenta contable": "1.1.4.02.001", "Descripción": "IVA Crédito Fiscal", "Nivel": "5", "Imputabilidad": "Imputable", "Alias": "", "Capítulo": "Activo"},
            {"Cuenta contable": "1.1.5.01.000", "Descripción": "Mercaderías", "Nivel": "4", "Imputabilidad": "Imputable", "Alias": "MERC", "Capítulo": "Activo"},
            {"Cuenta contable": "2.1.1.01.001", "Descripción": "Proveedor 1", "Nivel": "5", "Imputabilidad": "Imputable", "Alias": "", "Capítulo": "Pasivo"},
        ],
    }

    monkeypatch.setattr(plan_integrations, "_load_facturia_sheet_integrations", lambda company_id=None: list(fake_integrations))
    monkeypatch.setattr(plan_source, "_fetch_sheet_rows", lambda sid, gid=None, sheet_title=None, force=False: sheet_rows_by_sid[sid])

    planes = plan_integrations.list_planes(company_id=37)
    names = [p["name"] for p in planes]
    assert "plan_cuentas_tambo" in names
    assert "plan_cuentas_tambo_inversiones" in names
    assert "Plan_Cluentas_imputables" not in names
    assert "Asiento_tipo" not in names

    # Ambiguo para empresa="tambo" (hay 2 planes) → needs_plan
    rec, err = plan_selection.resolve_plan_selection(empresa="tambo", company_id=37)
    assert rec is None
    assert err and err.get("needs_plan") is True
    assert len(err["planes"]) == 2

    # Elegir plan explícito resuelve sin ambigüedad
    rec_inv, err_inv = plan_selection.resolve_plan_selection(
        empresa="tambo", plan="plan_cuentas_tambo_inversiones", company_id=37
    )
    assert err_inv is None
    assert rec_inv is not None
    summary = plan_summary.summarize_plan(rec_inv, company_id=37)
    assert summary["cuentas_imputables"] == 3
    assert summary["cuentas_sistema"]["mercaderia"] == "1.2.5.01.000"

    # Plan con headers en español ("Cuenta contable", "Imputabilidad": "Imputable")
    # se normaliza bien siempre que el nombre siga plan_cuentas_{empresa}
    fake_integrations.append(
        {
            "id": 98,
            "company_id": 37,
            "name": "plan_cuentas_espanol",
            "spreadsheet_id": "SID_IMP",
            "sheet_title": "Imputables",
            "sheet_gid": "333",
            "selected_columns": '["Cuenta contable","Descripción","Nivel","Imputabilidad","Alias","Capítulo"]',
            "is_active": 1,
            "deleted_at": None,
        }
    )
    rec_imp, err_imp = plan_selection.resolve_plan_selection(plan="plan_cuentas_espanol", company_id=37)
    assert err_imp is None
    assert rec_imp is not None
    sum_imp = plan_summary.summarize_plan(rec_imp, company_id=37)
    assert sum_imp["cuentas_imputables"] == 3
    assert sum_imp["cuentas_sistema"]["iva"] == "1.1.4.02.001"

    # Escalabilidad: nueva integración aparece sin tocar código ni JSON
    fake_integrations.append(
        {
            "id": 99,
            "company_id": 37,
            "name": "plan_cuentas_acme",
            "spreadsheet_id": "SID_ACME",
            "sheet_title": "ACME",
            "sheet_gid": "999",
            "selected_columns": '["codigo","descripcion","nivel","imputable"]',
            "is_active": 1,
            "deleted_at": None,
        }
    )
    sheet_rows_by_sid["SID_ACME"] = [
        {"codigo": "9.1.4.001", "descripcion": "IVA Crédito Fiscal", "nivel": "4", "imputable": "1", "alias": "", "capitulo": "Activo"},
        {"codigo": "9.1.5.000", "descripcion": "Mercaderías", "nivel": "4", "imputable": "1", "alias": "MERC", "capitulo": "Activo"},
        {"codigo": "9.2.1.001", "descripcion": "Proveedor 1", "nivel": "4", "imputable": "1", "alias": "", "capitulo": "Pasivo"},
    ]
    acme_planes = plan_integrations.list_planes(company_id=37, empresa="acme")
    assert len(acme_planes) == 1
    assert acme_planes[0]["name"] == "plan_cuentas_acme"
    res_acme = build_asiento_resumen_compras(
        [{"fecha": "05/01/2026", "neto": "100", "iva": "21", "total": "121"}],
        year_month="2026-01",
        empresa="acme",
        company_id=37,
    )
    assert res_acme.balanced
    assert {ln.cuenta_cod for ln in res_acme.lines} == {"9.1.4.001", "9.1.5.000", "9.2.1.001"}


def test_plan_cache_ttl_invalidation_and_multi_query(monkeypatch, tmp_path):
    """Cache TTL evita re-leer Sheets en cada búsqueda; invalidate_plan_cache refresca."""
    from facturia_matching.padron.holistor import plan_integrations, plan_search, plan_source

    plan_source.clear_plan_cache()
    monkeypatch.delenv("HOLISTOR_PLAN_SKIP_DRIVE", raising=False)
    monkeypatch.delenv("HOLISTOR_PLAN_SKIP_SHEETS", raising=False)
    monkeypatch.setenv("HOLISTOR_PLAN_CACHE_TTL", "300")
    monkeypatch.setattr(plan_integrations, "_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(plan_source, "_CACHE_DIR", tmp_path / "cache")

    fetch_calls = {"count": 0}
    fake_integrations = [
        {
            "id": 18,
            "company_id": 37,
            "name": "plan_cuentas_gruca",
            "spreadsheet_id": "SID_GRUCA_CACHE",
            "sheet_title": "plan_cuentas_gruca",
            "sheet_gid": "844083751",
            "selected_columns": '["codigo","descripcion","nivel","imputable","alias","capitulo"]',
            "is_active": 1,
            "deleted_at": None,
        }
    ]
    rows_v1 = [
        {"codigo": "1.1.1.01.000", "descripcion": "Caja", "nivel": "4", "imputable": "1", "alias": "CAJA", "capitulo": "Activo"},
        {"codigo": "1.1.4.02.001", "descripcion": "IVA Crédito Fiscal", "nivel": "5", "imputable": "1", "alias": "", "capitulo": "Activo"},
        {"codigo": "1.1.5.01.000", "descripcion": "Mercaderías", "nivel": "4", "imputable": "1", "alias": "MERC", "capitulo": "Activo"},
        {"codigo": "2.1.1.01.001", "descripcion": "Proveedor 1", "nivel": "5", "imputable": "1", "alias": "", "capitulo": "Pasivo"},
    ]

    def _fake_fetch(sid, gid=None, sheet_title=None, force=False):
        fetch_calls["count"] += 1
        return list(rows_v1)

    monkeypatch.setattr(plan_integrations, "_load_facturia_sheet_integrations", lambda company_id=None, force=False: list(fake_integrations))
    monkeypatch.setattr(plan_source, "_fetch_sheet_rows", _fake_fetch)

    p1 = plan_source.materialize_plan("gruca", company_id=37)
    p2 = plan_source.materialize_plan("gruca", company_id=37)
    p3 = plan_source.materialize_plan("gruca", company_id=37)
    assert p1 == p2 == p3
    assert fetch_calls["count"] == 1

    # Búsqueda insensible a tildes y mayúsculas + multi-query en una sola lectura
    assert plan_search.suggest_codes("credito", path=p1)[0]["codigo"] == "1.1.4.02.001"
    assert plan_search.suggest_codes("IVA", path=p1)[0]["codigo"] == "1.1.4.02.001"
    grouped = plan_search.suggest_codes_multi(["caja", "IVA", "mercader"], path=p1)
    assert set(grouped.keys()) == {"caja", "IVA", "mercader"}
    assert grouped["IVA"][0]["codigo"] == "1.1.4.02.001"
    assert grouped["caja"][0]["codigo"] == "1.1.1.01.000"

    # Invalidar cache fuerza nueva lectura de la hoja
    plan_source.invalidate_plan_cache("gruca")
    plan_source.materialize_plan("gruca", company_id=37)
    assert fetch_calls["count"] == 2
    plan_source.clear_plan_cache()
