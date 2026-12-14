# Synthetic future-warning development comparison

This experiment forecasts a first simulated high/critical reference state within 30 minutes. It does not predict validated clinical deterioration. All results below use development-only out-of-fold predictions; both reserved test populations remain unopened by this command.

Development: 15,602 eligible windows from 609 patients contributing windows. Three identical patient-grouped folds are shared by every method. Preprocessing and model fitting use the training fold only.

| Method | Mean fold AP | Brier | Recall at 0.5 | Event sensitivity | False alerts / eligible hour | Median lead (minutes) |
|---|---:|---:|---:|---:|---:|---:|
| current_score_logistic | 0.2268 | 0.0464 | 0.0000 | 0.0000 | 0.0000 | N/A |
| linear_trend_alert | 0.1228 | N/A | 0.2417 | 0.4658 | 0.1800 | 10.0000 |
| prevalence | 0.0560 | 0.0528 | 0.0000 | 0.0000 | 0.0000 | N/A |
| snapshot_random_forest | 0.3227 | 0.0444 | 0.0515 | 0.1739 | 0.0138 | 10.0000 |
| temporal_decision_tree | 0.2191 | 0.0510 | 0.1798 | 0.3665 | 0.0785 | 10.0000 |
| temporal_logistic_regression | 0.3592 | 0.0430 | 0.0825 | 0.1801 | 0.0200 | 15.0000 |
| temporal_random_forest | 0.3365 | 0.0437 | 0.0802 | 0.1925 | 0.0169 | 10.0000 |
| temporal_xgboost | 0.3475 | 0.0438 | 0.1489 | 0.2795 | 0.0277 | 15.0000 |

Provisional temporal candidate: **temporal_logistic_regression**, selected using mean_fold_average_precision_then_brier_then_name. Snapshot-only Random Forest is a comparator, not an eligible temporal candidate.
The selected candidate's mean fold AP minus snapshot Random Forest's mean fold AP is +0.0365. This descriptive difference is not a statistical or clinical superiority claim.

## Interpretation and policy

The threshold is fixed at 0.5 before results. The linear trend method emits a binary alert; its output is not a probability and therefore has no Brier/log-loss/calibration value. At-risk exposure is the count of eligible five-minute prediction windows multiplied by five minutes, not total hospital follow-up. Repeated positive windows refer to one incident event per encounter. Event sensitivity includes only events with at least one eligible positive window. A 30-minute cooldown is applied per encounter; a false alert is an emitted alert without an event in its own forecast horizon. Lead time is calculated only for detected events and is not comparable without considering alert burden and misses.

This fixed offline cooldown is a policy simulation. The runtime also suppresses duplicate active staff-review requests; its alert count can differ while a request remains open. Offline episode metrics do not measure staff acknowledgement or runtime service latency.

Population composition and eligible event counts are preserved from the dataset manifest in `data_provenance.json`: {"class_counts": {"0": 14729, "1": 873}, "family_counts": {"fluctuating": 127, "recovering": 88, "stable": 166, "sudden": 93, "worsening": 166}, "patients": 640, "positive_episodes": 161, "windows": 15602}.

`metrics.json` includes calibration bins, fold dispersion, and 100 patient-bootstrap replicates with 95% percentile intervals. The bootstrap resamples patients and their full OOF histories without refitting models; it does not capture model-selection uncertainty. This small bootstrap is a feasibility estimate. No matched-alert-burden superiority analysis was performed.

## Limitations

Probabilities are uncalibrated, simulator-dependent advisory scores. Random patient grouping is internal development evaluation, not temporal, external, prospective or clinical validation. No interventions are simulated; observed threshold crossings are not independently adjudicated outcomes. Simulator regimes and model settings were fixed before this comparison. The reserved test set remains for a later prespecified evaluation; a separate simulator-regime stress test is still needed.
