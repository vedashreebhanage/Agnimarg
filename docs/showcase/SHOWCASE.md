# Agnimarg wildfire forecast: what the numbers show

*Generated 2026-12-11T11:32:16 by `python -m ml.make_showcase config/uttarakhand.yaml` (seed 20261116). Every number here is in [model_card.json](model_card.json) and the CSV files next to it.*

## Limits first

- Labels are satellite fire detections (VIIRS): small, short or cloud-hidden fires are missed, so every score measures fires the satellite saw.
- Training used ERA5-Land reanalysis weather on cells of about 9 km; live use will have forecast weather, which has not yet been backtested, so live skill is expected to be somewhat lower.
- Probabilities can be off by up to about 2x over a whole season, because the fire rate swings between years.
- The forecast ranks patrol priority; it does not promise where fire will or will not happen. Most fires fall outside the day's top 5% of cells.
- 95% ranges come from resampling whole days with replacement (fires on the same day are linked).

## What was measured

The forecast gives every 1 km forest cell in Uttarakhand a fire-risk score for each day. We trained it on fire seasons 2018-2022, calibrated its probabilities on 2023, and then tested it once on seasons 2024-2026, which it had never seen. In those test seasons fire was seen on about 1 in 733 forest cell-days.

Two models are shown. The **published** model (v20261205-1959) is what the product uses. The **candidate** (v20261211-0945) came out of fine-tuning; it did not clearly beat the published model under the team's shipping rule, so it is shown only for comparison.

A "new fire" is a fire with no other fire within about 2 km in the previous 7 days: the hard case, because simply watching where fires already are cannot catch it.

## Six headline numbers (published model, test seasons 2024-2026)

1. **Fires caught on the patrol list:** 30.1% (95% range 28.4% to 31.6%) of fires were in the day's top 5% of forest cells.
2. **Fires caught in the top 1%:** 10.5% (95% range 9.6% to 11.5%).
3. **Ranking quality (PR-AUC):** 0.0280 (95% range 0.0234 to 0.0333), about 21 times what random ranking scores (17x to 24x).
4. **New fires caught in the top 5%:** 19.7% (95% range 18.6% to 20.9%).
5. **The same for the persistence rule** (rank by recent nearby fires): 12.6% (95% range 11.8% to 13.3%) of new fires, and 27.9% (95% range 26.4% to 29.6%) of all fires.
6. **Calibration error (ECE):** 0.00022 on a fire rate of 0.00136; the highest probability given to any cell-day was 10.7%. (No range is computed for ECE.)

## What the model is good at

- **Ordering patrols.** 30.1% of fires fall in the day's top 5% of cells, against 5% by chance and 14.4% for a cell's own fire history.
- **Catching new fires better than the persistence rule**: 19.7% against 12.6% in the top 5%, and more than every other baseline (best: Climatology, 15.0%).

## What it is not

- **Not a promise.** 69.9% of fires fall outside the top 5%. Low risk does not mean safe.
- **Modest absolute skill.** A PR-AUC of 0.028 is 21 times chance but small in absolute terms, because fire on any one cell-day is rare.
- **Probabilities can run off by up to 2x** over a season. Treat them as a ranking with a rough scale.

## Published and candidate side by side (all test seasons)

