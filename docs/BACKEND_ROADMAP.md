# AGNIMARG backend roadmap v2 (draft for approval, 2026-12-10)

Goal: turn the prototype into a live, multi-state wildfire early-warning backend that an Indian forest range officer, a district administration and a villager can all use. Software only; hardware enters as a data contract (Phase 7).

## 0. What exists vs. the gap
Exists: trained LightGBM risk model (Uttarakhand backtest), SQLite/JSON storage, Nainital-only routing, demo auth, risk.json publish job (backtest).
The gap that matters most: the website never shows a live prediction. The model is scored on historical days. A live day needs (a) forecast weather, (b) rolling history features, (c) recent fires, (d) a daily job, (e) alerts that reach people. Phase 2 closes this.

## 1. Decisions (taken from the discussion)
| Topic | Decision |
|---|---|
| Storage | PostgreSQL + PostGIS (Phase 1). SQLite and JSON files retired for application data. Parquet stays for ML training tables |
| Routing | State-scale routing engine. Candidates: Valhalla (per-request `exclude_polygons`), GraphHopper (custom model + block areas), pgRouting (full SQL control, no extra service). Choose by a benchmark in Phase 4 |
| Region model | `regions` -> `districts` -> `forest divisions` -> `ranges` -> `beats`. User picks state, then district/range. One config + one OSM extract per state |
| Deep learning | Google Colab (T4, high RAM) for imagery models only. Artifacts exported to object storage with a metadata file. Laptop runs inference of tree models |
| Frontend | React + MapLibre later; backend exposes versioned OpenAPI, vector tiles and GeoJSON now |
| Cost | Everything on free tiers or open data; SMS/IVR/WhatsApp Business deferred |
| Auth | Real OIDC (Keycloak or similar) after the frontend exists (Phase 6). Demo auth until then |
| Containers | Docker Compose now. Kubernetes only if real multi-user load appears |

## 2. Calibration, in plain words
A model outputs a score. Calibration turns it into a trustworthy probability: "10% means about 1 in 10 such days has a fire". Isotonic regression is a flexible step-shaped curve learned from one calibration season. Weakness found in our model: one quiet season (2023), so probabilities run low in busy years and cap at 10.7%.
Plan: compare (a) isotonic on several seasons (rolling origin, already coded in `ml/ablation.py`), (b) Platt / beta calibration (smooth, few parameters, stable with little data), (c) per-season base-rate rescaling using the recent observed fire rate, (d) conformal intervals to show a range. Pick by Brier score, ECE and reliability on held-out years.

## 3. Prior art and data to incorporate (licences NOT yet checked; verify each before use)
| Source | Use for us |
|---|---|
| FSI Forest Fire Alert System (MODIS and SNPP-VIIRS alerts to state nodal officers, SMS in 30-60 min, does not separate crop/waste burning) | The incumbent. Our edge: probability before ignition, mask non-forest burning, evacuation routes, village-level alerts. Cross-check our detections against theirs |
| NASA FIRMS archive (in your folder: about 13.7M India detections, 2016-2026) | Labels, history, live NRT with a MAP_KEY |
| SeasFire Cube, WildfireSpreadTS, Next Day Wildfire Spread, TS-SatFire | Pretraining and benchmarking ideas for imagery and spread models. Mostly US/global: transfer to India must be tested, not assumed |
| Cell2Fire (open-source fire growth simulator) | Physics baseline for spread zones. Its fuel models come from Canada, so Indian forest fuels (chir pine needle litter in Uttarakhand) need mapping: open problem |
| Global Fire Atlas, ESA WorldCover, Copernicus DEM, WorldPop, ERA5-Land, IMD gridded | Already in the manifest |
| Open-Meteo forecast API (free tier non-commercial, under 10,000 calls/day, CC BY 4.0) | Candidate forecast weather source. Must be backtested against ERA5-trained features before trust |
| NDMA SACHET (CAP-based, cell broadcast via the four big operators) | Output format target: generate CAP 1.2 alerts. No public API found: access goes through NDMA/SDMA/C-DOT |

## 4. Features (revised 2026-12-10: free tier only, no SMS)

