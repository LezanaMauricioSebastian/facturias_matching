"""Shim. Implementación: facturia_matching.padron.holistor.holistor_asientos."""
import sys as _sys
import types as _types

from facturia_matching.padron.holistor import holistor_asientos as _src


class _LiveShim(_types.ModuleType):
    def __getattribute__(self, name):
        if name.startswith("__"):
            return super().__getattribute__(name)
        try:
            return getattr(_src, name)
        except AttributeError:
            return super().__getattribute__(name)

    def __setattr__(self, name, value):
        if not name.startswith("__"):
            setattr(_src, name, value)
        super().__setattr__(name, value)


_mod = _sys.modules[__name__]
_mod.__class__ = _LiveShim
for _name, _value in list(vars(_src).items()):
    if not _name.startswith("__"):
        setattr(_mod, _name, _value)
