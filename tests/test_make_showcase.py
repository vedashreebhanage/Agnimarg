"""ml/make_showcase.py: fast helpers equal the slow reference, and docs/showcase/model_card.json
follows its schema with sane values."""
import json
import os

import numpy as np
import pandas as pd
import pytest

from ml import metrics as M
from ml.compare_models import compare_block
from ml.make_showcase import (FEATURE_LABELS, ap_prepare, ap_weighted, capture_with_range, compare_fast,
                              pr_auc_range)

CARD = os.path.join("docs", "showcase", "model_card.json")


def _toy(seed=0, days=30, cells=150):
    rng = np.random.default_rng(seed)
    day = np.repeat(pd.date_range("2024-03-01", periods=days).to_numpy(), cells)
    p = np.round(rng.random(days * cells), 2)          # rounded, so there are ties
    y = (rng.random(days * cells) < 0.02 + 0.1 * p).astype(np.int8)
    w = np.where(y == 1, 1.0, rng.choice([1.0, 10.0], days * cells))
    return y, p, day, w


def test_fast_ap_equals_sklearn_with_ties_and_weights():
    y, p, day, w = _toy()
    o, last = ap_prepare(y, p, w)
    assert np.isclose(ap_weighted(y, w, o, last), M.average_precision(y, p, w), rtol=1e-12)


def test_pr_auc_range_reproduces_bootstrap_days():
    y, p, day, w = _toy(1)
    lo, hi = pr_auc_range(y, w, day, p, 30, 7)

    def one(m):
        k = (w * m) > 0
        return M.average_precision(y[k], p[k], (w * m)[k])
    ref = M.bootstrap_days(day, one, 30, 7)
    assert np.isclose(lo, np.percentile(ref, 2.5)) and np.isclose(hi, np.percentile(ref, 97.5))


def test_capture_estimate_equals_patrol_capture():
    y, p, day, w = _toy(2)
    est, lo, hi = capture_with_range(y, w, day, p, 0.05, 30, 7)
    assert np.isclose(est, M.patrol_capture(y, p, day, w, 0.05)) and lo <= est <= hi


def test_compare_fast_equals_compare_block():
    y, p, day, w = _toy(3)
    q = np.round(np.clip(p + np.random.default_rng(4).normal(0, 0.2, len(p)), 0, 1), 2)
    a, b = compare_fast(y, w, day, p, q, 20, 5), compare_block(y, w, day, p, q, 20, 5)
    for k, v in b.items():
        assert np.isclose(a[k], v, rtol=1e-9), k


def test_every_configured_feature_has_a_plain_label():
    import yaml
    cfg = yaml.safe_load(open("config/uttarakhand.yaml", encoding="utf-8"))
    assert set(cfg["model"]["features"]) <= set(FEATURE_LABELS)


# ------------------------------------------------------------------ the committed card

TOP = {"generated_at": str, "region": str, "seed": int, "data_manifest_sha256": str, "library_versions": dict,
       "run_options": dict, "models": list, "splits": dict, "test_metrics": list, "baselines": list,
       "region_test": (list, type(None)), "calibration_bins": list, "feature_importance": list,
       "highest_probability_given": list, "limits": list, "not_measured": list, "discrepancies": list}
METRIC_KEYS = ["model", "key", "scope", "pr_auc", "pr_auc_lo", "pr_auc_hi", "lift_over_chance",
               "capture_top_1pct", "capture_top_5pct", "brier", "ece", "best_cost_loss_value"]


@pytest.fixture(scope="module")
def card():
    if not os.path.exists(CARD):
        pytest.skip("docs/showcase/model_card.json not generated")
    with open(CARD, encoding="utf-8") as f:
        return json.load(f)


def test_schema(card):
    for k, t in TOP.items():
        assert k in card, k
        assert isinstance(card[k], t), k
    assert {m["status"] for m in card["models"]} == {"published", "candidate"}
    for m in card["models"]:
        for k in ("version", "trained_on", "calibrated_on", "calibration_method", "n_features", "settings"):
            assert k in m
        assert {"leaves", "min_rows_per_leaf", "trees", "learning_rate"} <= set(m["settings"])
    for k in ("train", "calibration", "test", "seasons", "test_base_fire_rate"):
        assert k in card["splits"]
    scopes = {"all_seasons", "2024", "2025", "2026", "new_fires_only"}
    for group, keys in (("test_metrics", {"published", "candidate"}),
                        ("baselines", {"climatology", "heuristic", "persistence", "logistic"})):
        rows = card[group]
        assert {(r["key"], r["scope"]) for r in rows} == {(k, s) for k in keys for s in scopes}
        for r in rows:
            for k in METRIC_KEYS:
                assert k in r, (group, k)
    assert len(card["limits"]) >= 5
    for x in card["not_measured"]:
        assert x["value"] is None and x["reason"]


def test_values_are_sane(card):
    for r in card["test_metrics"] + card["baselines"]:
        for k in ("capture_top_1pct", "capture_top_5pct"):
            assert 0 <= r[k] <= 1
            assert r[k + "_lo"] <= r[k] <= r[k + "_hi"]
        assert r["pr_auc_lo"] <= r["pr_auc"] <= r["pr_auc_hi"]
        assert r["lift_lo"] <= r["lift_over_chance"] <= r["lift_hi"]
        assert 0 <= r["brier"] <= 1 and 0 <= r["ece"] <= 1
    for r in card.get("published_vs_candidate", []):
        for g in ("pr_auc", "top_0.01", "top_0.05"):
            assert r[f"{g}_gap_lo"] <= r[f"{g}_gap_hi"]


def test_bins_sorted(card):
    by = {}
    for r in card["calibration_bins"]:
        by.setdefault(r["key"], []).append(r)
    assert {"published", "candidate"} <= set(by)
    for rows in by.values():
        assert [r["bin"] for r in rows] == sorted(r["bin"] for r in rows)
        means = [r["mean_predicted"] for r in rows]
        assert all(b >= a - 1e-12 for a, b in zip(means, means[1:]))      # sorted (ties allowed)
        assert all(r["rows"] > 0 for r in rows)


def test_committed_files_are_small():
    d = os.path.join("docs", "showcase")
    if not os.path.isdir(d):
        pytest.skip("docs/showcase not generated")
    for f in os.listdir(d):
        assert os.path.getsize(os.path.join(d, f)) < 1_000_000, f
