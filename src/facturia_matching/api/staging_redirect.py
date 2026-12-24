"""Paneles que FacturIA staging abre en producción: se redirigen a ``odoo-dev``.

El modal de FacturIA apunta siempre al servicio de producción, también en staging.
Ahí el proceso no existe o, peor, es otro real con el mismo número y empresa. Se
reconoce por el ``Referer`` del iframe; si el navegador no lo manda, no se redirige.
"""

from __future__ import annotations

from typing import Optional
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import RedirectResponse

from facturia_matching.infra.config import is_dev_ui

STAGING_FACTURIA_HOST = "facturia-staging.sudata.co"
STAGING_UI_BASE = "https://odoo-dev-1082816529926.southamerica-east1.run.app"
# Solo las páginas que abre el iframe: la API y los assets cuelgan de ellas.
_PAGES = ("/", "/static/miguitas.html", "/static/padron_excel.html")


def staging_redirect(request: Request) -> Optional[RedirectResponse]:
    """Redirección a ``odoo-dev``, o ``None`` si el pedido se atiende acá."""
    path = request.url.path
    if request.method not in ("GET", "HEAD") or path not in _PAGES:
        return None
    try:
        referer_host = urlsplit(request.headers.get("referer", "")).hostname
    except ValueError:
        return None
    # odoo-dev recibe el mismo Referer: sin este control sería un bucle.
    if referer_host != STAGING_FACTURIA_HOST or is_dev_ui():
        return None
    query = request.url.query
    url = f"{STAGING_UI_BASE}{path}" + (f"?{query}" if query else "")
    return RedirectResponse(url, status_code=307, headers={"Cache-Control": "no-store"})
