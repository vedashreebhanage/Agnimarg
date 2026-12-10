# Field sensor data contract (optional hardware)

A sensor node (for example an ESP32 with a temperature/humidity sensor and a smoke sensor) talks to the backend over HTTPS. No hardware is
required to use AGNIMARG; this contract lets a hardware prototype plug in later without backend changes.

1. An official registers the device: `POST /api/v1/regions/uttarakhand/devices` with `{"id": "node-017", "name": "Ridge 4", "lat": 29.39, "lon": 79.45}`.
   The response has a one-time `key`. Flash it onto the device.
2. The device posts readings, at most one every 5 seconds (every 5 to 15 minutes is typical):
```
POST /api/v1/sensors/readings
X-Device-Id: node-017
X-Device-Key: dk_...
{"ts": 1786000000, "temp_c": 31.5, "humidity_pct": 22, "smoke_ppm": 40}
```
   `ts` is epoch seconds (not in the future, not older than a day). Send at least one of `temp_c`, `humidity_pct`, `smoke_ppm`.
3. Answer: `202 {"status": "stored", "fire_signal": false}`. A reading with `temp_c >= 60` or `smoke_ppm >= 300` returns `fire_signal: true` and
   creates a detection at the device location. It goes into the same review queue as satellite detections: an officer verifies it, nothing is
   broadcast automatically. The two thresholds are placeholders (`backend/sensors.py`); set them from real sensor tests.
4. `GET /api/v1/regions/uttarakhand/devices` (officials) shows each node's last reading and whether it is online (a reading in the last 30 minutes).
5. A lost or stolen device is disabled with `DELETE /api/v1/devices/node-017`.

Security: keys are stored hashed and compared in constant time; unknown ids and wrong keys get the same 401; readings are range-checked.
Use HTTPS only; a device on plain HTTP exposes its key to anyone on the network.
