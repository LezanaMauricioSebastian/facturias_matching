"""Paquete Excel/Sheets. El módulo histórico ``padron.excel`` se reexporta acá.

No hay ``padron/excel.py``: ese path es este paquete. Las funciones de
fuzzy matching viven en ``excel/excel.py``.
"""

from facturia_matching.padron.excel import excel as _excel

import sys as _sys

_dst = _sys.modules[__name__].__dict__
_dst.update(
    {
        k: v
        for k, v in vars(_excel).items()
        if not k.startswith("__") and k not in _dst
    }
)
