"""7-day fire weather danger (Phase 2), the same kind of product as EFFIS's danger forecast, built from free
Open-Meteo daily forecasts. This is a transparent weather index, NOT the ML model: it says how fire-prone the weather is,
not where a fire will start. Higher temperature, lower humidity, stronger wind and more dry days all raise it.

Score 0-100 = 35*T + 30*H + 20*W + 15*D, each term scaled 0..1:
  T: daily max temperature 15 C -> 0, 40 C -> 1      H: daily minimum humidity 80 % -> 0, 15 % -> 1
  W: daily max wind 5 km/h -> 0, 40 km/h -> 1         D: consecutive days with under 1 mm rain, 0 -> 0, 10+ -> 1
Classes: <25 low, <45 moderate, <65 high, <80 very high, else extreme. The weights are a transparent starting point
for review by forest officers; they are not fitted to data (that is Phase 3)."""
from __future__ import annotations

import requests

URL = "https://api.open-meteo.com/v1/forecast"
CLASSES = [(25, "low"), (45, "moderate"), (65, "high"), (80, "very high"), (101, "extreme")]


def _scale(x, lo, hi):
    return max(0.0, min(1.0, (x - lo) / (hi - lo)))


def score(tmax: float, rh_min: float, wind_max: float, dry_days: int) -> float:
    return round(35 * _scale(tmax, 15, 40) + 30 * _scale(80 - rh_min, 0, 65)
                 + 20 * _scale(wind_max, 5, 40) + 15 * _scale(dry_days, 0, 10), 1)


def classify(s: float) -> str:
    return next(name for limit, name in CLASSES if s < limit)


def parse_daily(payload: dict) -> list[dict]:
    """Open-Meteo daily block -> [{date, tmax_c, rh_min_pct, wind_max_kmh, rain_mm, dry_days, score, class}]."""
    d = payload["daily"]
    out, dry = [], 0
    for i, day in enumerate(d["time"]):
        rain = d["precipitation_sum"][i] or 0.0
        dry = dry + 1 if rain < 1 else 0
        tmax, rh, wind = d["temperature_2m_max"][i], d["relative_humidity_2m_min"][i], d["wind_speed_10m_max"][i]
        if None in (tmax, rh, wind):
            continue
        s = score(tmax, rh, wind, dry)
        out.append({"date": day, "tmax_c": tmax, "rh_min_pct": rh, "wind_max_kmh": wind, "rain_mm": rain,
                    "dry_days": dry, "score": s, "class": classify(s)})
    return out


def fetch(lat: float, lon: float, days: int = 7, past_days: int = 3) -> list[dict]:
    """past_days lets 'days without rain' count recent history. Raises requests.RequestException on failure."""
    r = requests.get(URL, params={
        "latitude": lat, "longitude": lon, "forecast_days": days, "past_days": past_days, "timezone": "Asia/Kolkata",
        "daily": "temperature_2m_max,relative_humidity_2m_min,wind_speed_10m_max,precipitation_sum"}, timeout=10)
    r.raise_for_status()
    return parse_daily(r.json())
