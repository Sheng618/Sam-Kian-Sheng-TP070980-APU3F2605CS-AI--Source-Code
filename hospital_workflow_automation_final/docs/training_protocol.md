# Initial model-training protocol

Recorded 11 September 2026, before model comparison. Experiment `pilot_v2_baseline_v1` is a development baseline for synthetic reference-label agreement. It does not evaluate clinical outcomes, select treatment, or deploy a risk agent.

## Data and feature contract

Use only `data/pilot_v2/processed/train.jsonl` (6,400 records). Verify its SHA-256 against the frozen dataset manifest and reject an unexpected schema, duplicate patient/encounter or feature vector, incomplete inputs, unknown labels or disagreement with the specified reference label. The training command never opens `processed/test.jsonl` or the all-patient audit file. It records the expected reserved-test hash from the manifest as metadata only.

The seven X columns are respiratory rate, SpO2, systolic BP, heart rate, temperature, consciousness and supplemental oxygen. Preserve the order in `core.urgency_reference.FEATURES`. IDs and y are excluded from X. Label encoding is explicitly `low=0`, `medium=1`, `high=2`, `critical=3` everywhere, including probabilities, metrics and saved artifacts.

Population eligibility is established by the versioned synthetic dataset contract. The offline reference baseline reconstructs constant eligible context solely to score the seven complete recorded features; it does not load or infer real patient context. Actual snapshot inference later requires the full context and timestamps and uses the existing validation gate.

## Cross-validation and baselines

Use shuffled, seeded five-fold stratified cross-validation on the training population. One encounter per patient and no repeated feature vector have already been enforced. Every patient appears in validation exactly once; all six methods use the same fold assignments. Repeated encounters in future versions require a grouped splitter.

Each learned pipeline fits a numeric StandardScaler and categorical OneHotEncoder within its training fold. Consciousness categories come from the declared schema, not the validation distribution. The oxygen boolean is passed through. There is no imputation, resampling, feature selection, probability calibration or hyperparameter search in this first run. Scaling also remains in the tree pipelines for a consistent saved input transformation.

This follows scikit-learn's guidance on [training-only preprocessing](https://scikit-learn.org/stable/common_pitfalls.html) and its [stratified fold splitter](https://scikit-learn.org/stable/modules/generated/sklearn.model_selection.StratifiedKFold.html).

Compare:

- Majority-class baseline, fitted separately within each training fold.
- Exact reference-rule baseline, using no learned parameters. Perfect agreement is expected because it defines y; it is not evidence of clinical validity.
- Logistic Regression, depth-limited Decision Tree, Random Forest and XGBoost with the fixed parameters in `config/training_baseline.json`. Estimator seeds and CPU thread counts are explicit. XGBoost uses the documented [classifier API](https://xgboost.readthedocs.io/en/stable/python/python_api.html#xgboost.XGBClassifier).

A warning during fitting is recorded and stops the run for investigation rather than being hidden. Failed runs remain marked incomplete and cannot be loaded as completed model runs.

## Metrics and selection

Retain each fold's metrics and all out-of-fold predictions. Report accuracy, macro/weighted F1, per-class precision/recall/F1/support, the confusion matrix in the declared class order, critical-to-low/medium error count and rate, and multiclass log loss. Also report unscaled multiclass Brier score (mean sum of squared class-probability errors, range 0-2) and top-label expected calibration error using ten fixed equal-width confidence bins. The ECE result is descriptive and sensitive to binning; probabilities remain uncalibrated.

Show both pooled out-of-fold metrics and mean/sample-standard-deviation of fold metrics. Fold standard deviation is not a confidence interval. Model choice uses **mean fold macro-F1**, followed by mean critical recall, lower mean log loss and alphabetical model name to resolve exact ties. Only the four learned candidates are eligible; report the baselines separately. This is development selection evidence, not an unbiased final estimate after selection.

Record wall-clock fit and prediction times. Prediction time per row is batch-amortized on validation folds, including pipeline preprocessing; it is not measured event-to-alert latency or a clinical response time.

## Saved artifacts and verification

Refit each learned candidate and the majority baseline on the entire training partition after comparison. Save the complete preprocessing/classifier pipeline, label order, feature order, dataset hash, label version, parameters, library versions and model name together in a joblib bundle. Save the selected candidate's path and metrics. Models are local development artifacts; there is no automatic deployment or application integration.

Verify save/reload probability equality and class mapping on explicit training-derived smoke cases. The prediction command accepts a full synthetic snapshot, applies the existing availability/scope gate, and withholds model probabilities for non-ready inputs. It presents model output and reference-rule reasons in separate fields. Model failure cannot become low urgency.

Only load trusted locally produced joblib artifacts: model persistence uses Python deserialization. Retain the tested environment lock; see [scikit-learn persistence guidance](https://scikit-learn.org/stable/model_persistence.html).

The run directory records config, source/environment/data provenance, folds, metrics, charts, out-of-fold predictions, all pipelines and a completion manifest with file hashes. Existing run directories are rejected. Reusing a run ID with changed settings requires a distinct output and a disclosed protocol revision.

## Boundaries and next stage

The reserved test set stays unused in this stage. Review baseline results and any justified follow-up experiments within the training data. Freeze the final model-selection and evaluation procedure before opening the reserved set. Any later test-driven changes make that evaluation development evidence.

The dataset's `final_evaluation_ready=false` remains unchanged. No real clinical generalisation, model-based explanation, staff usability, API behaviour or end-to-end hospital workflow is established by these scores. Those are separate implementation and evaluation tasks.
