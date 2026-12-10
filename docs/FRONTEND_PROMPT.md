# Kickoff prompt: branch `frontend/ui-revamp`

Paste this into Claude Code after checking out the branch.

---

You are working on the AGNIMARG website (wildfire risk and evacuation support for Uttarakhand forest officials). Read `CLAUDE.md`, `docs/WEBSITE.md`, `docs/FRONTEND_PLAN.md` and `docs/PROJECT_AUDIT.md` before changing anything. Propose each change and wait for my "approved" before editing files.

Your scope is `frontend/` only. Do not edit `backend/` or `ml/` (another person owns them). The API contract is in `backend/web_api.py` (`/api/v1/*`) and `backend/main.py`. If you need a new endpoint, write the request down in `docs/FRONTEND_PLAN.md` instead of building it. Keep the legacy demo at `frontend/demo/` working.

Work in this order:

1. **Design system.** One shared stylesheet with consistent typography, colours, spacing, header and footer across the map, history, reports and about pages. Make it responsive down to 360 px.
2. **States.** Loading, empty and error states on every page. A 503 "not published yet" response must show a helpful message, not a blank map. Show the data-freshness banner and the known-limits text from `docs/MODEL.md`.
3. **Accessibility.** Keyboard-friendly controls, readable legend, sufficient contrast, labelled form fields.
4. **Demo flow.** Login, run simulation, cones and routes, approve dispatch, audit log, with seeded versus live data clearly labelled.
5. **New pages (mock data until the backend ships endpoints).** Forecast and patrol list with probability bands and CSV download. Evacuation page with village picker, threat zones, route to shelter and the precautionary disclaimer.
6. **Polish.** Map performance for many cells, dark mode, optional Hindi labels, and a short Playwright smoke test.

Rules: plain HTML, JavaScript and Leaflet unless I approve a build tool. No console errors. Never hard-code secrets. Add screenshots to the README when done. Commit in small steps with clear messages.
