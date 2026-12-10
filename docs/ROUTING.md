# Routing at state scale: status and plan

**Built (Phase 4):** exposure analysis for any incident in a ready region: villages in the downwind cones, advice level, nearest safe shelter
candidate (straight-line). Road routing (`/api/v1/evacuation/route`) works on the Nainital road graph only.

**Not built yet:** a statewide road graph and the routing-engine benchmark. Honest reasons: it needs the Uttarakhand OSM extract (about 100 MB,
Geofabrik), a graph build, and Docker for Valhalla/OSRM/GraphHopper containers, none of which exist in this repo yet.

**Plan when you run it:** (1) download the OSM extract, (2) build graphs for NetworkX (current), Valhalla (`exclude_polygons`), GraphHopper (custom
model), (3) time 100 random village-to-shelter routes avoiding a cone, compare speed and route quality, (4) keep the engine that avoids per-request
polygons fastest. The state/district picker needs only `/api/v1/regions` and `/districts`, which exist.
