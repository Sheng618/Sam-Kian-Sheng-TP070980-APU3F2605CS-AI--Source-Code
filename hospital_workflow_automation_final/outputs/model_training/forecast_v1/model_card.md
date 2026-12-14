# Provisional synthetic forecasting model card

- Model: `temporal_logistic_regression`
- Experiment: `forecast_v1_development`
- Endpoint: `first_high_critical_within_30m_v1`
- Feature version: `physiology_history_30m_v1` (24 columns)
- Intended use: simulated, advisory staff-review requests for eligible adults with sufficient physiological history.
- Current high/critical urgency is handled by the existing current-state workflow; forecasts cannot lower it.
- Feature sources: the seven physiological inputs and derived 30-minute history. No lab or workflow inputs.
- Excluded uses: clinical decisions, autonomous treatment, real-patient outcome prediction, and claims of clinical validity.
- Probability interpretation: uncalibrated synthetic event probability. Threshold 0.5 is a simulation policy, not a clinical action threshold.
- Training: all eligible development windows after patient-grouped candidate comparison; reserved data unopened.
- Missing, invalid, stale, out-of-scope, insufficient-history and model-error cases return a null probability with an explicit status.
- Artifact: trusted local joblib only. Checksum detects accidental changes, not maliciously replaced models.
- Loading checks feature/endpoint/source versions and installed package versions; incompatible artifacts fail visibly.
- Evidence and limitations: see comparison.md, metrics.json, data_provenance.json and reload_check.json.
