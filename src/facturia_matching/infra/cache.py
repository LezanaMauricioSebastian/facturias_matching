"""Caches en memoria: un TTL común y un registro para vaciarlos todos.

Todos viven en el proceso: en Cloud Run cada instancia tiene los suyos y vaciarlos
en una no afecta a las demás.

- Cache nuevo: ``TtlCache("area.nombre", ttl=...)``; queda registrado solo.
- Cache con forma propia: ``@registered_cache("area.nombre")`` sobre su función de vaciado.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, Generic, List, Optional, Tuple, TypeVar

V = TypeVar("V")
_F = TypeVar("_F", bound=Callable[..., Any])

_registry: Dict[str, Callable[[], Any]] = {}


def registered_cache(name: str) -> Callable[[_F], _F]:
    """Registra una función de vaciado; se tiene que poder llamar sin argumentos."""

    def wrap(clear: _F) -> _F:
        if name in _registry:
            raise ValueError(f"cache ya registrado: {name}")
        _registry[name] = clear
        return clear

    return wrap


def registered_cache_names() -> List[str]:
    return sorted(_registry)


def reset_all_caches() -> None:
    """Vacía todos los caches de los módulos ya importados (tests, soporte)."""
    for clear in list(_registry.values()):
        clear()


class TtlCache(Generic[V]):
    """Diccionario con vencimiento, seguro entre threads.

    ``ttl`` en segundos (``None`` = no vence); se puede pisar en cada ``get``. Un
    valor vencido se conserva para ``get_stale`` (fallback si la fuente falla).
    """

    def __init__(self, name: str, ttl: Optional[float] = None):
        self._ttl = ttl
        self._data: Dict[Any, Tuple[float, V]] = {}
        self._lock = threading.Lock()
        registered_cache(name)(self.clear)

    def get(self, key: Any, *, ttl: Optional[float] = None) -> Optional[V]:
        limit = self._ttl if ttl is None else ttl
        with self._lock:
            entry = self._data.get(key)
        if entry is None:
            return None
        if limit is not None and time.monotonic() - entry[0] >= limit:
            return None
        return entry[1]

    def get_stale(self, key: Any) -> Optional[V]:
        with self._lock:
            entry = self._data.get(key)
        return entry[1] if entry else None

    def set(self, key: Any, value: V) -> None:
        with self._lock:
            self._data[key] = (time.monotonic(), value)

    def discard(self, match: Callable[[Any], bool]) -> None:
        """Borra las claves que cumplen ``match``."""
        with self._lock:
            for key in [k for k in self._data if match(k)]:
                del self._data[key]

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
