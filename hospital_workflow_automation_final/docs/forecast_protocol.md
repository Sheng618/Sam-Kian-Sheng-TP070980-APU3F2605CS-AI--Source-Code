# Synthetic future-warning forecasting — protocol v1

This protocol is fixed before the first development comparison. It refines the investigation report's ML objective from reproducing current urgency to testing whether physiological history adds information about a future simulated warning. The original four-class experiment and its reserved holdout remain intact. The report's objective/methodology should describe this refinement explicitly.

## Research question and boundaries

Do recent physiological trends improve prediction of a new high/critical reference-state event within the next 30 minutes, compared with current readings and simple baselines, in a synthetic hospital simulation?

The endpoint is a **future synthetic reference-threshold crossing**, not a clinical diagnosis, mortality, ICU admission, or independently validated deterioration outcome. Thirty minutes is a project simulation horizon. Results are conditional on the generator; simulated future reference labels are not clinical ground truth. A negative or inconclusive comparison is an acceptable result. Generator settings must not be changed to force an ML advantage.

## Endpoint and input contract

- Use only synthetic adults eligible for the existing NEWS2 Scale 1 reference implementation.
- At prediction time, the current reference state must be low or medium. Existing high/critical states remain the responsibility of the current urgency workflow.
- Binary outcome: the first high/critical reference state occurs in `(prediction_as_of, prediction_as_of + 30 minutes]`. Exclude windows at/after the first event. Insufficient future follow-up is unlabelled, not negative. One qualifying sampled reading defines an event in v1; this does not establish persistent deterioration between samples.
- Generate a new population with repeated observations every five minutes, normally over 180 minutes. Include stochastic stable, recovering, fluctuating, worsening and sudden-change courses; do not assign a target class and then backfill a deterministic trajectory.
- A 30-minute lookback requires at least four distinct observations spanning 15 minutes per input, no gap over ten minutes, and latest readings at most five minutes old. Duplicate carried-forward measurements do not count as new observations.
- Feature sources remain respiratory rate, SpO2, systolic BP, heart rate, temperature, consciousness, and supplemental oxygen. Lab results, identifiers, simulator profiles, future measurements, future staff decisions, reference totals and target metadata are excluded from learned-model inputs.
- The temporal schema contains the seven current values; slope per minute, mean and population standard deviation of each of five numeric inputs; and change counts for consciousness and oxygen. This is a new versioned 24-column schema, not a change to the existing seven-column model.
- For every feature, both observation time and availability time must be at/before prediction time. Historical runtime batches must also have been submitted by the source event's sequence. The newest incomplete input must not silently fall back to an older complete snapshot.

## Data separation and comparison

Split by patient before constructing windows. Keep a new reserved test population untouched by training, selection, threshold choice and the development comparison. Use the development patients in three identical stratified group folds for all candidates, with preprocessing fitted within each training fold. Save patient/fold assignments and source checksums. This is patient-disjoint internal development evaluation; it is not external or prospective validation.

Compare:

1. Training-fold event prevalence.
2. Current reference score as a predictor of the same future endpoint, with any fitted mapping trained only in that fold.
3. A simple physiological trend/extrapolation baseline, explicitly identified as a rule output rather than a calibrated probability.
4. Snapshot-only Random Forest.
5. Temporal Logistic Regression, Decision Tree, Random Forest and XGBoost.

Select the provisional temporal candidate by highest mean fold average precision, then lowest Brier score, then name. Fixed model settings are recorded in `config/forecast_training.json`; there is no post-result hyperparameter search. The first simulation advisory threshold is fixed at 0.5 before results and is not a clinical action threshold. Report whether the selected model actually improves on snapshot and simple baselines; selection alone does not establish improvement.

Report average precision (area under the precision-recall curve using the average-precision convention), Brier score, log loss, calibration bins, precision and recall. For workflow interpretation also report event detection, missed events, warning lead time and false alert episodes per eligible patient-hour, with a documented 30-minute alert cooldown and patient-level uncertainty. State the denominator and treatment of repeated positive windows. Any matched-alert-burden operating-point exploration using pooled out-of-fold predictions is descriptive development analysis, not unbiased held-out validation.

## Runtime architecture

The Vitals Agent validates observations. The Patient Risk Agent retains its current urgency output and separately produces the future forecast from available history. The Coordinator keeps the two meanings separate: a forecast above threshold requests staff review, without replacing or lowering current reference urgency. Lack of history is shown as unavailable, not zero probability. Missing/invalid inputs and model errors retain explicit statuses. Staff retain final control; the simulation does not initiate treatment.

Persist the forecast endpoint/feature versions, prediction time, evaluation time, horizon, probability, threshold, model version, source observation batches and explanatory status. The dashboard displays current urgency and future warning probability separately. Lab request states continue to be handled independently.

## Reproducibility and remaining validation

Keep v1/v2 datasets, model artifacts and benchmark results unchanged. Generate the temporal dataset and train with separate commands/output paths. Verify leakage boundaries, endpoint timing, censoring, deterministic rebuilds, model reloads, database migration, safe failure handling, duplicate processing and dashboard staff review. A separate simulator-regime stress study and clinical validation are not implied by successful internal development evaluation.

Relevant methodological precedents: [DyniEWS versus snapshot NEWS](https://pubmed.ncbi.nlm.nih.gov/33181231/) and [prediction of future warning-system alerts](https://www.nature.com/articles/s41598-022-15877-1). These studies support the framing, not the validity of this synthetic generator or its chosen horizon.
