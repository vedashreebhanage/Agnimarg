import numpy as np
import pandas as pd

from ml import metrics as M
from ml.compare_models import day_capture_parts


def _toy(seed=0, days=20, cells=200):
    rng = np.random.default_rng(seed)
    day = np.repeat(pd.date_range("2024-03-01", periods=days).to_numpy(), cells)
    p = rng.random(days * cells)
    y = (rng.random(days * cells) < 0.02 + 0.1 * p).astype(int)
    w = np.where(y == 1, 1.0, rng.choice([1.0, 10.0], days * cells))
    return y, p, day, w


def test_capture_parts_match_patrol_capture():
    y, p, day, w = _toy()
    for share in (0.01, 0.05):
        _, ins, fw = day_capture_parts(y, p, day, w, share)
        assert np.isclose(ins.sum() / fw.sum(), M.patrol_capture(y, p, day, w, share))


def test_day_resample_shortcut_is_exact():
    """Multiplying a whole day's weights leaves that day's top-share set unchanged."""
    y, p, day, w = _toy(1)
    uniq, inv = np.unique(day, return_inverse=True)
    mult = np.random.default_rng(2).integers(0, 3, len(uniq)).astype(float)
    m = mult[inv]
    keep = m > 0
    d, ins, fw = day_capture_parts(y, p, day, w, 0.05)
    md = pd.Series(mult, index=uniq).reindex(d).to_numpy()
    direct = M.patrol_capture(y[keep], p[keep], day[keep], (w * m)[keep], 0.05)
    assert np.isclose((md * ins).sum() / (md * fw).sum(), direct)
