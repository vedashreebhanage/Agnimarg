"""Risk map: publish job, lookup rules, forecast/patrol endpoints, and ML risk in the threat cones."""
import json
import os
import sys
from datetime import date, timedelta

import pytest

np = pytest.importorskip("numpy")
pd = pytest.importorskip("pandas")
pytest.importorskip("lightgbm")
pytest.importorskip("geopandas")
pytest.importorskip("rasterio")
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
import main  # noqa: E402
import ratelimit  # noqa: E402
import risk_grid  # noqa: E402
import sentinel  # noqa: E402
from integration import publish_risk  # noqa: E402


def _doc(live=True, day=None, probs=(0.001, 0.01, 0.05, 0.09)):
    day = day or date.today().isoformat()
    cells = [[i + 1, 0, 79.40 + 0.01 * i, 29.35, p] for i, p in enumerate(probs)]
    return {"date": day, "model_version": "vtest", "live": live, "source": "test", "limits": "x",
            "districts": ["Nainital"], "cells": cells}


@pytest.fixture()
def web_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNIMARG_WEB_DIR", str(tmp_path))
    monkeypatch.delenv("AGNIMARG_ALLOW_BACKTEST_RISK", raising=False)
    ratelimit._hits.clear()
    return tmp_path


def _write(web_dir, doc):
    (web_dir / "risk.json").write_text(json.dumps(doc))
    (web_dir / "meta.json").write_text(json.dumps({"region": "t", "labels_to": date.today().isoformat(),
                                                   "detections_to": date.today().isoformat(), "live_detections": True}))


# ---- risk_document
def test_risk_document_validates_probabilities_and_lengths():
    with pytest.raises(ValueError, match="between 0 and 1"):
        publish_risk.risk_document([1], [79.0], [29.0], [1.5], [0], ["A"], "2026-01-01", "v", False)
    with pytest.raises(ValueError, match="same length"):
        publish_risk.risk_document([1, 2], [79.0], [29.0], [0.1], [0], ["A"], "2026-01-01", "v", False)


def test_backtest_is_labelled():
    d = publish_risk.risk_document([1], [79.0], [29.0], [0.1], [0], ["A"], "2026-01-01", "v", False)
    assert d["live"] is False and "BACKTEST" in d["source"]


# ---- lookup rules
def test_missing_file_gives_none(web_dir):
    assert risk_grid.lookup(29.35, 79.40) is None


def test_backtest_ignored_unless_allowed(web_dir, monkeypatch):
    _write(web_dir, _doc(live=False))
    assert risk_grid.lookup(29.35, 79.40) is None
    monkeypatch.setenv("AGNIMARG_ALLOW_BACKTEST_RISK", "1")
    assert risk_grid.lookup(29.35, 79.40)["probability"] == 0.001


def test_stale_live_file_ignored(web_dir):
    _write(web_dir, _doc(live=True, day=(date.today() - timedelta(days=10)).isoformat()))
    assert risk_grid.lookup(29.35, 79.40) is None


def test_lookup_picks_nearest_cell_and_percentile(web_dir):
    _write(web_dir, _doc())
    hit = risk_grid.lookup(29.35, 79.43)          # nearest is the 0.09 cell
    assert hit["probability"] == 0.09 and hit["percentile"] == 1.0
    assert risk_grid.lookup(29.35, 79.40)["percentile"] == 0.25


def test_far_point_gets_no_ml_risk(web_dir):
    _write(web_dir, _doc())
    assert risk_grid.lookup(30.5, 80.5) is None


def test_hotspots_need_all_points_covered(web_dir):
    _write(web_dir, _doc())
    near = {"lat": 29.35, "lon": 79.41}
    far = {"lat": 30.5, "lon": 80.5}
    assert risk_grid.risk_for_hotspots([near])["risk_score"] == 0.5
    assert risk_grid.risk_for_hotspots([near, far]) is None
    assert risk_grid.risk_for_hotspots([]) is None


# ---- SENTINEL
WEATHER = {"temperature_c": 30, "humidity_pct": 30, "wind_speed_kmh": 20, "wind_direction_deg": 270}
HOT = [{"id": "h1", "lat": 29.35, "lon": 79.45}]


def test_heuristic_is_default_and_labelled():
    p = sentinel.build_signed_threat_payload(HOT, WEATHER)["payload"]
    assert p["risk_source"] == "heuristic" and p["ml_risk"] is None


def test_ml_risk_sizes_cones_and_is_signed():
    low = sentinel.build_signed_threat_payload(HOT, WEATHER, ml_risk={"risk_score": 0.1})
    high = sentinel.build_signed_threat_payload(HOT, WEATHER, ml_risk={"risk_score": 0.9})
    assert low["payload"]["risk_source"] == "ml_percentile"
    assert high["payload"]["cones_by_hotspot"]["h1"]["6h"]["radius_km"] > low["payload"]["cones_by_hotspot"]["h1"]["6h"]["radius_km"]
    assert sentinel.verify_payload(high["payload"], high["signature"])
    high["payload"]["risk_source"] = "heuristic"              # tampering with the source breaks the signature
    assert not sentinel.verify_payload(high["payload"], high["signature"])


