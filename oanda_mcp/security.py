"""Access control for the OANDA MCP server.

The server can place and close real orders, so every route that reads account
data or changes anything requires an API key once one is configured:

* ``OANDA_MCP_API_KEY``: the shared secret clients must send, either as
  ``Authorization: Bearer <key>`` or as ``X-API-Key: <key>``. Streaming
  endpoints opened by a browser (``/pricing/stream``) and the MCP SSE endpoint
  (``/sse``) also accept ``?api_key=<key>``, because ``EventSource`` cannot
  send headers.

Running without a key is only allowed in practice mode while the server is
bound to the local machine. Anything else (a network bind, Docker, or the live
environment) refuses to start without a key, unless ``ALLOW_UNAUTHENTICATED``
is set to ``true`` for a practice account.
"""

from __future__ import annotations

import hmac
import ipaddress
import os
from typing import Iterable, Optional

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

# Paths that never require a key: liveness check, the dashboard page itself
# (it holds no data; its API calls are authenticated) and the API docs.
PUBLIC_PATHS = frozenset(
    {"/", "/health", "/dashboard", "/docs", "/redoc", "/openapi.json", "/favicon.ico"}
)
PUBLIC_PREFIXES = ("/docs/",)
# Endpoints that browsers open with EventSource, which cannot send headers.
QUERY_KEY_PATHS = frozenset({"/pricing/stream", "/sse"})


class ConfigurationError(RuntimeError):
    """Raised when the security configuration is unsafe."""


def is_loopback(host: str) -> bool:
    """Return True when ``host`` only accepts connections from this machine."""
    if host in ("localhost", ""):
        return host == "localhost"
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _truthy(value: Optional[str]) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def get_api_key() -> Optional[str]:
    key = os.getenv("OANDA_MCP_API_KEY", "").strip()
    return key or None


def check_startup(host: str, environment: str, api_key: Optional[str]) -> None:
    """Refuse unsafe combinations before the server starts listening."""
    if api_key:
        if len(api_key) < 16:
            raise ConfigurationError(
                "OANDA_MCP_API_KEY must be at least 16 characters long."
            )
        return
    if environment == "live":
        raise ConfigurationError(
            "OANDA_MCP_API_KEY is required when OANDA_ENVIRONMENT=live. "
            'Generate one with: python -c "import secrets; print(secrets.token_urlsafe(32))"'
        )
    if not is_loopback(host) and not _truthy(os.getenv("ALLOW_UNAUTHENTICATED")):
        raise ConfigurationError(
            f"OANDA_MCP_API_KEY is required when the server listens on '{host}'. "
            "Set OANDA_MCP_API_KEY, bind to 127.0.0.1, or (practice accounts only) "
            "set ALLOW_UNAUTHENTICATED=true."
        )


def extract_key(request: Request) -> Optional[str]:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    header_key = request.headers.get("x-api-key")
    if header_key:
        return header_key.strip()
    if request.url.path in QUERY_KEY_PATHS:
        return request.query_params.get("api_key")
    return None


def key_matches(provided: Optional[str], expected: str) -> bool:
    if not provided:
        return False
    return hmac.compare_digest(provided.encode(), expected.encode())


def is_public(path: str, extra: Iterable[str] = ()) -> bool:
    return path in PUBLIC_PATHS or path in extra or path.startswith(PUBLIC_PREFIXES)


class APIKeyMiddleware(BaseHTTPMiddleware):
    """Rejects requests without a valid key when ``OANDA_MCP_API_KEY`` is set.

    The key is read on every request so that tests and restarts pick up the
    current environment.
    """

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        expected = get_api_key()
        if (
            expected is None
            or request.method == "OPTIONS"
            or is_public(request.url.path)
        ):
            return await call_next(request)
        if not key_matches(extract_key(request), expected):
            return JSONResponse(
                status_code=401,
                content={
                    "errorCode": "UNAUTHORIZED",
                    "errorMessage": "Missing or invalid API key. Send 'Authorization: Bearer <OANDA_MCP_API_KEY>'.",
                },
                headers={"WWW-Authenticate": "Bearer"},
            )
        return await call_next(request)


DASHBOARD_CSP = (
    "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Adds defensive headers; the dashboard gets a Content-Security-Policy."""

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        if request.url.path == "/dashboard":
            response.headers.setdefault("Content-Security-Policy", DASHBOARD_CSP)
        return response


def cors_origins() -> list[str]:
    """Explicit list of allowed cross-origin callers (empty = same origin only)."""
    raw = os.getenv("CORS_ORIGINS", "")
    return [o.strip() for o in raw.split(",") if o.strip() and o.strip() != "*"]
