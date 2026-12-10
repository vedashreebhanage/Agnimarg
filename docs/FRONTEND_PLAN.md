# Frontend plan (branch: frontend/ui-revamp)

Current state: vanilla HTML + Leaflet; pages map, history, reports, about, plus the legacy /demo/ page. Functional but unpolished.

## Rules
- Do not break /demo/ or existing /api routes. The backend contract is `backend/web_api.py` (/api/v1/*) and `backend/main.py`.
- Every map page shows the data-freshness banner and the known-limits text from MODEL.md.

## P0 - before submission
1. One consistent layout, typography and colour system; responsive/mobile view (site.css, common.js).
2. Clear loading, empty and error states (a 503 "not published yet" needs a helpful message).
3. Accessible legend and keyboard-friendly controls.
4. Demo flow: login -> run simulation -> cones and routes -> approve -> audit log, with seeded vs live data clearly labelled.

## P1 - new pages (need backend Phase B/C endpoints)
1. Forecast and patrol page: risk layer, ranked patrol list per district, CSV download, probability bands.
2. Evacuation page: pick a village, show threat zones, route to shelter, disclaimer text.
3. Field-report form with photo upload, confirm/reject of detections.

## P2 - polish
Dark mode, Hindi labels, offline app shell (service worker), canvas rendering for cells, Playwright smoke tests.

## Done when
Works at 360 px and 1440 px, no console errors, every API failure shows a human message, screenshots in the README.
