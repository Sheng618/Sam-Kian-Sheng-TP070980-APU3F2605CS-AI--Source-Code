"""Patient-grouped development experiment and fail-closed synthetic forecasting adapter.

Only locally generated, trusted joblib files may be loaded. The adjacent checksum
detects accidental changes; it is not a signature or a sandbox for untrusted pickle.
"""

import hashlib
import json
import math
import os
import warnings
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, log_loss, precision_score, recall_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.tree import DecisionTreeClassifier
from xgboost import XGBClassifier

from core.forecast_features import (
    ENDPOINT_VERSION,
    FEATURE_VERSION,
    SNAPSHOT_FEATURES,
    TEMPORAL_FEATURES,
    build_window,
)
from core.ml_pipeline import environment
from core.urgency_reference import CONSCIOUSNESS, NUMERIC_BOUNDS, _component

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODEL = ROOT / "outputs/model_training/forecast_v1/selected_model.joblib"
SELECTION = "mean_fold_average_precision_then_brier_then_name"
CALIBRATION = "uncalibrated synthetic event probability"
LEARNED = (
    "snapshot_random_forest",
    "temporal_logistic_regression",
    "temporal_decision_tree",
    "temporal_random_forest",
    "temporal_xgboost",
)
TEMPORAL_CANDIDATES = tuple(name for name in LEARNED if name.startswith("temporal_"))
SOURCE_FILES = ("core/forecast_features.py", "core/urgency_reference.py", "core/forecast_pipeline.py")


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(
        json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8"
    )


def write_jsonl(path, rows):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(
        "".join(json.dumps(row, sort_keys=True, allow_nan=False) + "\n" for row in rows), encoding="utf-8"
    )


def validate_config(config):
    if config.get("dataset_version") != "forecast_v1" or config.get("selection") != SELECTION:
        raise ValueError("Forecast dataset/selection contract mismatch")
    if config.get("threshold") != 0.5 or config.get("cooldown_minutes") != 30:
        raise ValueError("Initial policy is fixed at threshold 0.5 and cooldown 30 minutes")
    if config.get("cv_folds") != 3 or config.get("prediction_cadence_minutes") != 5:
        raise ValueError("Forecast v1 requires three folds and five-minute eligible exposure")
    if set(config.get("models", {})) != {"logistic_regression", "decision_tree", "random_forest", "xgboost"}:
        raise ValueError("All four prespecified temporal candidates are required")
    if type(config.get("random_state")) is not int or type(config.get("bootstrap_replicates")) is not int:
        raise ValueError("Integer seed and bootstrap count required")
    if config["bootstrap_replicates"] < 1:
        raise ValueError("At least one patient bootstrap replicate required")


def validate_features(features):
    if not isinstance(features, dict) or set(features) != set(TEMPORAL_FEATURES):
        raise ValueError("Forecast feature allowlist mismatch")
    for key, value in features.items():
        if key == "consciousness":
            if value not in CONSCIOUSNESS:
                raise ValueError("Invalid consciousness feature")
        elif key == "supplemental_oxygen":
            if type(value) is not bool:
                raise ValueError("Oxygen must be a boolean")
        elif isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"Nonfinite or nonnumeric feature: {key}")
        elif key in NUMERIC_BOUNDS and not NUMERIC_BOUNDS[key][0] <= value <= NUMERIC_BOUNDS[key][1]:
            raise ValueError(f"Out-of-range snapshot feature: {key}")


