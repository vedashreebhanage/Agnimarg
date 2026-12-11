"""Tests for ml/features_extra.py: dryness uses only earlier days, normals ignore later years,
KBDI behaves physically, and terrain position has the right sign."""
import os
import sys

import pytest

np = pytest.importorskip("numpy")
pd = pytest.importorskip("pandas")
pytest.importorskip("scipy")

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from ml.features_extra import KBDI_MAX_MM, dryness, kbdi, prior_sum, terrain_neighbourhood  # noqa: E402


def test_prior_sum_excludes_the_day_itself():
    a = np.arange(1, 6, dtype=float).reshape(-1, 1)          # 1..5
    out = prior_sum(a, 2)
    assert np.isnan(out[:2]).all() and out[2, 0] == 3 and out[4, 0] == 7     # day 4: days 2,3 = 3 + 4


def test_kbdi_rises_when_hot_and_dry_and_falls_after_rain():
    nd = 60
    rain = np.zeros((nd, 1))
    rain[40:43] = 30.0
    k = kbdi(rain, np.full((nd, 1), 32.0), np.array([1500.0]))
    assert np.all(np.diff(k[:40, 0]) > 0) and k[39, 0] < KBDI_MAX_MM
    assert k[42, 0] < k[39, 0] - 50                          # 90 mm of rain, minus the first 5.08 mm
    assert (k >= 0).all() and (k <= KBDI_MAX_MM).all()


def test_dryness_has_no_same_day_information_and_normals_ignore_later_years():
    dates = pd.date_range("2016-01-01", "2023-12-31", freq="D")
    rng = np.random.default_rng(1)
    rain = rng.gamma(0.5, 4.0, (len(dates), 2))
    tmax = 20 + 10 * np.sin(np.arange(len(dates)) / 58.0)[:, None] + np.zeros((1, 2))
    a = dryness(dates, rain, tmax, "2020-12-31")
    later = dates > pd.Timestamp("2021-01-01")
    rain2 = rain.copy()
    rain2[later] *= 5                                         # wetter later years must not move the normal...
    b = dryness(dates, rain2, tmax, "2020-12-31")
    i = dates.get_loc(pd.Timestamp("2020-06-15"))
    assert a["rain_90d_ratio"][i, 0] == pytest.approx(b["rain_90d_ratio"][i, 0])
    j = dates.get_loc(pd.Timestamp("2022-06-15"))             # after the normal period, so only the same-day rule applies
    rain3 = rain.copy()
    rain3[j] += 500                                           # ...and the day's own rain must not change its features
    c = dryness(dates, rain3, tmax, "2020-12-31")
    for k in ("rain_180d_mm", "rain_365d_mm", "rain_90d_ratio", "kbdi_mm"):
        assert c[k][j, 0] == pytest.approx(a[k][j, 0])
        assert c[k][j + 1, 0] != pytest.approx(a[k][j + 1, 0])   # but the next day sees it


def test_ridge_has_positive_and_valley_negative_position():
    nrow, ncol = 15, 15
    rr, cc = np.meshgrid(np.arange(nrow), np.arange(ncol), indexing="ij")
    grid = pd.DataFrame({"cell_id": np.arange(nrow * ncol), "row": rr.ravel(), "col": cc.ravel(),
                         "frac_tree": 0.5, "frac_shrub": 0.1})
    elev = 1000.0 + 0 * rr
    elev[7, 7], elev[3, 3] = 1500.0, 600.0
    t = terrain_neighbourhood(grid, pd.DataFrame({"cell_id": grid["cell_id"], "elev_mean_m": elev.ravel()}), nrow, ncol)
    assert t.loc[7 * ncol + 7, "tpi_5km_m"] > 0 and t.loc[3 * ncol + 3, "tpi_5km_m"] < 0
    assert t["fuel_cont_5km"].round(6).eq(0.6).all()
