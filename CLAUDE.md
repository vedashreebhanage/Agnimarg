# CLAUDE.md — AGNIMARG: read this first

AGNIMARG is a wildfire risk, incident-response and evacuation-support platform for Indian forests (pilot: Uttarakhand). Software only; a ground-sensor
pilot is optional and has a data contract ready (`docs/HARDWARE_CONTRACT.md`). Primary users: forest department staff and district administration;
citizens get free-channel alerts and advice. It is decision support, never a replacement for official orders, and every screen and API says so.

Team: Soham (backend, infrastructure, ML pipeline), Vedashree (data and the first ML model), a friend (ML fine-tuning, branch `ml/fine-tuning`),
and the frontend (a separate `web/` app, see `docs/FRONTEND_PLAN_V2.md`).

## 1. Where the project stands (updated 2026-12-11)

| Area | State |
|---|---|
| Data and model | Uttarakhand 1 km grid, VIIRS fire labels (2018-2026), ERA5-Land weather, terrain, land cover, roads, population. LightGBM (+ XGBoost, logistic, climatology and heuristic baselines), isotonic calibration. Version v20261205-1959: PR-AUC 0.028 (about 20x chance), 30% of fires in the day's top 5% of cells, 2024-2026 held out. |
| Known model limits | Strongest feature is "fires nearby in the last 7 days" (persistence). Calibrated on one quiet season. Trained on ERA5 but live use has no forecast-weather source chosen yet. Labels are satellite detections only. Not yet wired into evacuation routing. |
| Backend (done, tested) | FastAPI service: signed threat payloads, per-simulation approval, hash-chained audit log, PostGIS schema + Alembic migrations 0001-0006 (accounts added), region registry (state > district), incident engine (cluster, verify, lifecycle), 7-day fire-weather danger, exposure analysis (villages in downwind cones, nearest safe shelter), officer-approved alerts (CAP 1.2, email, signed webhooks, Telegram, Atom), daily bulletin, burning advice, field reports with photos, sensor device contract, security headers, rate limits, metrics. |
| Tests | 311 pass, 16 skipped locally; GitHub CI has web, ML, Docker and dependency-audit jobs, including real-PostGIS tests. |
| Not done | Real-data ablation and calibration comparison; forecast-weather choice and train/serve parity; statewide road graph and routing-engine benchmark (road routing is Nainital only); web push, PDF bulletins, trek advisory; OIDC login; the new frontend. (Accounts are built: register, confirm, reset, logout, lockout, admin user management, citizen reports.) Full list: `docs/BACKEND_ROADMAP.md` (status table). |
| Data location | Raw data and trained models are NOT in git. The model is rebuilt on Google Colab with `notebooks/colab_full_pipeline.ipynb` (see `docs/COLAB.md`). |

## 2. Architecture in one page

- `backend/` FastAPI app (`main.py` prototype routes, `web_api.py`, `incidents_api.py`, `notify_api.py`, `sensors_api.py` under `/api/v1`). Storage goes
  through `store.py`: SQLite files for the local demo, PostgreSQL/PostGIS when `DATABASE_URL` is set. Tables: `models.py`; PostGIS-only spatial tables live in `migrations/`.
- `ml/` model pipeline (labels, features, table, train, ablation, calibration). `imagery/` grid, terrain, districts. `integration/` publishes model output and map files for the web layer.
- `frontend/` is the old Leaflet prototype served at `/`; the new app is built separately in `web/` and talks to `/api/v1`.
- `config/` one YAML per region plus `regions.yaml` (registry). Adding a state = one config file + one registry entry + loading its data.
- `docs/` API.md, DEVELOPMENT.md, OPS.md, ROUTING.md, COLAB.md, MODEL.md, BACKEND_ROADMAP.md, HARDWARE_CONTRACT.md, research/.

