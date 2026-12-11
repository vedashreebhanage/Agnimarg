# MODEL.md: Agnimarg model decisions

Approved by Ayush on 2026-11-16.
Section 8 (results) added on 2026-12-09.
[mine] = Claude's inference or estimate, not a measured or sourced fact.

---

## 1. What the software delivers

One website for forest department staff and district administration, run on localhost first and
hosted later, covering one region at a time.

| Part | In the software? | Method |
|------|------------------|--------|
| Fire history (past detections, burned areas, repeat-fire zones) | Yes | Maps from FIRMS and the Global Fire Atlas; no ML |
| Current detections | Yes | Live FIRMS feed, clustered with DBSCAN; no ML |
| Risk forecast with calibrated probabilities | Yes | LightGBM (section 3) |
| Ranked patrol list | Yes | Ranking of risk-forecast cells per district |
| Exposure | Yes | Villages and roads inside precautionary threat zones or high-risk cells |
| Evacuation routing | Yes | Shortest path avoiding threat zones (Dijkstra, as in the prototype) |
| Spread, as needed for evacuation | Yes, precautionary only | Worst-case threat zones (section 4) |
| Validated spread forecasting | Research only | Physics-based cellular automaton, later ML correction |

## 2. Regions

- Region 1: Uttarakhand. Decided 2026-11-16.
- Region 2: not chosen. To be added only after Uttarakhand works end to end, as a test of whether
  the method transfers. Candidate evidence (VIIRS S-NPP, Feb-Jun 2017-2026, type 0, nominal/high
  confidence, NOT forest-masked so crop burning is included): Madhya Pradesh 481,149 detections;
  Odisha 288,577; Maharashtra 269,065; Chhattisgarh 265,272; Uttarakhand 89,819.
- Each region is one configuration file, so adding a region does not change the code.

Reason for the narrow coverage: the development PC has 7.7 GB RAM, 2 processor cores, no dedicated
graphics card and about 15 GB free disk (measured 2026-11-16).

## 3. Risk model (proposed decisions)

