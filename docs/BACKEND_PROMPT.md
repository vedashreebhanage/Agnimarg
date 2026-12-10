# Kickoff prompt: branch `backend/ml-tuning`

Paste this into Claude Code after checking out the branch.

---

You are working on AGNIMARG, a wildfire risk and evacuation-routing platform for Uttarakhand. Read `CLAUDE.md`, `docs/MODEL.md`, `docs/PROJECT_AUDIT.md` and `docs/BACKEND_PLAN.md` fully before changing anything. Propose each change and wait for my "approved" before editing files.

Your scope is the backend and the ML model only. Do not touch `frontend/` (another person owns it) and do not break the existing `/api` and `/api/v1` routes or the 68 passing tests.

Work in this order:

1. **Fresh-clone safety (P0).** Make the site work after a clean clone: small demo files for `data/web/uttarakhand/`, a 3-command run guide, and a clear message when published data is missing.
2. **Security fixes (P0).** Require authentication on `/api/simulate`, `/api/tamper-demo` and `/api/audit-log`. Bind dispatch approval to a simulation id. Replace the global `_LAST_SIM` with per-simulation storage. Refuse to start in production with the default signing key or auth secret. Add a regression test for each fix.
3. **Model ablation (P1).** Retrain without the feature "fires within about 2 km in the previous 7 days" and report PR-AUC, top-5% capture and calibration beside the current model. Add a new-ignition-only label variant. Record results in `docs/MODEL.md`.
4. **Calibration (P1).** Calibrate on several seasons with rolling origin instead of 2023 only, and compare ECE and the reliability curve.
5. **Further model checks (P1).** Monotone constraints, a fuel proxy, spatial block cross-validation, and a test on forecast weather to measure the train/serve gap.
6. **Integration (P2).** Feed the ML risk into the threat cones with the heuristic as a labelled fallback. Add the daily batch job that writes the risk grid and runs `publish_web`.

Rules: fixed seeds and pinned versions, no data leakage (check spatial and temporal splits), never commit data or model files, never commit secrets, define jargon when first used, and label anything you are unsure about. Commit in small steps with clear messages.
