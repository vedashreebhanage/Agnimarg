"""Tests for ml/finetune.py: experiments must never read test seasons, and calibration must only
learn from earlier seasons."""
import os
import sys

import pytest

np = pytest.importorskip("numpy")
pd = pytest.importorskip("pandas")
pytest.importorskip("lightgbm")
pytest.importorskip("sklearn")

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from ml.finetune import calibration_table, dev_checks, dev_seasons, persistence_score  # noqa: E402


def test_development_seasons_stop_before_the_test_seasons():
    assert dev_seasons([2018, 2019, 2023, 2024, 2026], test_first=2024) == [2018, 2019, 2023]


def test_checks_train_only_on_earlier_seasons_and_refuse_test_seasons():
    dev = [2018, 2019, 2020, 2021, 2022, 2023]
    assert dev_checks(dev, [2022, 2023]) == [([2018, 2019, 2020, 2021], 2022), ([2018, 2019, 2020, 2021, 2022], 2023)]
    with pytest.raises(ValueError):
        dev_checks(dev, [2024])                  # a test season
    with pytest.raises(ValueError):
        dev_checks(dev, [2018])                  # nothing earlier to train on


def test_persistence_ranks_recent_fires_first_and_history_only_breaks_ties():
    df = pd.DataFrame({"nbr_fire_recent": [0, 2, 1, 0], "fire_rate_prior_seasons": [5.0, 0.0, 0.0, np.nan]})
    s = persistence_score(df)
    assert list(np.argsort(-s)) == [1, 2, 0, 3]


def _oos(rng, n=4000, rate=0.02):
    s = rng.uniform(0, 1, n)
    y = (rng.uniform(0, 1, n) < rate * 2 * s).astype(int)
    return s, y, np.ones(n)


def test_calibration_is_fitted_only_on_earlier_seasons():
    rng = np.random.default_rng(0)
    oos = {2020: _oos(rng), 2021: _oos(rng), 2022: _oos(rng), 2023: _oos(rng)}
    t = calibration_table(oos, [2022, 2023], bins=10)
    for _, r in t.iterrows():
        assert all(int(s) < r["evaluated_on"] for s in r["fit_seasons"].split(","))
    prev = t[(t["evaluated_on"] == 2023) & (t["fitted_on"] == "previous season only")]
    assert set(prev["fit_seasons"]) == {"2022"}
    with pytest.raises(ValueError):
        calibration_table(oos, [2020], bins=10)  # nothing earlier to fit on
