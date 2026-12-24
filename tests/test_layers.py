"""Dirección de los imports entre paquetes (ver docs/capas.md).

Una capa usa las de abajo, nunca las de arriba. También cuentan los imports dentro de
funciones: esconden el ciclo, no lo sacan.
"""

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "src" / "facturia_matching"
PACKAGE = "facturia_matching"

# De abajo hacia arriba. Las de una misma fila no se importan entre sí.
LAYERS = (
    ("infra",),
    ("persistence",),
    ("facturia",),
    ("odoo",),
    ("padron",),
    ("core",),
    ("export", "miguitas"),
    ("api",),
    ("mcp",),
    ("main",),
)
RANK = {name: i for i, row in enumerate(LAYERS) for name in row}

# Imports hacia arriba que ya existían. Esta lista solo se achica: no agregar.
KNOWN_UPWARD = {
    ("odoo/catalog_resolve.py", "padron.fiscal.postgres"),
    ("odoo/import_/_utils.py", "core.amounts"),
    ("odoo/import_/purchase.py", "core.comprobante_tax"),
    ("odoo/import_/rows.py", "core.amounts"),
    ("odoo/import_/taxes.py", "core.amounts"),
    ("odoo/import_/taxes.py", "core.comprobante_tax"),
    ("odoo/import_/taxes.py", "padron.fiscal.taxes"),
    ("odoo/purchase_matching/_util.py", "core.amounts"),
    ("odoo/request_context.py", "padron.fiscal.taxes"),
    ("padron/excel/template_entrega.py", "core.number_format"),
    ("padron/fiscal/tax_catalog.py", "core.comprobante_tax"),
    ("padron/holistor/asientos_export.py", "core.number_format"),
    ("persistence/number_format_settings.py", "core.number_format"),
    ("persistence/partner_header_memory.py", "odoo.env"),
    ("persistence/process_conversions.py", "core.amounts"),
    ("persistence/process_conversions.py", "core.load_session"),
    ("persistence/process_conversions.py", "odoo.env"),
    ("persistence/product_label_memory.py", "odoo.env"),
    ("persistence/saved_row_remap.py", "odoo.catalog"),
    ("persistence/saved_row_remap.py", "odoo.env"),
    ("persistence/saved_row_remap.py", "odoo.purchase_matching"),
    ("persistence/saved_row_remap.py", "padron.fiscal.postgres"),
    ("persistence/template_sheet_memory.py", "padron.excel.concept_ai"),
}


def _imported_modules(tree, module_parts):
    """Módulos del proyecto que importa un archivo, como ``paquete.modulo``."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parent = [PACKAGE, *module_parts][: -node.level]
                base = ".".join([*parent, base] if base else parent)
            names = [f"{base}.{a.name}" for a in node.names] if base == PACKAGE else [base]
        else:
            continue
        for name in names:
            if name.startswith(PACKAGE + "."):
                yield name[len(PACKAGE) + 1 :]


def upward_imports(root=ROOT):
    found = set()
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root)
        if rel.as_posix() == "__init__.py":
            continue
        source = rel.parts[0] if len(rel.parts) > 1 else rel.stem
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for target in _imported_modules(tree, rel.with_suffix("").parts):
            package = target.split(".")[0]
            if package != source and RANK[package] >= RANK[source]:
                found.add((rel.as_posix(), target))
    return found


class LayerDirectionTests(unittest.TestCase):
    def test_every_package_has_a_layer(self):
        packages = {p.name for p in ROOT.iterdir() if p.is_dir() and any(p.rglob("*.py"))}
        self.assertEqual(packages - set(RANK), set(), "Agregá el paquete nuevo a LAYERS")

    def test_no_new_upward_imports(self):
        new = sorted(upward_imports() - KNOWN_UPWARD)
        detail = "\n".join(f"  {path} importa {target}" for path, target in new)
        self.assertEqual(
            new, [], f"Import hacia una capa de arriba (ver docs/capas.md):\n{detail}"
        )

    def test_known_list_has_no_leftovers(self):
        gone = sorted(KNOWN_UPWARD - upward_imports())
        self.assertEqual(gone, [], "Ya no existen: borralos de KNOWN_UPWARD")


if __name__ == "__main__":
    unittest.main()
