"""Identidad de una conversión guardada: qué plantilla usa y de qué perfil es.

``persistence`` no sabe de perfiles Odoo: el que llama arma esto (``odoo.env.conversion_template``).
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ConversionTemplate:
    """Fila de ``export_templates`` (FK de ``process_conversions.template_id``)."""

    id: int
    name: str
    odoo_profile: str
