"""Request-scoped FacturIA session from OAuth access token (ci_session)."""

from __future__ import annotations

from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class McpAuthContext:
    username: str = ""
    session_cookie: str = ""  # raw ci_session value (no "ci_session=" prefix)


_CTX: ContextVar[Optional[McpAuthContext]] = ContextVar("facturia_mcp_auth", default=None)


def get_auth_context() -> Optional[McpAuthContext]:
    return _CTX.get()


def set_auth_context(*, username: str = "", session_cookie: str = "") -> Token:
    return _CTX.set(
        McpAuthContext(
            username=(username or "").strip(),
            session_cookie=(session_cookie or "").strip(),
        )
    )


def reset_auth_context(token: Token) -> None:
    _CTX.reset(token)


def facturia_cookie_header() -> str:
    """Cookie header value for FacturIA, or empty."""
    ctx = get_auth_context()
    if ctx and ctx.session_cookie:
        raw = ctx.session_cookie
        if raw.lower().startswith("ci_session="):
            return raw
        return f"ci_session={raw}"
    return ""
