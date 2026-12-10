# Development setup (Phase 0)

Everything is free and open source. Passwords here are for your own computer only.

## 1. Start the stack (Docker Desktop must be running)
```
copy .env.example .env
docker compose up --build
```
- API and website: http://127.0.0.1:8742/  (health: /api/health shows database and redis status)
- PostGIS on 127.0.0.1:5433, Redis on 127.0.0.1:6380 (different from the defaults so they do not clash with services you already run)

## 2. Create the database tables (you run this, Claude does not touch databases)
```
pip install -r requirements.txt
set DATABASE_URL=postgresql+psycopg://agnimarg:agnimarg-local-only@localhost:5433/agnimarg
alembic upgrade head
```
To see the SQL first without running it: `alembic upgrade head --sql`. To undo: `alembic downgrade base`.

## 3. Tests
- Everything that needs no database: `pytest tests -q`
- Migration against a disposable PostGIS database (the compose one is fine): set `AGNIMARG_TEST_DATABASE_URL` to its URL, then `pytest tests/test_phase0_postgres.py -v`. It creates and drops `app_meta`. Never point it at a database with data you care about.
- CI runs three jobs: web tests plus the migration test on a throwaway Postgres, ML tests with the pinned ML libraries, and a Docker build.

## Phase 0 gate (done when)
1. `docker compose up --build` starts db, redis, api; `/api/health` shows `database.status: ok` with a PostGIS version.
2. `alembic upgrade head`, `downgrade base`, `upgrade head` all succeed.
3. All tests pass locally and in CI.
