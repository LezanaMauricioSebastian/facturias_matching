#!/usr/bin/env python3
"""Sondeo SOLO LECTURA de la API de Miguitas Gastos.

Hace login (POST /api/auth/login), GET /api/facturas, GET /api/facturas/{id} y
GET de rutas probables de maestros. Nunca escribe en Miguitas.

Env: MIGUITAS_BASE_URL (default https://sisp.miguitas.site), MIGUITAS_EMAIL, MIGUITAS_PASSWORD.
Salida: data/miguitas_probe/ (gitignored), con CUIT/emails enmascarados.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import requests

BASE = os.environ.get("MIGUITAS_BASE_URL", "https://sisp.miguitas.site").rstrip("/")
OUT = Path(__file__).resolve().parent.parent / "data" / "miguitas_probe"
MASTER_PATHS = [
    "proveedores",
    "categorias",
    "categorias-gasto",
    "categorias_gasto",
    "centros-costo",
    "centros_costo",
    "centros-de-costo",
    "formas-pago",
    "usuarios",
    "me",
    "auth/me",
    "estados",
    "tipos-comprobante",
]
_CUIT = re.compile(r"\b\d{2}-?\d{8}-?\d\b")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def mask(value: Any) -> Any:
    if isinstance(value, str):
        return _EMAIL.sub("***@***", _CUIT.sub("XX-XXXXXXXX-X", value))
    if isinstance(value, list):
        return [mask(v) for v in value]
    if isinstance(value, dict):
        return {k: mask(v) for k, v in value.items()}
    return value


def shape(value: Any, depth: int = 0) -> Any:
    """Estructura (tipos/claves) sin valores, para ver el contrato."""
    if depth > 5:
        return "..."
    if isinstance(value, dict):
        return {k: shape(v, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [shape(value[0], depth + 1)] if value else []
    return type(value).__name__


def save(name: str, data: Any) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(mask(data), ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    email = os.environ.get("MIGUITAS_EMAIL")
    password = os.environ.get("MIGUITAS_PASSWORD")
    if not email or not password:
        print("Faltan MIGUITAS_EMAIL / MIGUITAS_PASSWORD", file=sys.stderr)
        return 2
    s = requests.Session()
    r = s.post(f"{BASE}/api/auth/login", json={"email": email, "password": password}, timeout=30)
    print("login", r.status_code)
    if r.status_code != 200:
        print(r.text[:300])
        return 1
    body = r.json()
    save("login_shape.json", shape(body))
    token = body.get("access_token")
    if not token:
        print("sin access_token; claves:", list(body))
        return 1
    s.headers["Authorization"] = f"Bearer {token}"

    r = s.get(f"{BASE}/api/facturas", timeout=120)
    print("facturas", r.status_code, f"{len(r.content)} bytes")
    if r.status_code == 200:
        data = r.json()
        items = data if isinstance(data, list) else data.get("data") or data.get("facturas") or []
        print("envelope:", type(data).__name__, list(data) if isinstance(data, dict) else "", "items:", len(items))
        save("facturas_list_shape.json", shape(data))
        save("facturas_list_sample.json", items[:3] if items else data)
        if items:
            fid = items[0].get("id")
            d = s.get(f"{BASE}/api/facturas/{fid}", timeout=60)
            print("detalle", fid, d.status_code)
            if d.status_code == 200:
                save("factura_detalle_shape.json", shape(d.json()))
                save("factura_detalle_sample.json", d.json())

    for p in MASTER_PATHS:  # solo GET
        rr = s.get(f"{BASE}/api/{p}", timeout=30)
        print(f"GET /api/{p}", rr.status_code)
        if rr.status_code == 200:
            try:
                save(f"master_{p.replace('/', '_')}.json", rr.json())
            except ValueError:
                pass
    print("salida en", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