def timestamp(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Timezone-aware timestamps required")
    return parsed


def load_development(dataset):
    """The reserved split is never opened, including for verification or class counts."""
    dataset = Path(dataset)
    manifest = json.loads((dataset / "manifest.json").read_text(encoding="utf-8"))
    if (
        manifest.get("dataset_version") != "forecast_v1"
        or manifest.get("feature_version") != FEATURE_VERSION
        or manifest.get("endpoint_version") != ENDPOINT_VERSION
        or manifest.get("temporal_features") != list(TEMPORAL_FEATURES)
        or manifest.get("synthetic_only") is not True
        or manifest.get("horizon_minutes") != 30
    ):
        raise ValueError("Forecast manifest contract mismatch")
    for name in (
        "core/forecast_features.py",
        "core/urgency_reference.py",
        "scripts/generate_forecast_dataset.py",
    ):
        if manifest.get("source_sha256", {}).get(name) != digest(ROOT / name):
            raise ValueError(f"Dataset source changed: {name}")
    development_ids = set(manifest.get("patient_ids", {}).get("development", []))
    reserved_ids = set(manifest.get("patient_ids", {}).get("reserved_test", []))
    if not development_ids or not reserved_ids or development_ids & reserved_ids:
        raise ValueError("Patient assignments must be nonempty and disjoint")
    path = dataset / "development.jsonl"
    raw = path.read_bytes()
    actual = hashlib.sha256(raw).hexdigest()
    if manifest.get("files", {}).get("development.jsonl") != actual:
        raise ValueError("Development checksum mismatch")
    rows = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    if not rows:
        raise ValueError("Empty development split")
    seen = set()
    for row in rows:
        validate_features(row.get("features"))
        if type(row.get("target")) is not int or row["target"] not in (0, 1):
            raise ValueError("Binary target required")
        if any(not isinstance(row.get(k), str) or not row[k] for k in ("patient_id", "encounter_id")):
            raise ValueError("Patient and encounter identifiers required")
        if row["patient_id"] not in development_ids:
            raise ValueError("Window patient is outside the development assignment")
        key = (row["patient_id"], row["encounter_id"], row["prediction_as_of"])
        if key in seen:
            raise ValueError("Duplicate prediction window")
        seen.add(key)
        as_of = timestamp(row["prediction_as_of"])
        horizon_end = as_of + timedelta(minutes=30)
        if (
            timestamp(row["followup_end"]) < horizon_end
            or timestamp(row["labelled_horizon_end"]) != horizon_end
        ):
            raise ValueError("Censored windows cannot carry a binary target")
        if row.get("feature_version") != FEATURE_VERSION or row.get("endpoint_version") != ENDPOINT_VERSION:
            raise ValueError("Window version mismatch")
        source_times = row.get("source_timestamps", [])
        if len(source_times) < 4 or any(timestamp(value) > as_of for value in source_times):
            raise ValueError("Invalid as-of source timestamps")
        reference = sum(_component(k, row["features"][k]) for k in SNAPSHOT_FEATURES)
        if reference >= 5 or row.get("reference_total") != reference:
            raise ValueError("Incident forecast requires current reference total below five")
        if row["target"]:
            if not row.get("event_at") or not row.get("episode_id"):
                raise ValueError("Positive windows require a forecastable event identifier")
            lead = (timestamp(row["event_at"]) - as_of).total_seconds() / 60
            if not 0 < lead <= 30:
                raise ValueError("Event must fall in (prediction_as_of, prediction_as_of + 30 minutes]")
        elif row.get("event_at") is not None or row.get("episode_id") is not None:
            raise ValueError("Negative target cannot carry an in-horizon event")
    X = pd.DataFrame([row["features"] for row in rows], columns=list(TEMPORAL_FEATURES))
    y = np.array([row["target"] for row in rows], dtype=np.int64)
    if set(y) != {0, 1}:
        raise ValueError("Both outcome classes are required")
    provenance = {
        "dataset_version": "forecast_v1",
        "development_sha256": actual,
        "manifest_sha256": digest(dataset / "manifest.json"),
        "reserved_test_opened": False,
        "development_rows": len(rows),
        "development_patients": len({r["patient_id"] for r in rows}),
        "development_population_summary": manifest.get("development_summary", {}),
        "source_hashes": {name: digest(ROOT / name) for name in SOURCE_FILES},
    }
    return X, y, rows, provenance


def build_pipelines(config):
    validate_config(config)
    seed = config["random_state"]
    params = config["models"]
    estimators = {
        "snapshot_random_forest": RandomForestClassifier(random_state=seed, **params["random_forest"]),
        "temporal_logistic_regression": LogisticRegression(
            random_state=seed, **params["logistic_regression"]
        ),
        "temporal_decision_tree": DecisionTreeClassifier(random_state=seed, **params["decision_tree"]),
        "temporal_random_forest": RandomForestClassifier(random_state=seed, **params["random_forest"]),
        "temporal_xgboost": XGBClassifier(random_state=seed, **params["xgboost"]),
    }
    result = {}
    for name, estimator in estimators.items():
        features = SNAPSHOT_FEATURES if name.startswith("snapshot_") else TEMPORAL_FEATURES
        numeric = [f for f in features if f not in ("consciousness", "supplemental_oxygen")]
        transform = ColumnTransformer(
            [
                ("numeric", StandardScaler(), numeric),
                (
                    "consciousness",
                    OneHotEncoder(
                        categories=[list(CONSCIOUSNESS)], handle_unknown="error", sparse_output=False
                    ),
                    ["consciousness"],
                ),
                ("oxygen", "passthrough", ["supplemental_oxygen"]),
            ],
            remainder="drop",
        )
        result[name] = Pipeline([("preprocess", transform), ("classifier", estimator)])
    return result


def fit_checked(model, X, y):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        model.fit(X, y)
    if caught:
        raise RuntimeError("Fit warning requires review: " + "; ".join(str(item.message) for item in caught))
    return model


def probabilities(model, X):
    if list(X.columns) != list(TEMPORAL_FEATURES):
        raise ValueError("Predict using the ordered forecast feature allowlist")
    classes = list(model.named_steps["classifier"].classes_)
    if set(classes) != {0, 1}:
        raise ValueError("Incomplete binary class mapping")
    values = np.asarray(model.predict_proba(X), dtype=float)
    if (
        values.shape != (len(X), 2)
        or not np.isfinite(values).all()
        or (values < 0).any()
        or (values > 1).any()
        or not np.allclose(values.sum(axis=1), 1, atol=1e-6)
    ):
        raise ValueError("Invalid forecast probabilities")
    return values[:, classes.index(1)]


def extrapolated_alerts(X):
    """Fixed linear extrapolation at five-minute future points; output is an alert, not a probability."""
    predictions = []
    for row in X.to_dict(orient="records"):
        alarm = False
        for minute in range(5, 31, 5):
            projected = dict(row)
            for field, bounds in NUMERIC_BOUNDS.items():
                value = row[field] + row[field + "_slope_per_minute"] * minute
                value = max(bounds[0], min(bounds[1], value))
                projected[field] = round(value, 1) if field == "temperature_c" else round(value)
            if sum(_component(field, projected[field]) for field in SNAPSHOT_FEATURES) >= 5:
                alarm = True
                break
        predictions.append(float(alarm))
    return np.array(predictions)


def window_metrics(y, scores, *, is_probability=True, threshold=0.5):
    predicted = scores >= threshold
    result = {
        "n": len(y),
        "prevalence": float(np.mean(y)),
        "average_precision": float(average_precision_score(y, scores)) if np.any(y) else None,
        "recall": float(recall_score(y, predicted, zero_division=0)),
        "precision": float(precision_score(y, predicted, zero_division=0)),
        "missed_positive_windows": int(np.sum((y == 1) & ~predicted)),
        "threshold": threshold,
        "score_kind": "probability" if is_probability else "binary_alert",
    }
    if not is_probability:
        result.update(brier=None, log_loss=None, ece_10_bins=None, calibration_bins=[])
        return result
    bins, ece = [], 0.0
    for index in range(10):
        low, high = index / 10, (index + 1) / 10
        mask = (scores >= low) & (scores <= high if index == 9 else scores < high)
        count = int(mask.sum())
        rate, mean = (float(np.mean(y[mask])), float(np.mean(scores[mask]))) if count else (None, None)
        if count:
            ece += count / len(y) * abs(rate - mean)
        bins.append(
            {"lower": low, "upper": high, "count": count, "event_rate": rate, "mean_probability": mean}
        )
    result.update(
        brier=float(brier_score_loss(y, scores)),
        log_loss=float(log_loss(y, np.column_stack((1 - scores, scores)), labels=[0, 1])),
        ece_10_bins=ece,
        calibration_bins=bins,
    )
    return result


def episode_metrics(rows, scores, *, threshold=0.5, cooldown_minutes=30, cadence_minutes=5):
    """Event sensitivity over forecastable events only; exposure is eligible windows times cadence.

    One emitted advisory per encounter per cooldown; a false advisory has no
    threshold event within its 30-minute forecast horizon. A later suppressed
    positive window does not retrospectively make an earlier false advisory true.
    """
    grouped = defaultdict(list)
    events = set()
    for row, score in zip(rows, scores, strict=True):
        grouped[(row["patient_id"], row["encounter_id"])].append((row, float(score)))
        if row["target"]:
            events.add((row["patient_id"], row["encounter_id"], row["event_at"]))
    detected, leads, emitted, false = set(), {}, 0, 0
    for group in grouped.values():
        last = None
        for row, score in sorted(group, key=lambda item: timestamp(item[0]["prediction_as_of"])):
            at = timestamp(row["prediction_as_of"])
            if score < threshold or (
                last is not None and (at - last).total_seconds() < cooldown_minutes * 60
            ):
                continue
            last, emitted = at, emitted + 1
            if row["target"]:
                key = (row["patient_id"], row["encounter_id"], row["event_at"])
                detected.add(key)
                leads[key] = max(leads.get(key, 0), (timestamp(row["event_at"]) - at).total_seconds() / 60)
            else:
                false += 1
    hours = len(rows) * cadence_minutes / 60
    return {
        "forecastable_events": len(events),
        "detected_events": len(detected),
        "missed_events": len(events - detected),
        "event_sensitivity": len(detected) / len(events) if events else None,
        "median_detected_event_lead_minutes": float(np.median(list(leads.values()))) if leads else None,
        "alert_episodes": emitted,
        "false_alert_episodes": false,
        "eligible_patient_hours": hours,
        "false_alerts_per_eligible_patient_hour": false / hours if hours else None,
        "cooldown_minutes": cooldown_minutes,
        "threshold": threshold,
    }


def patient_bootstrap(rows, scores, config, *, is_probability=True):
    groups = defaultdict(list)
    for index, row in enumerate(rows):
        groups[row["patient_id"]].append(index)
    patients = list(groups)
    rng = np.random.default_rng(config["random_state"])
    values = defaultdict(list)
    for _ in range(config["bootstrap_replicates"]):
        sample_rows, sample_indices = [], []
        for instance, patient in enumerate(rng.choice(patients, size=len(patients), replace=True)):
            for index in groups[patient]:
                sample_rows.append({**rows[index], "patient_id": f"bootstrap-{instance}"})
                sample_indices.append(index)
        p = scores[sample_indices]
        y = np.array([r["target"] for r in sample_rows])
        values["average_precision"].append(float(average_precision_score(y, p)) if np.any(y) else np.nan)
        if is_probability:
            values["brier"].append(float(brier_score_loss(y, p)))
        event = episode_metrics(sample_rows, p)
        for key in (
            "event_sensitivity",
            "false_alerts_per_eligible_patient_hour",
            "median_detected_event_lead_minutes",
        ):
            values[key].append(event[key] if event[key] is not None else np.nan)
    output = {}
    for key, samples in values.items():
        finite = np.array(samples)[np.isfinite(samples)]
        output[key] = {
            "lower": float(np.quantile(finite, 0.025)) if len(finite) else None,
            "upper": float(np.quantile(finite, 0.975)) if len(finite) else None,
            "valid_replicates": len(finite),
        }
    return {
        "method": "patient percentile bootstrap of development OOF predictions; no model refitting",
        "replicates": config["bootstrap_replicates"],
        "confidence": 0.95,
        "intervals": output,
    }


def cross_validate(X, y, rows, config, progress=print):
    validate_config(config)
    groups = np.array([r["patient_id"] for r in rows])
    splits = list(
        StratifiedGroupKFold(n_splits=3, shuffle=True, random_state=config["random_state"]).split(
            X, y, groups
        )
    )
    assignments = np.full(len(y), -1, dtype=int)
    for number, (training, validation) in enumerate(splits):
        if (
            set(groups[training]) & set(groups[validation])
            or set(y[training]) != {0, 1}
            or set(y[validation]) != {0, 1}
        ):
            raise ValueError("Each fold needs disjoint patients and both outcome classes")
        assignments[validation] = number
    templates = build_pipelines(config)
    names = ["prevalence", "current_score_logistic", "linear_trend_alert", *LEARNED]
    results, predictions = {}, {}
    reference = np.array([r["reference_total"] for r in rows], dtype=float).reshape(-1, 1)
    for name in names:
        oof = np.full(len(y), np.nan)
        fold_metrics = []
        for number, (training, validation) in enumerate(splits):
            if name == "prevalence":
                p = np.full(len(validation), np.mean(y[training]))
            elif name == "current_score_logistic":
                model = fit_checked(
                    LogisticRegression(C=1.0, max_iter=3000), reference[training], y[training]
                )
                p = model.predict_proba(reference[validation])[:, list(model.classes_).index(1)]
            elif name == "linear_trend_alert":
                p = extrapolated_alerts(X.iloc[validation])
            else:
                model = fit_checked(clone(templates[name]), X.iloc[training], y[training])
                p = probabilities(model, X.iloc[validation])
            oof[validation] = p
            metric = window_metrics(y[validation], p, is_probability=name != "linear_trend_alert")
            fold_metrics.append(
                {
                    "fold": number,
                    "training_patients": len(set(groups[training])),
                    "validation_patients": len(set(groups[validation])),
                    "metrics": metric,
                }
            )
            progress(f"{name}: fold {number + 1}/3 AP={metric['average_precision']:.4f}")
        summaries = {}
        for metric in ("average_precision", "brier", "log_loss", "recall", "precision"):
            values = [fold["metrics"][metric] for fold in fold_metrics]
            summaries[metric] = (
                None
                if values[0] is None
                else {"mean": float(np.mean(values)), "sample_sd": float(np.std(values, ddof=1))}
            )
        results[name] = {
            "folds": fold_metrics,
            "fold_summary": summaries,
            "pooled_oof": window_metrics(y, oof, is_probability=name != "linear_trend_alert"),
            "episodes": episode_metrics(rows, oof),
            "patient_bootstrap": patient_bootstrap(
                rows, oof, config, is_probability=name != "linear_trend_alert"
            ),
        }
        predictions[name] = oof
    fold_rows = [
        {
            "patient_id": r["patient_id"],
            "encounter_id": r["encounter_id"],
            "prediction_as_of": r["prediction_as_of"],
            "validation_fold": int(assignments[i]),
        }
        for i, r in enumerate(rows)
    ]
    return results, predictions, fold_rows


def select_candidate(results):
    return min(
        TEMPORAL_CANDIDATES,
        key=lambda name: (
            -results[name]["fold_summary"]["average_precision"]["mean"],
            results[name]["fold_summary"]["brier"]["mean"],
            name,
        ),
    )


def save_bundle(path, model, name, config, provenance):
    path = Path(path)
    bundle = {
        "format_version": 1,
        "features": list(TEMPORAL_FEATURES),
        "endpoint_version": ENDPOINT_VERSION,
        "feature_version": FEATURE_VERSION,
        "classes": [0, 1],
        "name": name,
        "model_version": config["experiment_id"] + ":" + name,
        "pipeline": model,
        "threshold": 0.5,
        "horizon_minutes": 30,
        "lookback_minutes": 30,
        "probability_calibration": CALIBRATION,
        "environment": environment(),
        "provenance": provenance,
        "configuration": config,
        "source_hashes": {source: digest(ROOT / source) for source in SOURCE_FILES},
    }
    joblib.dump(bundle, path, compress=3)
    write_json(
        path.with_suffix(".sha256.json"),
        {"sha256": digest(path), "artifact": path.name, "trusted_local_artifact_only": True},
    )
    return bundle


def load_bundle(path):
    """Fail before deserializing if local checksum, then contract or installed versions differ."""
    path = Path(path)
    sidecar = json.loads(path.with_suffix(".sha256.json").read_text(encoding="utf-8"))
    if sidecar.get("sha256") != digest(path) or sidecar.get("artifact") != path.name:
        raise ValueError("Forecast artifact checksum mismatch")
    bundle = joblib.load(path)
    if not isinstance(bundle, dict) or bundle.get("format_version") != 1:
        raise ValueError("Unsupported forecast artifact")
    expected = {
        "features": list(TEMPORAL_FEATURES),
        "endpoint_version": ENDPOINT_VERSION,
        "feature_version": FEATURE_VERSION,
        "classes": [0, 1],
        "threshold": 0.5,
        "horizon_minutes": 30,
        "lookback_minutes": 30,
        "probability_calibration": CALIBRATION,
    }
    if any(bundle.get(key) != value for key, value in expected.items()):
        raise ValueError("Forecast model contract mismatch")
    if bundle.get("name") not in TEMPORAL_CANDIDATES or not isinstance(bundle.get("model_version"), str):
        raise ValueError("Invalid forecast model identity")
    for source in SOURCE_FILES:
        if bundle.get("source_hashes", {}).get(source) != digest(ROOT / source):
            raise ValueError(f"Forecast implementation changed: {source}")
    installed = environment()
    for package in ("python", "numpy", "pandas", "scikit_learn", "xgboost", "joblib"):
        if bundle.get("environment", {}).get(package) != installed[package]:
            raise ValueError(f"Forecast environment mismatch: {package}")
    if bundle.get("provenance", {}).get("reserved_test_opened") is not False:
        raise ValueError("Expected a development-only model artifact")
    validate_config(bundle.get("configuration", {}))
    return bundle


def predict_history(snapshots, *, as_of, patient_id, encounter_id, model_path=None):
    result = build_window(snapshots, as_of=as_of, patient_id=patient_id, encounter_id=encounter_id)
    result.update(
        probability=None,
        threshold=0.5,
        model_version=None,
        probability_calibration=CALIBRATION,
        evaluated_at=datetime.now(UTC).isoformat(),
        advisory_only=True,
    )
    result.setdefault("label_version", ENDPOINT_VERSION)
    if result["prediction_status"] != "ready":
        return result
    try:
        bundle = load_bundle(model_path or os.environ.get("HWA_FORECAST_MODEL") or DEFAULT_MODEL)
        validate_features(result["features"])
        X = pd.DataFrame([result["features"]], columns=list(TEMPORAL_FEATURES))
        result.update(
            probability=float(probabilities(bundle["pipeline"], X)[0]), model_version=bundle["model_version"]
        )
    except Exception as exc:  # noqa: BLE001 -- persistence records a visible failure, never a guessed probability.
        result.update(
            prediction_status="error",
            reason="Forecast model is missing, incompatible or failed to predict",
            error_type=type(exc).__name__,
        )
    return result
