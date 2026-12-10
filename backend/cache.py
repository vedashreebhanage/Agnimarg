"""Redis connection (Phase 0): used from Phase 2 for background jobs and shared rate limits.
Health only for now."""
import redis

import settings


def check() -> dict:
    url = settings.load().redis_url
    if not url:
        return {"status": "not_configured"}
    try:
        client = redis.Redis.from_url(url, socket_connect_timeout=2, socket_timeout=2)
        client.ping()
        return {"status": "ok"}
    except Exception as e:
        return {"status": "down", "error": type(e).__name__}
