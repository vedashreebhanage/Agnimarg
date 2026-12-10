# Backend + ML plan (branch: backend/ml-tuning)

Base: vedashreebhanage/Agnimarg main as of 2026-12-10. Evidence: PROJECT_AUDIT.md, docs/MODEL.md section 8 in that repo.

## P0 - before submission (must work on a fresh clone)
1. Ship small demo files (`data/web/uttarakhand/` JSON only, no rasters) so the site does not return 503 on a clean clone.
2. Freeze the demo path: Nainital prototype at /demo/ plus a 3-command run guide in the README.
3. Authenticate /api/simulate, /api/tamper-demo and /api/audit-log; bind dispatch approval to a simulation id; keep last-simulation state per user, not global.
4. Refuse to start with the default signing key / auth secret when AGNIMARG_ENV=production.

## P1 - model quality
1. Ablation: retrain without "fires within 2 km in the last 7 days" to measure true ignition skill; add a new-ignition-only label.
2. Calibrate on several seasons (rolling origin) instead of 2023 only; compare ECE.
3. Feature work: monotone constraints (temperature up, humidity down), fuel proxy (NDVI), days since rain, wind interactions.
4. Spatial block CV (about 10 km blocks) in addition to the Garhwal/Kumaon test.
5. Test on forecast weather to measure the train/serve gap.
6. Show probability bands on the map, not a single number.

## P2 - integration
1. Daily batch job: model -> risk grid -> publish_web.
2. Feed ML risk (not the FWI heuristic) into threat cones; keep the heuristic as a labelled fallback.
3. Derive spread rates from Global Fire Atlas speeds and Sentinel-2 burn scars.
4. State-wide OSM graph, shelter list, evacuation endpoint for any village.
5. Live FIRMS ingest with a staleness banner.

## P3 - hardening
PostGIS, real user table with argon2 hashing, shared rate limiter, CI with geo libraries so the 8 skipped tests run.

## Done when
All tests green including ML tests; ablation and multi-season calibration written up in MODEL.md; one end-to-end run forecast -> cones -> route.

## Status (2026-12-10)
Done and tested (184 tests): P0 all four items; per-simulation approval; audit-log lock; production guard; sample data fallback;
ablation + rolling-origin calibration tool (`ml/ablation.py`, tested on made-up tables, NOT yet run on the real tables);
risk publish job (`integration/publish_risk.py`, backtest only); ML risk in threat cones with heuristic fallback (`backend/risk_grid.py`);
forecast, patrol and evacuation endpoints (docs/API.md); salted scrypt passwords and `AGNIMARG_USERS_FILE`; proxy-aware rate limiter.

Needs the real data (cannot be done without it): run `python -m ml.ablation`, read results, update MODEL.md.
Open decisions: forecast weather source (blocks a live map), threat-zone spread rates, state-wide road graph and verified shelter list, PostGIS, shared rate limiter (Redis).
