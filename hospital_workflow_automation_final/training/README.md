# Retrain the supplied models

The application runs with the three fitted models in `outputs/model_training/`. Use the steps below to reproduce training separately. All patient records in these experiments are synthetic.

## Setup

Extract the ZIP to a short path and open PowerShell in `hospital_workflow_automation_final`, beside the main README. Use 64-bit Python 3.14.6. If the [application environment](../docs/Installation.md) already exists, skip the first command. Training uses Python only, so you can leave the web application and worker stopped.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r training/requirements.txt
.\.venv\Scripts\python.exe -m pip check
```

The requirements include the application's pinned Python packages and Matplotlib for the classification charts. Run any of the following experiments independently. Each command uses a new output directory under `training/runs/`. For a repeat run, change the last directory name on the command line. Leave the supplied models and data in place.

## 1. Current urgency

```powershell
.\.venv\Scripts\python.exe -m scripts.train_models --output training/runs/pilot_v2
```

The [original trainer](../scripts/train_models.py) reads [6,400 training records](../data/pilot_v2/processed/train.jsonl) with seven physiological inputs and a four-class synthetic urgency label. The [configuration](../config/training_baseline.json) fixes five stratified folds. Compare the new `comparison.md` and `selected_model.json` with the [original comparison](../outputs/model_training/pilot_v2_baseline_v1/comparison.md). The expected selection is Random Forest, with mean macro-F1 of 0.9930 and pooled accuracy of 0.9966. The fitted pipeline is in `models/random_forest.joblib` inside the new run.

## 2. Spline V6 forecast

```powershell
.\.venv\Scripts\python.exe -m training.spline_v6 --output training/runs/spline_v6
```

The [standalone training script](spline_v6.py) uses [61,034 development windows](data/spline_v6/development_windows.jsonl) and the original [patient fold assignments](data/spline_v6/partitions.json). Of 2,560 assigned patients, 2,392 contributed eligible windows. Each row has 24 model features and a binary target for the first High or Critical reference event within 30 minutes. Identifiers, timestamps and event metadata support splitting and scoring. Only the feature columns enter the estimator.

The script reproduces the candidate fitting step from the research experiment. It checks input hashes, refits three patient-separated folds, selects a threshold from out-of-fold scores and fits the final model on all development windows. It compares the refit probabilities with the supplied, checksum-verified model. It saves the new `candidate.joblib`, `oof_scores.npy`, `threshold_sweep.json` and `summary.json`.

Check for a threshold of **0.445**, 301 of 699 events detected, 171 detected at least 15 minutes early, and 4.306 false warnings per 100 eligible patient-hours. The report's 4.119 figure comes from a separate evaluation cohort. See [Model evaluation](../evaluation/Model_Evaluation.md) for that comparison. Small floating-point differences on other CPUs can affect exact hashes.

## 3. Legacy forecast

```powershell
.\.venv\Scripts\python.exe -m scripts.train_forecast_models --output training/runs/forecast_v1
```

The [original trainer](../scripts/train_forecast_models.py) reads [15,602 development windows](../data/forecast_v1/development.jsonl) from 609 patients. It uses the [legacy configuration](../config/forecast_training.json) and three patient-grouped folds. Check `comparison.md` and `selected_model.json` for temporal logistic regression with mean fold average precision of 0.3592. The new pipeline is in `selected_model.joblib`. This is the earlier model used by the application's legacy profile.

## Scope and integrity

The JSON Lines files contain one record per line. Each experiment reads its own training inputs. The training programs use the original manifests and frozen reference files to check the datasets. The [release checksums](../SHA256SUMS.txt) cover all files supplied in this ZIP except the checksum list itself.

The original experiment manifests also name historical files and reserved splits. The ZIP excludes reserved test records, independent evaluation cohorts, raw simulator histories and unrelated research runs. The legacy dataset generator is included because its source hash is verified during training. No data regeneration is required. These runs reproduce internal development results and do not establish clinical effectiveness.