Rule: everything runs on free tiers or open data. SMS, IVR and the WhatsApp Business API are deferred because they need paid, registered senders (TRAI DLT in India). Reconsider only if an authority sponsors it.

### What competing systems offer (and what we copy or beat)
| System | Strength | Our answer |
|---|---|---|
| Watch Duty (US) | One page per fire with perimeter, status, evacuation zones, shelters; human-verified updates; push alerts; wind and air quality | Incident pages for India with the same ingredients, plus an early-danger layer they do not have |
| EFFIS (EU) | Fire danger forecast several days ahead, burnt-area maps, damage assessment, yearly statistics | 7-day danger forecast, post-fire burnt area from Sentinel-2, season statistics by district |
| FSI Forest Fire Alert (India) | Satellite alerts to state nodal officers, SMS | Add probability before ignition, filter crop/industrial burning, village exposure and evacuation routes, verification workflow |

### Features, by what they give the user (not "will I burn today?")
A. Danger forecast (core)
1. 7-day fire danger rating per district and range (weather-based index), plus next-day ML probability per 1 km cell with a plain-language band: Low, Moderate, High, Extreme.
2. Daily Fire Danger Bulletin: auto-generated page and PDF per district and range, with the patrol list. Works as a static, low-bandwidth page.

B. Live incidents (Watch Duty style)
3. Each verified fire cluster becomes an Incident: timeline, confidence, sensors that saw it, wind-driven threat zone for 1, 3 and 6 hours, forest type, nearby villages, roads and shelters, official notes.
4. Verification and de-noising: drop crop, brick-kiln and industrial burning; merge duplicate detections; field report confirms or rejects.
5. Exposure summary: population, villages, roads, schools and hospitals inside the threat zone.

C. Evacuation support (decision support for officials)
6. Routes from any village in the covered state to verified shelters, avoiding threat zones, by foot, two-wheeler or vehicle, with a second alternative route.

D. Useful every day, not only in emergencies (this is what makes people open the app)
7. "Safe to burn today?" advisory for farmers and village residents: a burn-risk rating for their location and tomorrow, with a plain "do not burn" warning when danger is high (most Indian forest fires start from human activity; the exact share still needs a primary source).
8. Trek and tourism advisory: danger rating and smoke outlook for parks and trails.
9. Smoke and air-quality outlook downwind of active fires (Open-Meteo air-quality API, free non-commercial).
10. Report smoke or fire with a photo; reporters see their report verified.

E. Alerts without SMS (free channels)
11. Web push notifications, Telegram bot, email, RSS/Atom feed, webhooks for officials' systems.
12. CAP 1.2 alert feed (the standard NDMA SACHET uses) generated and ready for an authority to forward. Authority approval step kept.

F. Officers and analysts
13. Fire lifecycle tracking: detected, verified, assigned, responded, closed; response-time reports.
14. Resource pre-positioning suggestion for tomorrow (where to place watchers, tankers).
15. Post-fire burnt-area map and damage draft (Sentinel-2 dNBR, free), repeat-fire zones, season statistics and year comparison.
16. Open data: GeoJSON, KML, CSV, vector tiles, OpenAPI.

G. Trust
17. Model transparency page: reliability chart, known limits, data freshness, backtest results. The forecast is always labelled as such.

