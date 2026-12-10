import os
import sys

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("sklearn")              # the web CI job installs only requirements.txt; the ml job runs these

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from ml import calibration as C  # noqa: E402


def make(n, base, strength, seed):
    """Scores whose true fire chance is sigmoid(strength*(score-0.5)+logit(base)); the raw score itself is NOT a probability."""
    r = np.random.default_rng(seed)
    s = r.uniform(0, 1, n)
    logit = strength * (s - 0.5) + np.log(base / (1 - base))
    p = 1 / (1 + np.exp(-logit))
    return s, (r.uniform(0, 1, n) < p).astype(int), p


def test_metrics_basic_values():
    y = np.array([0, 0, 1, 1])
    assert C.brier(y, [0, 0, 1, 1]) == 0
    assert C.brier(y, [0.5] * 4) == pytest.approx(0.25)
    assert C.log_loss(y, [0.5] * 4) == pytest.approx(np.log(2))
    assert C.ece(y, [0.5] * 4, bins=1) == pytest.approx(0.0)         # one bin: predicted 0.5 = observed 0.5
    assert C.ece(y, [0.9] * 4, bins=1) == pytest.approx(0.4)
    w = np.array([1, 1, 1, 100])
    assert C.brier(y, [0, 0, 1, 0], w) > C.brier(y, [0, 0, 1, 0])      # weighting the missed fire makes the error larger


def test_every_method_beats_raw_scores_when_scores_are_not_probabilities():
    s, y, _ = make(60000, 0.02, 4.0, 1)
    st, yt, _ = make(60000, 0.02, 4.0, 2)
    raw_ll = C.log_loss(yt, st)
    for row in C.compare(s, y, None, st, yt):
        assert row["log_loss"] < raw_ll and row["ece"] < 0.01


def test_calibrated_mean_matches_observed_rate():
    s, y, _ = make(80000, 0.03, 3.0, 3)
    for cls in C.METHODS.values():
        assert cls().fit(s, y).predict(s).mean() == pytest.approx(y.mean(), rel=0.05)


def test_outputs_are_probabilities_and_monotone_for_platt_isotonic():
    s, y, _ = make(20000, 0.05, 3.0, 4)
    grid = np.linspace(0, 1, 200)
    for cls in (C.Isotonic, C.Platt):
        out = cls().fit(s, y).predict(grid)
        assert out.min() >= 0 and out.max() <= 1 and np.all(np.diff(out) >= -1e-12)
    assert C.Beta().fit(s, y).predict(np.array([0.0, 1.0])).min() >= 0          # edge scores do not blow up


def test_shift_fixes_a_busier_season():
    s, y, _ = make(60000, 0.01, 3.0, 5)                 # calibration year: quiet
    cal = C.Isotonic().fit(s, y)
    s2, y2, _ = make(60000, 0.04, 3.0, 6)               # test year: 4x busier
    before = abs(cal.predict(s2).mean() - y2.mean())
    sh = C.Shift(cal).fit_rate(s2, y2.mean())           # in practice `rate` comes from the season's counts so far
    after = abs(sh.predict(s2).mean() - y2.mean())
    assert before > 0.02 and after < 0.002 and sh.k > 0


def test_shift_does_not_change_ranking():
    s, y, _ = make(20000, 0.02, 3.0, 7)
    cal = C.Platt().fit(s, y)
    sh = C.Shift(cal).fit_rate(s, 0.2)
    g = np.linspace(0, 1, 50)
    assert np.array_equal(np.argsort(cal.predict(g), kind="stable"), np.argsort(sh.predict(g), kind="stable"))


def test_few_fire_rows_platt_is_steadier_than_isotonic():
    errs = {"platt": [], "isotonic": []}
    for seed in range(8):
        s, y, p = make(4000, 0.004, 3.0, 10 + seed)
        g = np.linspace(0.05, 0.95, 40)
        truth = 1 / (1 + np.exp(-(3.0 * (g - 0.5) + np.log(0.004 / 0.996))))
        for name, cls in (("platt", C.Platt), ("isotonic", C.Isotonic)):
            errs[name].append(np.mean(np.abs(cls().fit(s, y).predict(g) - truth)))
    assert np.mean(errs["platt"]) < np.mean(errs["isotonic"])


def test_bands_are_ordered_and_named():
    assert C.bands([0.001, 0.007, 0.015, 0.03, 0.2]) == ["very low", "low", "moderate", "high", "very high"]


def test_api_band_matches_ml_bands():
    import sys, os
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
    import web_api
    for p in (0.0, 0.004, 0.005, 0.0099, 0.01, 0.02, 0.049, 0.05, 0.3):
        assert web_api._band(p) == C.bands([p])[0]
