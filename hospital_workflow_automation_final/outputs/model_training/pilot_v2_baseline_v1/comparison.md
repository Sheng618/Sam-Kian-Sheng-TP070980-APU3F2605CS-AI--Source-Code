# Initial model comparison: pilot_v2

Experiment: `pilot_v2_baseline_v1`. Selected development candidate: **Random forest**.

All results below use 6,400 training records and 5 identical stratified validation folds. The reserved test split and all-patient audit file were not opened. Settings were fixed before this run; no tuning or calibration was performed.

## Comparison

Selection uses mean fold macro-F1 among the four learned candidates, then critical recall, lower log loss and name for exact ties. Fold SD measures variation across these folds and is not a confidence interval.

| Method | Mean fold macro-F1 +/- SD | OOF accuracy | OOF critical recall | Critical to low/medium | OOF log loss |
|---|---:|---:|---:|---:|---:|
| Reference rule | 1.0000 +/- 0.0000 | 1.0000 | 1.0000 | 0 / 1334 | 0.0000 |
| Majority class | 0.1748 +/- 0.0001 | 0.5377 | 0.0000 | 1334 / 1334 | 16.6646 |
| Logistic regression | 0.8288 +/- 0.0181 | 0.8850 | 0.9655 | 0 / 1334 | 0.3467 |
| Decision tree | 0.9782 +/- 0.0051 | 0.9892 | 0.9895 | 0 / 1334 | 0.0888 |
| Random forest | 0.9930 +/- 0.0033 | 0.9966 | 1.0000 | 0 / 1334 | 0.0435 |
| XGBoost | 0.9923 +/- 0.0049 | 0.9961 | 0.9970 | 0 / 1334 | 0.0255 |

![Model comparison](charts/model_comparison.png)

## Interpretation

The reference rule defines the synthetic labels, so its perfect agreement is expected. Learned-model scores measure how closely each model reproduces that rule on this generated distribution. They do not establish clinical accuracy, future patient-risk prediction or superiority over the reference rule.

The selected candidate has been refitted on all training records and saved with its preprocessing. Selection on these development folds can introduce optimism; the reserved test set remains available for a later frozen evaluation. The weaker candidates and their failures are retained rather than removed from the report.

All probabilities are uncalibrated. `metrics.json` includes per-class metrics, pooled multiclass Brier score, top-label ECE, all bins, fold variation and batch-amortized timings. The reference rule's confidence is a one-hot encoding of its deterministic result, not estimated clinical uncertainty.

![Confusion matrices](charts/confusion_matrices.png)

![Reliability diagram](charts/reliability.png)

## Saved outputs

- `models/`: all four learned pipelines and the majority baseline, refitted on training data.
- `selected_model.json`: selected model path, decision rule and selection metrics.
- `oof/`: one validation prediction per training patient for each method, with explicit class-ordered probabilities.
- `fold_assignments.jsonl`: shared patient-level validation-fold membership.
- `reload_verification.json`: save/reload probability-equality checks on training-derived smoke cases.
- `manifest.json`, `config_snapshot.json`, `data_provenance.json`, `environment.json`: provenance and completion evidence.

## Next implementation stage

Use the saved candidate through the validated prediction command on separate demo snapshots, then connect the Patient Risk Agent to observation events and persisted advisory alerts. The dashboard, notification routing and staff decisions are not implemented by this training command. Review whether further training-only experiments are justified before final model/evaluation freeze.