Run it (details in `docs/DEVELOPMENT.md`): `docker compose up --build`, then `python -m alembic upgrade head`, then `python scripts/load_to_postgis.py uttarakhand`; tests: `pytest tests -q`.
API on http://127.0.0.1:8742 (db 5433, redis 6380). Demo logins exist only without `AGNIMARG_USERS_FILE`; production refuses to start with demo secrets.

## 3. Decisions already taken
- Free tier only for now: web push, Telegram, email, RSS/Atom, webhooks, CAP feed. No SMS, IVR or WhatsApp Business (they need registered senders).
- PostgreSQL + PostGIS for data; Redis for cache; Docker Compose (Kubernetes only if real load appears); heavy imagery work runs as batch jobs on Colab, not in the API.
- Alerts reach the public only after an official approves them. Satellite detections stay hidden from citizens until an officer verifies the incident.
- Crop and built-up burning are filtered from incidents; labels exclude them too.
- Trees (LightGBM) for tabular risk; neural networks only for imagery or space-time grids, and only if they beat LightGBM on held-out years.
- Do NOT build a "will I burn today" style feature for villagers. Advice must be useful and calm (burning advice, bulletins, alerts approved by officials).

## 4. Rules (keep these)

Honesty
- Never present synthetic data as real: SAMPLE banners, `risk_source`, `live` flags and warnings must stay visible in the UI and API.
- State what is unverified. Shelters are candidates until verified. The threat cones are a wind-and-risk wedge, not a fire-spread simulation.
- Never guess a source's contents; say so if it cannot be read.

ML
- Split by region AND year, never randomly. Test seasons are scored once and never used to choose anything. Report calibration (reliability, Brier, ECE) next to PR-AUC.
- Check for leakage, contamination, class imbalance, wrong metrics, unrecorded seeds and library versions. Fix and record seeds.
- Never train on satellite hotspots alone as ground truth; mask crop and industrial burning.
- A new model ships only if it beats the current one on held-out years with confidence ranges.

Data and secrets
- Data files, model weights and keys never go into git; record data in `data/manifest.csv` with URL, licence, date and SHA-256, and attribution text in `data/LICENCES.md`.
- Keys (FIRMS MAP_KEY, Copernicus CDS key, SMTP, Telegram) live in a git-ignored `.env` or Colab Secrets. Never ask for them in chat. Never create accounts for a person.
- Downloaded files are untrusted: never execute anything that came from a download. Verify checksums.

Security
- Parameterised SQL only. Webhooks: https, public addresses only, never follow redirects. Never log tokens or query strings. Keep the audit log append-only.

Git and process
- Branches: `main` stays working; backend work on `backend/soham`; ML fine-tuning on `ml/fine-tuning`; frontend on its own branch. Open a pull request for anything large once the team agrees; at minimum all tests must pass first.
- Commit under your own name and email. No `Co-Authored-By: Claude` trailer, no Claude session link, no "Generated with Claude Code" line in commits or PR text.
- Never force-push, rewrite shared history, or delete branches without the team's explicit say-so.
- Ask before irreversible or outward-facing actions (publishing, deleting, spending money, changing someone else's files). For routine work, just do it and say what changed.
- Define jargon the first time it appears; the team includes beginners at large ML pipelines.

## 5. Working style
- Before delivering: re-verify numbers, code and citations; list what you are least sure about; run the tests.
- Be direct. Challenge weak ideas, including the team's. Prefer small, verified steps over big unchecked ones.
- When a result looks too good, assume a leak until shown otherwise.

## 6. Open decisions (ask the team; do not decide)
1. Second region after Uttarakhand (candidates in `config/regions.yaml`).
2. Forecast-weather source for the live map (Open-Meteo is the candidate; must be backtested against the ERA5-trained features).
3. Whether to request the Forest Survey of India fuel-load raster.
4. Wording of the evacuation disclaimer and threat-zone spread rates.
5. Login provider (OIDC) once the new frontend exists.
