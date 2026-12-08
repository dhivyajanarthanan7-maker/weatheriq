# WeatherIQ: interview talking points

Fill the `[ ]` numbers from your own run (`python -m ml.train` report, `/health/data`) before an interview.
Never quote the synthetic-data test results as real performance.

## 1. Uncertainty quantification: calibrated, *measured* intervals, not decoration
- **What:** point forecasts come from one shared XGBoost model (horizon is a feature, 24 horizons, many locations).
  Two more models are trained with the quantile objective (q10, q90), which gives an 80% prediction interval per
  horizon, stored beside the prediction in `model_predictions.lower_bound/upper_bound`.
- **Why quantile regression:** no Gaussian-residual assumption; weather error is heteroscedastic (wider at night
  inversions, in monsoon, and at long horizons). Bounds are clipped around the point forecast so they never cross.
- **The senior part: I check it.** Each retrain reports empirical coverage on a chronological hold-out
  (`interval_coverage_80`, target about 0.80; mine was [ ]). It is exported as a Prometheus metric with an alert when
  it drifts more than 15 points, so miscalibration is detected in production rather than assumed away.
- **Be ready for:** "What would you improve?" Conformalised quantile regression (CQR) for finite-sample coverage
  guarantees, and per-horizon coverage rather than one pooled number. Quantile models can also cross; I clip.

## 2. Leakage-safe evaluation + a quality gate: why the numbers can be trusted
- **What:** features at forecast origin *t* use only data at or before *t*; the target is the value at *t+h*;
  split is chronological with a purge gap equal to the longest horizon so no training target overlaps the test window.
  A unit test asserts the lag/rolling features and the shifted target index the right rows.
- **Baseline first:** every model is compared to persistence, per horizon. The weekly Prefect retraining flow
  **fails** if the new model does not beat persistence (`MAE [ ] vs [ ]`), and the health endpoint reports `degraded`.
  A model that is not better than "same as now" never silently becomes the production forecast.
- **Explainability:** XGBoost-native SHAP (`pred_contribs`) gives mean |SHAP| per feature; sanity check is that
  recent lags, the diurnal terms and pressure tendency dominate.
- **Be ready for:** "How does this generalise to a new city?" It is a shared model, so a new location works
  after about 30 days of history, but I have not validated cold-start accuracy; I would run leave-one-location-out CV.

## 3. Anomaly detection: transparent statistics, honestly framed, idempotent in production
- **What:** four documented detectors, each stored with `method`, `score`, `severity`: heatwave (daily max above the
  location's own p95 for 3+ consecutive days), heavy rain (rate and 24h accumulation), unusual 24h temperature change
  (robust z-score using the median absolute deviation, so outliers do not inflate the scale), and PM2.5 24h mean
  against the US EPA breakpoint.
- **Design choice:** interpretable thresholds over a black-box model, because the output has to be explainable to a
  user. The UI and every event text say these are **statistical indicators, not official warnings**, and that rainfall
  alone does not establish flood risk.
- **Engineering:** a unique key `(location, time, variable, method)` makes detection a safe upsert, so the daily
  Prefect flow can re-run or backfill without duplicates. I found and fixed a real bug in testing (a constant series
  flagged every day because the test used `>=` the percentile) and documented the known weakness: a short history
  lets the event itself contaminate the p95, so production needs multi-year ERA5 climatology.
- **Be ready for:** "Why not Isolation Forest?" Fine as a complement for multivariate patterns; I chose
  robust univariate rules first because they are auditable and need no labelled events.

## Bonus: the systems story (one sentence each)
- Idempotent ETL: observations are upserts; forecasts are immutable snapshots, so provider vs WeatherIQ can be compared fairly.
- Orchestration: per-location failure isolation, retries with backoff for transient API errors only, flow fails loudly if any location failed.
- Observability: `/health/live`, `/health/ready`, `/health/data`, Prometheus `/metrics`, alerts on stale ingestion, DB down, model worse than baseline, coverage drift.
- Data realism: I know ERA5 lags about 5 days, so a "recent" source fills the gap; and air quality is CAMS model output, not sensors.