## 5. Phases and tests (each phase ends with a gate: all tests green + written results)
| # | Phase | Main deliverables | Tests at the gate |
|---|---|---|---|
| 0 | Foundation | Dockerfile, docker-compose (api, postgis, redis, worker), Alembic migrations, CI with Postgres service, config via env | `docker compose up` smoke test; migrations up and down; the existing 184 tests pass in CI |
| 1 | PostGIS data layer | Schema for regions/ranges/cells/detections/risk runs/events/reports/users/audit; loaders from current JSON/parquet; spatial indexes; region registry (state -> district -> range) | Row counts and checksums equal the source; spatial queries equal geopandas results; constraints reject bad data; p95 bbox query under 200 ms on full Uttarakhand |
| 2 | Live danger forecast and incidents | Forecast weather ingest, FIRMS NRT ingest, live feature builder sharing code with training, daily job, 7-day danger rating, incident engine (clusters, verification, threat zones), model registry, staleness flags | Train/serve parity (rebuilt historical day equals the training row); backtest on archived forecasts; job-failure injection shows a banner; same inputs give the same map |
| 3 | Model upgrades | Calibration comparison, ignition-only ablation, multi-day horizon, uncertainty, Colab imagery models (burn scar, fuel proxies), spread baseline | Held-out year and region; spatial-block CV; leakage tests; a new model ships only if it beats the current one on PR-AUC and ECE with confidence ranges |
| 4 | State-scale routing | Per-state graphs, chosen engine, verified shelter registry, vehicle profiles (foot, bike, car, bus), threat-zone avoidance | 200 random origin-destination pairs avoid blocked zones when an alternative exists; golden-route tests; latency p95 budget; disconnected-graph handling |
| 5 | Notifications and workflows | Web push, Telegram bot, email, RSS and webhooks, CAP 1.2 feed, bulletins (HTML/PDF), burn-advisory and trek-advisory endpoints, event lifecycle, post-fire burnt-area, exports | Replay a historical fire end to end: detection to notification within a set time; idempotency; alert-fatigue limits; bulletins render for every district; CAP feed validates against the CAP 1.2 schema |
| 6 | Security and ops | OIDC auth after the frontend, role + jurisdiction rules, replay protection, key rotation, hash-chained audit, Redis rate limits, backups, monitoring, load test, DPDP Act 2023 handling of phone numbers | Authorisation matrix tests; API fuzzing from the OpenAPI spec; load test; backup restore drill; dependency and secret scans |
| 7 | Hardware contract (optional) | MQTT/HTTP device ingest, device registry, sensor simulator, corroboration with satellite detections | Simulator replay; malformed and spoofed message rejection; delivery-delay handling |

Order: 0 -> 1 -> 2 -> 3 and 4 in parallel -> 5 -> 6 (waits for the frontend) -> 7.

### Status at 2026-12-10 (what is built and tested versus what is still open)

| Phase | Built and tested here | Still open (not done) |
|---|---|---|
| 0 | Docker files, compose, Alembic, health, CI jobs | Image build and `docker compose up` not run on this laptop (Docker Desktop was off); you run them |
| 1 | PostGIS schema (0002), SQL-backed audit/reports/simulations, registry, loader, spatial queries; PostGIS gate tests | Gate tests run only in CI or when you set `AGNIMARG_TEST_DATABASE_URL`; the full-state p95 timing needs the real tables |
| 2 | Incident engine, FIRMS NRT parser, 7-day weather danger index, incident API (migration 0003) | Live feature builder sharing code with training, train/serve parity, daily job and model registry (needs the real tables and a forecast-weather choice) |
| 3 | Calibration toolkit with tests, risk bands, Colab notebook | Nothing run on real data: ablation, calibration comparison, multi-day horizon, imagery models, spread baseline |
| 4 | Exposure analysis (cones, villages, advice, nearest safe shelter) | Statewide road graph, engine benchmark, vehicle profiles, verified shelter registry (docs/ROUTING.md) |
| 5 | CAP 1.2, email/webhook/Telegram, double opt-in, SSRF guard, Atom feed, bulletin, burning advice (migration 0004) | Web push, PDF bulletins, trek advisory, post-fire burnt-area report, exports; no real SMTP/Telegram send was tried |
| 6 | Headers, body cap, request ids, metrics, audit verify, production guards, pip-audit job | OIDC login (after the frontend), jurisdiction rules, key rotation, Redis rate limits, load test, backup restore drill |
| 7 | Device registry and ingest, fire-signal rule, review queue (migration 0005) | MQTT, simulator, corroboration with satellite detections |

## 6. Open questions for the team
1. Which states after Uttarakhand, and in what order?
2. Who can provide verified shelter lists and range/beat boundaries (Forest Department, SDMA)?
3. Which free channels will officers actually use: Telegram, email or web push? (SMS, IVR and WhatsApp Business are deferred, they need paid registered senders.)
4. Choose the forecast weather source after the Phase 2 backtest.
5. Licences: confirm each source in section 3 before publishing anything.