| Model | Scope | PR-AUC (95% range) | Lift | Top 1% (95% range) | Top 5% (95% range) | Brier | ECE | Best cost-loss value |
|---|---|---|---|---|---|---|---|---|
| LightGBM v20261205-1959 (published) | all fires | 0.0280 (0.0234-0.0333) | 20.5x | 10.5% (9.6%-11.5%) | 30.1% (28.4%-31.6%) | 0.001342 | 0.000220 | 0.59 |
| LightGBM v20261205-1959 (published) | new fires | 0.0036 (0.0032-0.0043) | 6.4x | 5.6% (5.1%-6.2%) | 19.7% (18.6%-20.9%) | 0.000566 | 0.000034 | 0.50 |
| LightGBM v20261211-0945 (candidate) | all fires | 0.0282 (0.0232-0.0340) | 20.7x | 10.6% (9.7%-11.6%) | 30.5% (28.8%-32.0%) | 0.001342 | 0.000263 | 0.57 |
| LightGBM v20261211-0945 (candidate) | new fires | 0.0035 (0.0031-0.0042) | 6.2x | 6.1% (5.4%-6.5%) | 20.5% (19.3%-21.4%) | 0.000566 | 0.000268 | 0.48 |
| Climatology (cell's past fire rate for the month) | all fires | 0.0040 (0.0032-0.0048) | 2.9x | 3.3% (3.1%-3.5%) | 14.4% (13.8%-15.0%) | 0.001361 | 0.000694 | 0.15 |
| Climatology (cell's past fire rate for the month) | new fires | 0.0013 (0.0011-0.0015) | 2.2x | 3.9% (3.6%-4.3%) | 15.0% (14.2%-15.8%) | 0.000567 | 0.000151 | 0.15 |
| Prototype heuristic (heat, dryness and wind) | all fires | 0.0038 (0.0031-0.0046) | 2.8x | 0.7% (0.6%-0.9%) | 3.8% (3.2%-4.4%) | 0.001361 | 0.000613 | 0.33 |
| Prototype heuristic (heat, dryness and wind) | new fires | 0.0012 (0.0010-0.0013) | 2.1x | 1.2% (0.9%-1.4%) | 5.5% (4.8%-6.1%) | 0.000567 | 0.000186 | 0.20 |
| Persistence rule (recent nearby fires, then fire history) | all fires | 0.0157 (0.0120-0.0196) | 11.5x | 9.1% (8.3%-9.9%) | 27.9% (26.4%-29.6%) | 0.001352 | 0.000402 | 0.48 |
| Persistence rule (recent nearby fires, then fire history) | new fires | 0.0010 (0.0009-0.0011) | 1.8x | 2.8% (2.5%-3.1%) | 12.6% (11.8%-13.3%) | 0.000567 | 0.000155 | 0.26 |
| Logistic regression | all fires | 0.0194 (0.0149-0.0242) | 14.2x | 6.9% (6.3%-7.5%) | 21.6% (20.6%-22.8%) | 0.001350 | 0.000347 | 0.51 |
| Logistic regression | new fires | 0.0029 (0.0026-0.0034) | 5.1x | 4.1% (3.6%-4.5%) | 14.5% (13.7%-15.5%) | 0.000567 | 0.000217 | 0.42 |

Per-season numbers, calibration bins, the cost-loss curve and the region test are in the CSV files (see the table below). Published minus candidate gaps with 95% ranges: `published_vs_candidate.csv`.

## Charts

Each chart has a light and a dark version, as PNG (800 px wide) and SVG.

![Reliability curve](reliability_light.png)

![Top-5% capture, all and new fires](capture_top5_light.png)

![PR-AUC against chance](pr_auc_light.png)

![Capture by season](capture_by_season_light.png)

![Feature importance, published model](feature_importance_light.png)

![Cost-loss value curve](cost_loss_light.png)

![Published vs candidate on new fires](new_fires_comparison_light.png)

## Where each number comes from

All files below are made by `python -m ml.make_showcase config/uttarakhand.yaml` from the model folders in data/processed/uttarakhand/models/ (not in git) and the table files; nothing is fitted.

| Number | File (and field) | Computed by |
|---|---|---|
| Headlines 1-4, 6 | test_metrics.csv (key=published, scope=all_seasons / new_fires_only) | ml/make_showcase.py `score_scope` |
| Headline 5 | baselines.csv (key=persistence) | ml/make_showcase.py `score_scope` |
| Season sizes and fire rates | splits.csv | ml/make_showcase.py `compute` (reads table/*.parquet) |
| Baselines | baselines.csv | ml/make_showcase.py with each run's saved baselines.joblib and calibrators.joblib |
| Calibration bins | calibration_bins.csv | ml/metrics.py `reliability_table` |
| Cost-loss curve | cost_loss_curves.csv | ml/metrics.py `relative_value` |
| Published vs candidate gaps | published_vs_candidate.csv | ml/make_showcase.py `compare_fast` (tested equal to ml/compare_models.py `compare_block`) |
| Region test | region_test.csv | ml/train.py `region_test` (published run's region_test.csv, read as is) |
| Feature importance | feature_importance.csv | LightGBM `feature_importance('gain')` of each saved model |
| Checks against docs/MODEL.md | model_md_quotes.csv | ml/make_showcase.py |

## Discrepancies

276 recomputed values were compared with the files the training and comparison runs wrote (relative tolerance 1e-6), and 40 numbers quoted in docs/MODEL.md were compared at the precision shown there.

| What | This script | Other value | Source of other value | Explanation |
|---|---|---|---|---|
| Logistic PR-AUC (section 9 table) | 0.0193791 | 0.018 | docs/MODEL.md section 9 | Two different logistic models. The section 9 table quotes the logistic regression refitted in the candidate run (v20261211-0945, 40 features, PR-AUC 0.0178). This card uses the one from the published run (v20261205-1959, 33 features), as section 8 does (quoted there as 0.019, which matches). |
| Logistic top 5% (section 9 table) | 0.216357 | 0.208 | docs/MODEL.md section 9 | Same cause: section 9 quotes the candidate run's logistic regression (20.8%); this card uses the published run's (21.6%; section 8 quotes 22%, which matches). |
| Fire on about 1 in 770 forest cell-days | 733.296 | 770 | docs/MODEL.md section 8 | The weighted test fire rate is 0.00136 (1 in 733). Section 8 gives the chance PR-AUC as 'about 0.0013', and 1 / 0.0013 = 769, so the 770 most likely came from that rounded rate. [mine: not confirmed] |

Other notes:
- v20261205-1959 was scored on table/2024.parquet with SHA-256 cecd454c2884...; the file is now 1d3e6c9d254d... (the table was rebuilt on 2026-12-11 to add the candidate's new columns; this run's re-scored numbers still match its metrics.csv)
- v20261205-1959 was scored on table/2025.parquet with SHA-256 51c549585bf5...; the file is now 43e677d89d65... (the table was rebuilt on 2026-12-11 to add the candidate's new columns; this run's re-scored numbers still match its metrics.csv)
- v20261205-1959 was scored on table/2026.parquet with SHA-256 6752701cceb5...; the file is now d0f04100f931... (the table was rebuilt on 2026-12-11 to add the candidate's new columns; this run's re-scored numbers still match its metrics.csv)

## Not measured

- **Region test for the candidate model**: null — its final run skipped the region test; this script fits no models.
- **95% ranges for the region test**: null — ml/train.py does not compute them.
- **Persistence and logistic baselines in the region test**: null — the region test scored only LightGBM, climatology and the heuristic.
- **XGBoost and 'LightGBM with location' cross-checks for the candidate**: null — skipped in its final run; the published model's are in docs/MODEL.md section 8.
- **Skill with forecast weather instead of ERA5**: null — no archived forecast has been downloaded (open decision 2 in CLAUDE.md).
- **95% ranges for Brier score, ECE and cost-loss value**: null — only PR-AUC and capture ranges are computed.
- **Model version of the website sample data**: null — data/sample/uttarakhand is synthetic (scripts/make_sample_web_data.py), not a model output.

## Website sample data

data/sample/uttarakhand/meta.json keeps `model_version: null`. Those files are synthetic, made by scripts/make_sample_web_data.py for a fresh clone without real data (risk.json says "SAMPLE: synthetic numbers, not a model output"), so no model version applies to them.
