"""Minimal in-process rate limiting — per the Prototype Plan's security table:
"Rate Limiting: Yes (basic) ... FastAPI slowapi or hosting platform limits".
Hand-rolled instead of adding the slowapi dependency, since a sliding-window
counter per (client IP, bucket) is ~30 lines and this only needs to survive a
single-process demo, not a multi-worker production deployment.

/api/login gets a stricter limit than everything else, since it's the one
endpoint an attacker could use to brute-force the (intentionally weak) demo
passwords.
"""
import os
import time
from collections import defaultdict, deque

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

# (max_requests, window_seconds) per path prefix; first match wins.
LIMITS = [
    ("/api/login", (5, 10)),
    ("/api/v1/auth/", (10, 60)),            # register, reset, forgot: slow down guessing and mail-bombing
    ("/api/v1/subscriptions/", (20, 60)),   # confirm / unsubscribe links
    ("/api/v1/subscriptions", (4, 60)),   # each sign-up sends an email: keep mail-bombing low
    ("/api/", (30, 10)),
]

_hits: dict[tuple[str, str], deque] = defaultdict(deque)
_MAX_KEYS = 10_000   # bound memory: one entry per (client, bucket)


def _client_ip(request: Request) -> str:
    """Behind a reverse proxy every request comes from the proxy's address. Set AGNIMARG_TRUST_PROXY=1 only when
    a proxy you control sets X-Forwarded-For (otherwise a client could fake the header to dodge the limit)."""
    if os.environ.get("AGNIMARG_TRUST_PROXY") == "1":
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            return fwd.split(",")[-1].strip()   # the address the proxy itself saw
    return request.client.host if request.client else "unknown"


def _bucket_for(path: str) -> tuple[str, int, int] | None:
    for prefix, (max_requests, window) in LIMITS:
        if path.startswith(prefix):
            return prefix, max_requests, window
    return None


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        bucket = _bucket_for(request.url.path)
        if bucket is None:
            return await call_next(request)

        prefix, max_requests, window = bucket
        client_ip = _client_ip(request)
        key = (client_ip, prefix)
        now = time.time()

        if len(_hits) > _MAX_KEYS:
            for k in [k for k, v in _hits.items() if not v or v[-1] < now - 60]:
                del _hits[k]
        timestamps = _hits[key]
        cutoff = now - window
        while timestamps and timestamps[0] < cutoff:
            timestamps.popleft()

        if len(timestamps) >= max_requests:
            return JSONResponse(
                status_code=429,
                content={"detail": f"Rate limit exceeded for {prefix} — max {max_requests} requests per {window}s."},
            )
        timestamps.append(now)
        return await call_next(request)
