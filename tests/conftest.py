"""Los tests unitarios no leen el ``.env`` local ni salen a la red.

Sin esto, un test que no mockea todo abre conexiones reales (MySQL, Postgres, Odoo) con
las credenciales de quien lo corre, y tarda lo que tarde la red. Los de integración y
los «live» quedan afuera: se activan por ruta (``tests/integration``) o con sus variables.
"""

import os
import socket

import dotenv

_LIVE_FLAGS = ("FACTURIA_IT_PROCESS_NUMBERS", "FACTURIA_UOM_AI_LIVE")
_LOCAL = {"127.0.0.1", "::1", "localhost", None, ""}

_connect = socket.socket.connect
_getaddrinfo = socket.getaddrinfo


def _local_connect(sock, address):
    if isinstance(address, tuple) and address[0] not in _LOCAL:
        raise OSError(f"red bloqueada en tests unitarios: {address[0]}")
    return _connect(sock, address)


def _local_getaddrinfo(host, *args, **kwargs):
    if host not in _LOCAL:
        raise socket.gaierror(f"red bloqueada en tests unitarios: {host}")
    return _getaddrinfo(host, *args, **kwargs)


def pytest_configure(config):
    live = any(os.environ.get(flag) for flag in _LIVE_FLAGS)
    if live or any("integration" in str(arg) for arg in config.args):
        return
    dotenv.load_dotenv = lambda *args, **kwargs: False
    socket.socket.connect = _local_connect
    socket.getaddrinfo = _local_getaddrinfo
