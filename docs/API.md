# Backend API reference (for the frontend)

Base: `http://127.0.0.1:8000`. Send the login token as `Authorization: Bearer <token>`.
Roles: `authority`, `official`, `field_staff`, `citizen`, `viewer`. Demo logins are in the README.
Every response that can be stale, sample or a backtest carries a `warnings` list: show it.

## Website data (public)
| Route | Returns |
|---|---|
| `GET /api/v1/meta` | data dates, `warnings` (sample data, stale, not live) |
| `GET /api/v1/layers/{districts,cells,detections,villages}` | map layers (GeoJSON / JSON) |
| `GET /api/v1/history?district=` | fire counts by season and district |
| `GET /api/v1/forecast?district=` | risk map: `[cell_id, district index, lon, lat, probability]`, `live`, `source`, `limits`, `warnings` |
| `GET /api/v1/patrol?district=&top=20` | ranked patrol list: `rank, cell_id, district, lon, lat, probability` (top 1-500) |

`/forecast` and `/patrol` show `"live": false` and a warning until a forecast-weather source exists: it is a backtest. Print `limits` on the page.

## Login and reports
`POST /api/login` {username, password} -> {token, username, role}. Reports: `GET/POST /api/v1/reports`, `POST /api/v1/reports/{id}/review`, `GET /api/v1/reports/{id}/photo` (unchanged).

## Simulation and evacuation (Nainital pilot)
| Route | Notes |
|---|---|
| `POST /api/simulate?mode=scenario\|live` | returns `simulation_id`, `risk_score`, `risk_source` (`heuristic` or `ml_percentile`), `ml_risk`, cones, routes. Open locally; login required in production |
| `POST /api/tamper-demo?simulation_id=` | proves a changed payload is rejected |
| `POST /api/dispatch/approve?simulation_id=` | authority only; `simulation_id` required; 404 unknown, 410 older than 30 min, 409 already approved |
| `GET /api/audit-log` | authority only |
| `POST /api/v1/evacuation/route` {lat, lon, simulation_id?} | login required. Best candidate shelter by drive time, avoiding the simulation's threat zones. Fields: `shelter, route{path_latlon, eta_min}, threat_zones_applied, warnings, disclaimer`. 422 outside the covered area. Always show `disclaimer` |

## Errors
`401` sign in, `403` wrong role, `404` unknown id, `410` expired, `409` already done, `422` bad input, `429` rate limited, `503` data not published.
