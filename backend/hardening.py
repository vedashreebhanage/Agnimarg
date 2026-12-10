"""Phase 6 hardening: security headers, request size cap, request ids with access logging, and simple metrics.

All pure ASGI/Starlette middleware with no extra dependencies. Metrics are in-memory counters (per process), enough for one server;
a multi-worker deployment would scrape each worker or move to Prometheus' client library."""
from __future__ import annotations

import logging
import os
import time
import uuid
from collections import Counter

from fastapi import Request
from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.middleware.base import BaseHTTPMiddleware

log = logging.getLogger("agnimarg.access")
MAX_BODY_BYTES = int(os.environ.get("AGNIMARG_MAX_BODY_BYTES", 6 * 1024 * 1024))   # photos are the largest legitimate upload

_requests: Counter = Counter()      # (method, status class) -> count
_latency_sum = 0.0
_latency_n = 0
STARTED = time.time()

STATIC_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "geolocation=(self), camera=(), microphone=()",
}


def _is_production() -> bool:
    return os.environ.get("AGNIMARG_ENV", "").strip().lower() == "production"


class HardeningMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        global _latency_sum, _latency_n
        rid = uuid.uuid4().hex[:12]
        t0 = time.perf_counter()
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
            resp = JSONResponse({"detail": "Request body too large."}, status_code=413)
        else:
            resp = await call_next(request)
        dt = time.perf_counter() - t0
        for k, v in STATIC_HEADERS.items():
            resp.headers.setdefault(k, v)
        if request.url.path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
            resp.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        if _is_production():
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        resp.headers["X-Request-ID"] = rid
        _requests[(request.method, f"{resp.status_code // 100}xx")] += 1
        _latency_sum += dt
        _latency_n += 1
        # Path only, never the query string (it can carry tokens) and never headers or bodies.
        log.info("rid=%s %s %s -> %s %.1fms", rid, request.method, request.url.path, resp.status_code, dt * 1000)
        return resp


def metrics_text() -> str:
    lines = ["# TYPE agnimarg_http_requests_total counter"]
    for (method, cls), n in sorted(_requests.items()):
        lines.append(f'agnimarg_http_requests_total{{method="{method}",status="{cls}"}} {n}')
    lines += ["# TYPE agnimarg_http_request_seconds_sum counter", f"agnimarg_http_request_seconds_sum {_latency_sum:.6f}",
              "# TYPE agnimarg_http_request_seconds_count counter", f"agnimarg_http_request_seconds_count {_latency_n}",
              "# TYPE agnimarg_uptime_seconds gauge", f"agnimarg_uptime_seconds {time.time() - STARTED:.0f}"]
    return "\n".join(lines) + "\n"


def metrics_response(authorization: str | None):
    """Scrapers send 'Authorization: Bearer <AGNIMARG_METRICS_TOKEN>'. With no token configured the endpoint does not exist."""
    import hmac
    token = os.environ.get("AGNIMARG_METRICS_TOKEN")
    if not token:
        return JSONResponse({"detail": "Not found."}, status_code=404)
    given = (authorization or "").removeprefix("Bearer ")
    if not hmac.compare_digest(given.encode(), token.encode()):
        return JSONResponse({"detail": "Not allowed."}, status_code=401)
    return PlainTextResponse(metrics_text())
