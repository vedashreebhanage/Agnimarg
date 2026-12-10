"""Ablation helpers on small made-up data (no real tables needed)."""
import os
import sys

import pytest

np = pytest.importorskip("numpy")
pd = pytest.importorskip("pandas")
pytest.importorskip("lightgbm")
pytest.importorskip("geopandas")
pytest.importorskip("rasterio")

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from ml.ablation import score, variants, rolling_origin_scores  # noqa: E402

SETTINGS = {"objective": "binary", "learning_rate": 0.1, "n_estimators": 20, "num_leaves": 7, "min_child_samples": 20,
            "num_threads": 1, "deterministic": True, "force_row_wise": True, "verbose": -1}
MCFG = {"ece_bins": 5, "patrol_top_shares": [0.1]}


def _data(seed=0):
    rng = np.random.default_rng(seed)
    n = 3000
    df = pd.DataFrame({"season": rng.choice([2019, 2020, 2021, 2022], n), "a": rng.random(n), "b": rng.random(n)})
    df["fire"] = (rng.random(n) < 0.05 + 0.3 * (df["a"] > 0.9)).astype(int)
    df["weight"] = 1.0
    return df


def test_variants_drop_only_the_named_group():
    v = variants(["a", "b", "c"], {"no_b": ["b"]})
    assert v["full"] == ["a", "b", "c"] and v["no_b"] == ["a", "c"]


def test_variants_reject_unknown_or_total_removal():
    with pytest.raises(ValueError, match="does not use"):
        variants(["a"], {"x": ["zzz"]})
    with pytest.raises(ValueError, match="every feature"):
        variants(["a"], {"x": ["a"]})


def test_rolling_origin_uses_only_earlier_seasons():
    df = _data()
    raw, y, w = rolling_origin_scores(df, [2021, 2022], ["a", "b"], SETTINGS, 1)
    expected_rows = int(df["season"].isin([2021, 2022]).sum())
    assert len(raw) == len(y) == len(w) == expected_rows
    assert raw.min() >= 0 and raw.max() <= 1


def test_rolling_origin_needs_earlier_data():
    with pytest.raises(ValueError, match="before"):
        rolling_origin_scores(_data(), [2019], ["a"], SETTINGS, 1)   # nothing earlier than the first season


def test_rolling_origin_is_deterministic():
    df = _data()
    a = rolling_origin_scores(df, [2022], ["a", "b"], SETTINGS, 1)[0]
    b = rolling_origin_scores(df, [2022], ["a", "b"], SETTINGS, 1)[0]
    assert np.array_equal(a, b)


def test_score_reports_expected_keys():
    rng = np.random.default_rng(1)
    y = (rng.random(500) < 0.1).astype(int)
    p = rng.random(500)
    day = np.repeat(np.arange(10), 50)
    r = score(y, np.ones(500), day, p, p, MCFG)
    assert {"pr_auc", "brier", "ece", "max_probability", "capture_top_0.1", "rows", "fire_rows"} <= set(r)


def test_end_to_end_on_made_up_tables(tmp_path):
    """run() on small synthetic season tables: produces ablation.csv with every variant x calibration x subset."""
    import yaml
    from ml import ablation
    cfg = yaml.safe_load(open(os.path.join(os.path.dirname(__file__), "..", "config", "uttarakhand.yaml"), encoding="utf-8"))
    cfg["output_dir"] = str(tmp_path)
    mcfg = cfg["model"]
    mcfg["ablation"]["calibration_seasons"] = [2021, 2022, 2023]
    feats = ablation.feature_list(mcfg)
    table = tmp_path / "table"
    table.mkdir()
    rng = np.random.default_rng(3)
    for season in range(2019, 2026):
        n = 1500
        df = pd.DataFrame(rng.random((n, len(feats))), columns=feats)
        df["nbr_fire_recent"] = (rng.random(n) < 0.2).astype(float)
        df["season"] = season
        df["date"] = pd.Timestamp(f"{season}-04-01") + pd.to_timedelta(rng.integers(0, 60, n), unit="D")
        df["cell_id"] = rng.integers(1, 200, n)
        df["fire"] = (rng.random(n) < 0.03 + 0.3 * df["nbr_fire_recent"]).astype(int)
        df["weight"] = 1.0
        df.to_parquet(table / f"{season}.parquet")
    version = tmp_path / "models" / "vtest"
    version.mkdir(parents=True)
    settings = {**SETTINGS}
    (version / "metadata.yaml").write_text(yaml.safe_dump({"lightgbm_settings": settings}))
    out = ablation.run(cfg, str(version))
    assert set(out["variant"]) == {"full", "no_nearby_recent_fire", "no_past_fire_history"}
    assert set(out["calibration"]) == {"single_season", "rolling_origin"}
    assert set(out["subset"]) == {"all_rows", "ignition_only"}
    assert (version / "ablation.csv").exists() and (version / "ablation.md").exists()
    ign = out[out["subset"] == "ignition_only"]
    assert (ign["rows"] < out[out["subset"] == "all_rows"]["rows"].max()).all()