# ---- endpoints
def test_forecast_and_patrol(web_dir):
    _write(web_dir, _doc())
    c = TestClient(main.app)
    f = c.get("/api/v1/forecast").json()
    assert len(f["cells"]) == 4 and f["warnings"] == []
    p = c.get("/api/v1/patrol?top=2").json()
    assert [x["probability"] for x in p["cells"]] == [0.09, 0.05] and p["cells"][0]["rank"] == 1
    assert c.get("/api/v1/patrol?district=Nowhere").status_code == 404
    assert c.get("/api/v1/patrol?top=0").status_code == 422


def test_backtest_forecast_carries_warning(web_dir):
    _write(web_dir, _doc(live=False))
    w = TestClient(main.app).get("/api/v1/forecast").json()["warnings"]
    assert any("Not a live forecast" in x for x in w)


def test_sample_risk_served_with_warning(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNIMARG_WEB_DIR", str(tmp_path / "none"))
    ratelimit._hits.clear()
    f = TestClient(main.app).get("/api/v1/patrol?top=3").json()
    assert len(f["cells"]) == 3 and any("SAMPLE DATA" in w for w in f["warnings"])


def test_simulate_uses_ml_risk_when_available(web_dir, monkeypatch):
    monkeypatch.setattr(risk_grid, "risk_for_hotspots", lambda h: {"risk_score": 0.8, "probability": 0.05, "model_version": "vtest", "date": "2026-01-01"})
    ratelimit._hits.clear()
    r = TestClient(main.app).post("/api/simulate?mode=scenario")
    assert r.status_code == 200
    assert r.json()["risk_source"] == "ml_percentile" and r.json()["risk_score"] == 0.8


def test_simulate_falls_back_to_heuristic(web_dir):
    ratelimit._hits.clear()
    r = TestClient(main.app).post("/api/simulate?mode=scenario")
    assert r.json()["risk_source"] == "heuristic"


# ---- publish job end to end with a tiny trained model
def test_publish_job_end_to_end(tmp_path):
    import joblib
    import lightgbm as lgb
    import yaml
    from sklearn.isotonic import IsotonicRegression
    from ml.train import feature_list

    cfg = yaml.safe_load(open(os.path.join(os.path.dirname(__file__), "..", "config", "uttarakhand.yaml"), encoding="utf-8"))
    cfg["output_dir"] = str(tmp_path / "proc")
    cfg["web"]["output_dir"] = str(tmp_path / "web")
    feats = feature_list(cfg["model"])
    rng = np.random.default_rng(0)
    n = 40
    day = pd.Timestamp("2025-04-10")                               # season 2025 (Nov-Jun season ends in 2025)
    df = pd.DataFrame(rng.random((n, len(feats))), columns=feats)
    df["cell_id"] = np.arange(1, n + 1)
    df["date"] = day
    (tmp_path / "proc" / "table").mkdir(parents=True)
    df.to_parquet(tmp_path / "proc" / "table" / "2025.parquet")
    pd.DataFrame({"cell_id": df["cell_id"], "x": 500000.0 + 1000 * np.arange(n), "y": 3300000.0}).to_parquet(tmp_path / "proc" / "grid.parquet")
    pd.DataFrame({"cell_id": df["cell_id"], "district": ["Nainital"] * 20 + ["Almora"] * 20}).to_parquet(tmp_path / "proc" / "districts.parquet")
    model = lgb.LGBMClassifier(n_estimators=5, num_leaves=3, min_child_samples=2, verbose=-1).fit(df[feats], rng.random(n) < 0.3)
    vdir = tmp_path / "proc" / "models" / "vtest"
    vdir.mkdir(parents=True)
    model.booster_.save_model(str(vdir / "lightgbm.txt"))
    iso = IsotonicRegression(y_min=0, y_max=1, out_of_bounds="clip").fit(np.linspace(0, 1, 20), np.linspace(0, 0.1, 20))
    joblib.dump({"lightgbm": iso}, vdir / "calibrators.joblib")

    out = publish_risk.build(cfg, str(vdir), "2025-04-10")
    assert out["cells"] == n and out["live"] is False and 0 <= out["max_probability"] <= 0.1
    doc = json.load(open(tmp_path / "web" / "risk.json"))
    assert doc["model_version"] == "vtest" and doc["districts"] == ["Almora", "Nainital"]
    assert all(0 <= c[4] <= 0.1 and 76 < c[2] < 83 for c in doc["cells"])
    with pytest.raises(ValueError, match="no rows"):
        publish_risk.build(cfg, str(vdir), "2025-04-11")
