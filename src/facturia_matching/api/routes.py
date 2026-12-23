"""FastAPI route handlers — facade que compone routers por dominio."""

from fastapi import APIRouter

from facturia_matching.api.route_holistor import router as holistor_router
from facturia_matching.api.route_meta import router as meta_router
from facturia_matching.api.route_miguitas import router as miguitas_router
from facturia_matching.api.route_odoo import router as odoo_router
from facturia_matching.api.route_padron_config import router as padron_config_router
from facturia_matching.api.route_padron_facturas import router as padron_facturas_router
from facturia_matching.api.route_padron_sheets import router as padron_sheets_router
from facturia_matching.api.route_proceso import router as proceso_router

router = APIRouter()
router.include_router(meta_router)
router.include_router(miguitas_router)
router.include_router(odoo_router)
router.include_router(padron_config_router)
router.include_router(padron_sheets_router)
router.include_router(padron_facturas_router)
router.include_router(holistor_router)
router.include_router(proceso_router)
