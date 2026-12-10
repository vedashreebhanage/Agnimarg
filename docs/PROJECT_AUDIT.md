# AGNIMARG — Project Audit (2026-12-10)

Scope: local folder, `sohampatki31-off` GitHub, `vedashreebhanage/Agnimarg` (teammate), `SlothDevelopers/agniMarg` (org).
Everything below was read or run; "[inference]" marks judgement.

## 1. Where the code actually lives (the key finding)

| Repo / branch | State | Last push |
|---|---|---|
| `SlothDevelopers/agniMarg` `main` (= your local folder) | Sept 2026 prototype only: heuristic risk, Dijkstra routing, auth, audit, Leaflet demo. **No ML.** 54 tests, all pass. | 2026-11-17 |
| `SlothDevelopers/agniMarg` `vedashree` | Teammate's early ML work (Nov 16-17): grid, labels, features, table builder. No training, no website. | 2026-11-17 |
| `vedashreebhanage/Agnimarg` `main` | **Canonical, far ahead.** Everything above plus training (`ml/train.py`), baselines, metrics, trained model v20261205-1959, results in `docs/MODEL.md`, website Phase A (fire map, history, field reports). 68 tests pass, 8 skip (need geo libs). | 2026-12-09 |
| `sohampatki31-off/agnimarg` | Old July upload; superseded. | 2026-07-21 |

Her `CLAUDE.md` says the project moved out of SlothDevelopers on 2026-11-20 and "never push to the old SlothDevelopers repo". Your plan to continue in SlothDevelopers contradicts that. See open decision below.

## 2. What is done vs not

| Area | Done | Not done |
|---|---|---|
| INTAKE | OSM graph for Nainital, Open-Meteo, optional FIRMS key, distance clustering. Teammate: Uttarakhand 1 km grid, VIIRS labels, ERA5-Land, DEM, land cover | Live FIRMS feed in the website (detections stop 2026-06-28), forecast-weather source, fuel data |
| SENTINEL | HMAC-signed threat cones. Teammate: LightGBM + isotonic calibration, 6 models compared | Daily batch job writing a risk grid, forecast-weather test, threat-zone spread rates (not derived), ML never wired into the cones |
| EXODUS | Dijkstra with cone re-costing, signature check | Only one village/shelter pair, Nainital only; no state-wide graph or shelter list |
| INTERFACE | Prototype dashboard; teammate's map/history/reports pages | Forecast & patrol page (Phase B), evacuation page (Phase C), polish |
| Security | HMAC, token auth, role gate, rate limit, audit log | See section 4 |

## 3. ML model: honest assessment

Model v20261205-1959, Uttarakhand, 1 km x 1 day forest cells, test 2024-2026.

| Model | PR-AUC | Fires in top 5% of cells |
|---|---|---|
| Climatology | 0.004 | 14% |
| Prototype heuristic | 0.004 | 4% |
| Logistic | 0.019 | 22% |
| LightGBM | 0.028 | 30% |
| XGBoost | 0.028 | 30% |

Good: split by year and by division, leakage tests, fixed seed, pinned versions, calibration reported, results beat three baselines in each test year, and the write-up states its own limits. This is a rigorous setup for a student project.

Weak points a reviewer can attack:
1. **Absolute skill is low.** PR-AUC 0.028 is about 20x chance (base rate 1 in 770) but 70% of fires fall outside the top 5%. Fine for ordering patrols; not for "where will it burn".
2. **Top feature is "fires within 2 km in the previous 7 days".** [inference] The model largely learns fire persistence, not ignition. That inflates apparent ignition skill. Needed: an ablation without past-fire features, and a "new-ignition-only" label.
3. **Calibration fitted on one quiet season (2023).** Max predicted probability is 10.7%; low by up to a third in busy years. Fix: calibrate on several seasons or use rolling-origin calibration.
4. **Train/serve mismatch.** Trained on ERA5-Land (reanalysis, ~5 days late) but live use needs forecast weather. No source chosen, never tested. This blocks a real live map.
5. **Labels are satellite detections**, so small, cloud-covered and canopy fires are missing; no ground truth beyond 6 Sentinel-2 burn scars.
6. **Model weights and data are not in git** and are not on this PC (only the four FIRMS zips). Nobody but the teammate's machine can reproduce or demo the model. Risk for submission.
7. **ML never reaches EXODUS.** Cones still come from the heuristic. The pipeline Risk -> Exposure -> Evacuation the docs promise is not connected.

## 4. Backend defects found in the prototype

| # | Issue | Where | Severity |
|---|---|---|---|
| 1 | `/api/audit-log` is public, anyone can read actor names and events | `backend/main.py:217` | Medium |
| 2 | `/api/simulate` and `/api/tamper-demo` are unauthenticated and mutate the global `_LAST_SIM`; any visitor can overwrite what an authority approves | `main.py:129,177`, `_LAST_SIM` | High |
| 3 | Approval is not bound to a specific simulation id, so an authority can approve a result they never saw | `main.py:198` | Medium |
| 4 | Passwords are unsalted SHA-256 with public demo credentials in code | `backend/auth.py:27-35` | Low for demo, blocker for hosting |
| 5 | Signing key and auth secret fall back to public defaults (warned, not blocked) | `sentinel.py:21`, `auth.py:21` | Blocker for hosting |
| 6 | Rate limiter is in-memory, per-IP, `pop(0)` loop, resets on restart, wrong behind a proxy | `backend/ratelimit.py` | Low |
| 7 | `/api/state` ships every road edge each call (2.3 MB graph); recost copies the graph on every simulate | `main.py:102`, `exodus.py:61` | Perf |
| 8 | `dataset/*.csv` are Git LFS pointers, real data is untracked zips | repo root | Housekeeping |
| 9 | 2.3 MB `road_graph.json` plus log files committed or lying in repo root | repo root | Housekeeping |

Teammate repo adds: website needs a manual `integration.publish_web` run and gitignored `data/web/`, otherwise every layer returns 503. A fresh clone shows an empty site.

## 5. Quality grade (my read)

| Dimension | Grade | Why |
|---|---|---|
| Problem framing / docs | A- | Research, problem statement, honest limits |
| ML methodology | B+ | Careful splits and leakage control; weak ablations, one-season calibration |
| ML result | C+ | Real but modest lift |
| Backend engineering | B | Tested, clear modules; global state and open endpoints |
| Integration | D | ML, routing and website are separate islands |
| Frontend | C- | Vanilla Leaflet pages, functional, not polished |
| Reproducibility for a reviewer | C | Data and weights outside git |

## 6. Decisions needed from you

1. Which repo is the base for the new branches (see the question in chat).
2. Who tells the teammate. Her CLAUDE.md forbids pushing to SlothDevelopers.
3. Submission demo: run the Nainital prototype demo (works offline, 54 tests green) and present the Uttarakhand ML results from `docs/MODEL.md` as slides, rather than depend on her machine's data.