| # | Decision | Choice |
|---|----------|--------|
| M1 | Prediction unit | 1 km cell x 1 day, forest and scrub cells only |
| M2 | Label | At least one kept detection from VIIRS on S-NPP or NOAA-20 on that local (IST) date, from 2018-04-01 (when both satellites operate). Kept = FIRMS type 0, nominal/high confidence, centre not on a WorldCover cropland or built-up pixel. Revised 2026-11-17: each satellite alone misses about 60% of the cell-days the other detects |
| M3 | Model | LightGBM; XGBoost run once as a cross-check |
| M4 | Baselines to beat | Climatology (cell's historical fire rate for that month); the prototype's FWI-style heuristic; logistic regression |
| M5 | Split | Train on seasons to 2022, validate on 2023, test on 2024 onward. Also hold out a region: train Garhwal, test Kumaon, and the reverse |
| M6 | Imbalance | Keep all fire rows, sample no-fire rows, correct probabilities afterwards |
| M7 | Features | Weather (ERA5-Land daily values and rolling sums), terrain (elevation, slope, aspect), land cover, distance to roads and settlements, population, past fires (earlier dates only), day of year |
| M8 | Metrics | PR-AUC, Brier score, expected calibration error, reliability curve, cost-loss value |
| M9 | Reproducibility | Fixed seed, pinned library versions, each run records the manifest SHA-256 of its inputs |

Calibration: isotonic regression fitted on the validation season.

Leakage rule: no feature uses fire observations from the prediction date or later. Weather
history features use only days before the prediction date. Weather for the prediction date itself
is allowed, because in live use it comes from a forecast; in training it comes from ERA5-Land,
which is more accurate than any forecast, so live skill will be somewhat lower than test scores
until the model is tested on forecast weather. Automated tests check the history features on
every run. (Revised 2026-11-17.)

### Quality bars before the forecast is shown as a product
1. Beats all three baselines on the held-out seasons and on the held-out region.
2. Probabilities are calibrated: cells given 10% see fire on about 10% of such days.
3. Same inputs always give the same map.
4. A late or broken data feed is reported on the map, never hidden.
5. Known limits are printed on the product.

### Known limits
- Labels are satellite detections, so the model predicts satellite-visible fires. Small fires and
  fires under cloud or canopy are under-represented. Sentinel-2 burn scars (6 events so far) are an
  independent check, not a fix.
- ERA5-Land weather is about 9 km; one weather cell can span a valley and a ridge.
- ERA5-Land is published about 5 days late. The live forecast needs a forecast weather source,
  not yet chosen; the model must be tested on that source before release.
- 2024 was a severe season in Uttarakhand, so test scores may not reflect a typical year. [mine]
- A deep-learning model on space-time grids may do better. It will be compared on the same split
  once the tree model works; this needs a graphics card (Google Colab).
- Probabilities are calibrated on one season (2023, a quiet year), so they run low in busy
  years; the highest probability the current model gives is 10.7% (section 8).

## 4. Threat zones for exposure and evacuation

- From each active fire cluster, draw the area fire could plausibly reach in 1, 3 and 6 hours,
  stretched downwind and uphill.
- Spread rates are set deliberately high, from Global Fire Atlas speeds for Indian fires, checked
  against our Sentinel-2 burn scars. Values not yet derived.
- These are worst-case zones, not forecasts. They will often include villages the fire never
  reaches. The website must say so, and present evacuation output as decision support for
  officials, not an instruction to the public.
- This replaces the stage-2 gate "routing only after the spread model is validated", by Ayush's
  decision on 2026-11-16.

## 5. Burn-scar labels

dNBR (drop in Normalized Burn Ratio between pre-fire and post-fire Sentinel-2 scenes) with a
threshold, checked by eye for terrain shadow, snow melt and seasonal leaf drop. A U-Net is
considered only if thresholding fails.

## 6. Backend (proposals for the team)

| # | Decision | Choice |
|---|----------|--------|
| B1 | Where the model runs | Offline daily batch job writes a risk grid; FastAPI only serves it |
| B2 | Storage | Files (GeoTIFF, Parquet) while on localhost; PostGIS when hosted |
| B3 | SENTINEL heuristic | Kept as fallback and baseline until the ML forecast passes the quality bars |
| B4 | Model versioning | One folder per model version with a metadata file (data hashes, seed, versions, metrics) |
| B5 | Evacuation output | Labelled as precautionary decision support |

## 7. Not yet decided
- Forecast weather source for the live map.
- Fuel data: ECMWF fuel dataset (key saved, not yet downloaded); FSI raster (email not sent).
- Threat-zone spread rates.
- Second region.
- Map of forest divisions and ranges for patrol lists. District boundaries are downloaded
  (geoBoundaries 2021) and used meanwhile.

## 8. Results: model v20261205-1959 (trained 5 Dec 2026)

Code: ml/train.py. Model files, full report and reliability chart:
data/processed/uttarakhand/models/v20261205-1959/ (not in git).

### Setup
- Seasons: settings chosen on 2018-2021 -> 2022; final fit on 2018-2022 (819,890 rows,
  60,429 fire rows); calibration on 2023; test on 2024, 2025 and 2026, used once.
- LightGBM settings chosen: 15 leaves, at least 500 rows per leaf, all features per tree,
  579 trees, learning rate 0.05, seed 20261116.
- 33 features (config/uttarakhand.yaml, `model.features`); latitude and longitude only in
  the comparison model.
- Ranking scores use each model's raw score; probability scores use calibrated probabilities.
  95% ranges come from resampling whole days (200 times).

### Test seasons 2024-2026 together
Fire occurs on about 1 in 770 forest cell-days, so ranking by chance gives PR-AUC about 0.0013.

| Model | PR-AUC (95% range) | Fires in day's top 1% of cells | in top 5% | Best cost-loss value |
|---|---|---|---|---|
| Climatology | 0.004 (0.003-0.005) | 3% | 14% | 0.15 |
| Prototype heuristic | 0.004 (0.003-0.005) | 1% | 4% | 0.33 |
| Logistic regression | 0.019 (0.015-0.024) | 7% | 22% | 0.51 |
| **LightGBM** | **0.028 (0.023-0.033)** | **10%** | **30%** | **0.59** |
| LightGBM with location | 0.029 (0.024-0.034) | 11% | 30% | 0.59 |
| XGBoost | 0.028 (0.023-0.033) | 11% | 30% | 0.59 |

- LightGBM beats every baseline in each test season separately (2024, 2025, 2026); the 95%
  range of the PR-AUC gap stays above zero in every season.
- Top 5% capture by season: 2024 29%, 2025 37%, 2026 30%.
- Latitude/longitude add about 0.0005 PR-AUC. The product model leaves them out, because a
  model that memorises places transfers less well.
- XGBoost matches LightGBM (cross-check passed).

### Region test (M5)
| Tested on | Trained on the other division | Trained on the same division | Climatology |
|---|---|---|---|
| Kumaon | PR-AUC 0.026; top 5% 22% | 0.029; 24% | 0.005; 12% |
| Garhwal | 0.025; 31% | 0.025; 32% | 0.004; 17% |

A model trained on one division works almost as well on the other as that division's own model.

### Calibration (test seasons together)
| Predicted | Observed |
|---|---|
| 0.1-0.2% (mean 0.14%) | 0.16% |
| 1-2% (mean 1.35%) | 1.60% |
| 2-5% (mean 3.1%) | 4.3% |
| 5-10% (mean 8.1%) | 8.3% |
| above 10% (mean 10.7%) | 10.3% |

Probabilities run low, by up to about a third in the 2-5% band. The calibration season (2023)
was quiet and 2024 was severe. The highest probability given is 10.7%, because 2023 had no
riskier days to learn from. [mine: calibrating on several seasons may reduce this; not yet tested]

### Most important features (LightGBM, by gain)
Fires within about 2 km in the previous 7 days; lowest relative humidity; day of year;
elevation; tree cover; rain in the previous 90 days; rain in the previous 7 days; days since rain.

### Quality bars (section 3)
1. Beats all three baselines on held-out seasons and held-out region: **met**.
2. Calibrated probabilities: **partly met**; low in busy years (above).
3. Same inputs give the same map: **met** for training (fixed seed, tested); to be checked
   again in the daily website job.
4. Late or broken data feed shown on the map: **not yet**, website work.
5. Known limits printed on the product: **not yet**, website work.

### What this means
The forecast ranks risk far better than history or the prototype heuristic, but it is a
modest forecast: most fires still fall outside the top 5% of cells. It is suited to
ordering patrols, not to promising where fire will or will not happen. [mine]

## 9. Fine-tuning (December 2026, branch ml/fine-tuning)

Code: ml/finetune.py (experiments), ml/features_extra.py (new features). Tables:
data/processed/uttarakhand/finetune/ (not in git). Every experiment below used **development
seasons only**: check A trains on 2018-2021 and scores 2022; check B trains on 2018-2022 and
scores 2023. The test seasons (2024-2026) were not read by any of it, and were scored once,
by the final run at the end. Seed 20261116.

Words used here:
- **Persistence rule**: rank cells by fires nearby in the last 7 days, then by past fire
  history. No model; it is the bar any model must clear.
- **New fires**: fire cell-days with no fire nearby in the previous 7 days. They are the
  hard part: persistence cannot see them.
- **Top 5% capture**: share of the day's fires that fall in the day's 5% highest-ranked
  forest cells (the patrol list).
- **Lift**: PR-AUC divided by the fire rate, i.e. how many times better than ranking by chance.

### Step 1: does the model beat the persistence rule?
Top 5% capture, with the 95% range of the model-minus-rule gap (resampling whole days):

| Check | Rule | Model (v20261205 settings) | Gap, 95% range |
|---|---|---|---|
| 2022, all fires | 24.2% | 27.9% | +2.2 to +5.1 points |
| 2023, all fires | 31.4% | 33.5% | +0.8 to +4.0 points |
| 2022, new fires | 11.3% | 17.0% | +3.7 to +8.2 points |
| 2023, new fires | 10.6% | 19.3% | +6.7 to +10.9 points |

The model's edge over the rule is small on all fires but clear on new fires, which are 28%
(2022) and 53% (2023) of fire cell-days. The final run reports both, every season.

### Step 2: calibration
Each season's scores came from a model trained only on earlier seasons ("rolling origin").
Calibrators fitted on the previous season only vs on all earlier seasons; ECE x 1e-4 (lower
is better):

| Scored season | Isotonic, previous | Beta, previous | Isotonic, all earlier | Beta, all earlier |
|---|---|---|---|---|
| 2022 | 13.8 | 11.8 | 7.2 | 5.1 |
| 2023 | 2.4 | 1.9 | 7.5 | 6.9 |

Platt scaling collapsed to nearly constant probabilities and was ruled out. Beta calibration
beat isotonic in both years. "All earlier seasons" won in 2022 and lost in 2023; we chose it
because a calibrator that has seen both quiet and busy years should fail less badly in a
busy year (the v20261205 problem). **Chosen: beta, fitted on 2020-2023 out-of-sample scores.**
Limit: the fire rate differs by about 2x between years, so probabilities for a whole season
can still be off by up to 2x. [mine: adjusting during the season with the fires seen so far
may help; not tested]

### Step 3: what if same-day weather is missing?
Live use will have forecast weather, not ERA5. Dropping all same-day weather columns:
top 5% capture 27.9 -> 27.3% (2022) and 33.5 -> 32.9% (2023); new fires 17.0 -> 15.3% and
19.3 -> 19.3%. PR-AUC drops 15-40%. So the patrol list is robust to poor forecasts, but the
probabilities are not. The forecast-weather backtest (open decision 2) is still needed.

### Step 4: new features
Added (ml/features_extra.py), all computed from data up to the day before:
- Long dryness: rain in the previous 180 and 365 days, 90-day rain as a ratio of its normal
  for that month, and KBDI (Keetch-Byram Drought Index, a running soil-dryness score that
  rises on hot dry days and falls after rain). Rain normals use weather up to 2022-06-30 only.
- Neighbourhood terrain: TPI at 5 km and 11 km (a cell's elevation minus its surroundings':
  ridges positive, valleys negative) and tree-and-shrub cover within 5 km.
Neighbourhood weather was not added: ERA5 cells are already about 9 km.

With fixed old settings, new-fire capture rose 17.0 -> 20.2% (2022) and 19.3 -> 20.6% (2023);
all-fire capture barely moved. Dryness gives most of the gain; terrain alone adds little.

### Step 5: settings search
24 settings per feature set (3 tree sizes x 2 minimum leaf sizes x row sampling x column
sampling), each run on both checks with early stopping. Rule fixed in advance: highest mean lift.

| Best setting per feature set | Current features | + dryness and terrain |
|---|---|---|
| Settings | 7 leaves, 500 rows/leaf, 70% rows | 7 leaves, 2,000 rows/leaf, all rows |
| Mean lift | **19.52** | 19.40 |
| PR-AUC 2022 / 2023 | 0.0392 / 0.0091 | 0.0391 / 0.0090 |
| Top 5% capture 2022 / 2023 | 28.2% / 33.4% | 28.9% / 33.6% |
| New-fire top 5% 2022 / 2023 | 16.5% / 18.2% | **20.1% / 21.5%** |

**Rule override (recorded on purpose).** The pre-set rule picked the current features, by
0.12 lift (0.6%, within noise). The team chose the new features instead, because they catch
about 3.5 points more new fires in both checks (and +3.3 / +3.6 points averaged over all 24
settings), which was the goal of this work, while tying on everything else. The choice was
made on development checks only, before the test seasons were scored.

Final settings (config `model.chosen`): 7 leaves, at least 2,000 rows per leaf, all rows and
features per tree, 2,054 trees (check B's early-stopped count; check B trains on the same
seasons as the final model), learning rate 0.05.

### Step 6: limits not fixed here
- Labels are satellite detections: small, short or cloud-hidden fires are missed, so "new
  fire" partly means "first fire the satellite saw".
- Fuel data (ECMWF or FSI raster) not used: not obtained (open decision 3).
- A forecast-weather backtest needs an archived-forecast download (open decision 2).

### Final run: test seasons 2024-2026 (scored once)
Trimmed to fit about 30 minutes on a 4-core laptop: the "LightGBM with location" and
XGBoost cross-checks and the Garhwal/Kumaon region test were skipped (section 8 already
answered them for the previous model; they should be re-run on Colab), 4 threads instead of
2, and 100 day-resamples for the 95% ranges instead of 200. The metadata records these
`run_options`.

Model v20261211-0945 (not in git). Test seasons 2024-2026 together; 95% ranges from 100
day-resamples:

| Model | PR-AUC (95% range) | Top 1% | Top 5% | New fires: PR-AUC | New fires: top 5% |
|---|---|---|---|---|---|
| Persistence rule | 0.016 (0.012-0.020) | 9.1% | 27.9% | 0.0010 | 12.6% |
| Logistic regression | 0.018 (0.014-0.023) | 6.4% | 20.8% | 0.0028 | 15.0% |
| **LightGBM v20261211** | **0.0282 (0.0232-0.0340)** | **10.6%** | **30.5%** | **0.0035** | **20.5%** |
| LightGBM v20261205 (current) | 0.0280 (0.0234-0.0333) | 10.5% | 30.1% | 0.0036 | 19.7% |

By season (LightGBM v20261211 vs v20261205): PR-AUC 2024 0.037 vs 0.036, 2025 0.020 vs 0.018,
2026 0.016 vs 0.017; top 5% 29.5 / 36.2 / 30.0% vs 28.8 / 37.3 / 29.6%.

What the test seasons say:
- **Against persistence:** the model beats the rule on all fires (30.5 vs 27.9% in the top 5%)
  and clearly on new fires (20.5 vs 12.6%), in every test season.
- **Against the current model, on all fires: a tie.** The ranges overlap almost completely;
  2026 is slightly worse. By the shipping rule (section 4 of CLAUDE.md: "beats the current
  one on held-out years with confidence ranges") this model has **not** shown it should
  replace v20261205 on all-fire ranking.
- **New fires, new vs current model** (ml/compare_models.py; 95% range of the gap from 100
  day-resamples, same draws for both models):

  | Test seasons | Top 5%: current -> new | Gap range | Top 1%: current -> new | Gap range | PR-AUC gap range |
  |---|---|---|---|---|---|
  | 2024-26, new fires | 19.7% -> 20.5% | +0.2 to +1.4 pts | 5.6% -> 6.1% | +0.1 to +0.8 pts | -0.0004 to +0.0002 |
  | 2024-26, all fires | 30.1% -> 30.5% | -0.1 to +0.8 pts | 10.5% -> 10.6% | -0.3 to +0.5 pts | -0.0014 to +0.0014 |
  | 2025, all fires | 37.3% -> 36.2% | **-2.1 to -0.2 pts** | 16.1% -> 15.6% | -1.5 to +0.5 pts | -0.0005 to +0.0054 |

  The new model catches more new fires on the patrol list, and the range stays above zero,
  but the gain is small: +0.7 points, against +3.5 on the development checks. Most of the
  development gain did not carry over; the current model already caught 19.7% of new fires
  in the test years. In 2025 the new model put fewer fires in the top 5%.
- **Shipping verdict [mine; the team decides]:** the new model beats the current one on one
  measure (new-fire patrol capture, small), ties on the rest, is worse on 2025 top-5% capture,
  and its calibration error is slightly higher. That is not a clear win under the shipping
  rule, so v20261205 stays the published model for now. The code, features and checks stay
  on ml/fine-tuning for the next attempt (fuel data, forecast weather, in-season calibration).
- **Calibration got different, not better.** Test ECE 0.00026 (beta, all earlier seasons) vs
  0.00023 (isotonic on 2023, same model) and 0.00022 for v20261205. The old method ran low
  (predicted 0.15% where 0.17% burned); the new one runs high in the middle bands (predicted
  0.13% where 0.09% burned, 0.23% where 0.17% burned) and is close in the top band (0.89%
  predicted, 0.97% observed). Highest probability given: 15% (was 11%). The 2x swing in fire
  rate between years (step 2) remains the main calibration problem.
- Most important features: fires nearby in the last 7 days, lowest humidity, elevation, day
  of year, 90-day rain ratio (new), VPD, tree cover, days since rain, slope, 7-day rain,
  180-day rain (new).
