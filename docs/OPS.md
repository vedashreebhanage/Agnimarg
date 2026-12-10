# Operations and security checklist (Phase 6)

## Before any real deployment (the app refuses to start in production if these are missing)
Set `AGNIMARG_ENV=production`, `DATABASE_URL`, `AGNIMARG_SIGNING_KEY`, `AGNIMARG_AUTH_SECRET`, and `AGNIMARG_USERS_FILE` (real users with scrypt hashes).
Put the API behind HTTPS (a reverse proxy such as Caddy, free automatic certificates). Set `AGNIMARG_TRUST_PROXY=1` only if that proxy sets X-Forwarded-For.

## What is in place
Security headers on every response, strict CSP on `/api/*`, 6 MB body cap, request ids, access log without query strings,
rate limits (login, sign-up), hash-chained audit log (`GET /api/audit-log/verify`), SSRF-safe webhooks, double opt-in email,
officer-approved alerts only, `GET /api/metrics` (exists only when `AGNIMARG_METRICS_TOKEN` is set).

## Backups (you run these; they read the database, they do not change it)
```
docker compose exec -T db pg_dump -U agnimarg -Fc agnimarg > agnimarg-backup.dump
```
Restore into an empty database: `docker compose exec -T db pg_restore -U agnimarg -d agnimarg --clean --if-exists < agnimarg-backup.dump`.
Do a restore drill on a scratch database before you rely on it. Keep backups off the same machine.

## Known gaps (honest list)
- Audit chain detects edits and deletions but not truncation of the newest entries; periodically copy `verify` output (entry count + last hash) elsewhere.
- Metrics are per-process counters; use one worker or scrape each.
- Tokens are bearer tokens (2 hours). Logout, disabling a user and role changes now revoke them server-side; the built-in demo users are not revocable except by logout.
- No automated vulnerability scan of the container image; CI runs pip-audit on the Python dependencies only.
- Rate limits are in memory (per process); put Redis-backed limits in front for multi-worker.
