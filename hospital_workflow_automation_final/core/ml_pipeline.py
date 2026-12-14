"""Offline baseline training and validated prediction for the synthetic pilot_v2 dataset."""

import hashlib
import json
import platform
import time
import warnings
from collections import Counter
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
import xgboost
from sklearn.base import clone
from sklearn.compose import ColumnTransformer
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, f1_score, log_loss
from sklearn.model_selection import StratifiedKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.tree import DecisionTreeClassifier
from xgboost import XGBClassifier

from core.urgency_reference import CONSCIOUSNESS, FEATURES, LABEL_VERSION, LABELS, score_snapshot

LEARNED = ("logistic_regression", "decision_tree", "random_forest", "xgboost")
NUMERIC = list(FEATURES[:5])
SELECTION = "mean_fold_macro_f1_then_critical_recall_then_log_loss_then_name"
ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def write_jsonl(path, values):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(v, sort_keys=True, allow_nan=False) + "\n" for v in values), encoding="utf-8"
    )


def benchmark_reference(row):
    """Known eligible dataset context only; never use this to invent patient context at runtime."""
    when = "2026-09-11T08:00:00+00:00"
    snapshot = {
        "synthetic": True,
        "age_years": 18,
        "pregnancy_status": "not_pregnant",
        "spo2_scale": "scale_1",
        "prediction_time": when,
        "observation_meta": {
            f: {"status": "valid", "observed_at": when, "available_at": when} for f in FEATURES
        },
        **{f: row[f] for f in FEATURES},
    }
    return score_snapshot(snapshot)


def load_training_data(dataset):
    """Read manifest and training split only. No audit rows or reserved-test file access."""
    dataset = Path(dataset)
    manifest_path = dataset / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("version") != "pilot_v2" or manifest.get("label_version") != LABEL_VERSION:
        raise ValueError("Unsupported dataset/label version")
    if manifest.get("features") != list(FEATURES) or manifest.get("target") != "urgency_label":
        raise ValueError("Feature or target contract mismatch")
    expected_source = manifest.get("source_hashes", {}).get("core/urgency_reference.py")
    if digest(ROOT / "core/urgency_reference.py") != expected_source:
        raise ValueError("Reference scorer changed since dataset generation")
    train_path = dataset / "processed/train.jsonl"
    train_bytes = train_path.read_bytes()
    train_hash = hashlib.sha256(train_bytes).hexdigest()
    if train_hash != manifest["files"]["processed/train.jsonl"]:
        raise ValueError("Training file checksum mismatch")
    rows = [json.loads(line) for line in train_bytes.decode("utf-8").splitlines() if line.strip()]
    if not rows:
        raise ValueError("Training data is empty")
    expected = {"patient_id", "encounter_id", *FEATURES, "urgency_label"}
    patients, encounters, vectors = set(), set(), set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != expected:
            raise ValueError("Unexpected columns; IDs, features and target only")
        for key, seen in (("patient_id", patients), ("encounter_id", encounters)):
            value = row[key]
            if not isinstance(value, str) or not value or value in seen:
                raise ValueError("Unique nonempty patient and encounter IDs required")
            seen.add(value)
        result = benchmark_reference(row)
        if result["prediction_status"] != "ready":
            raise ValueError("Training requires complete, valid core measurements")
        if row["urgency_label"] != result["urgency_label"]:
            raise ValueError("Training label does not match the declared reference")
        vector = tuple(row[f] for f in FEATURES)
        if vector in vectors:
            raise ValueError("Duplicate feature vector in training data")
        vectors.add(vector)
    X = pd.DataFrame([{f: row[f] for f in FEATURES} for row in rows], columns=list(FEATURES))
    y = np.array([LABELS.index(row["urgency_label"]) for row in rows], dtype=np.int64)
    if set(y) != set(range(len(LABELS))):
        raise ValueError("All four classes are required")
    identifiers = [{key: r[key] for key in ("patient_id", "encounter_id")} for r in rows]
    provenance = {
        "dataset_version": "pilot_v2",
        "label_version": LABEL_VERSION,
        "row_count": len(rows),
        "training_sha256": train_hash,
        "dataset_manifest_sha256": digest(manifest_path),
        "reference_scorer_sha256": expected_source,
        "reserved_test_expected_sha256": manifest["files"]["processed/test.jsonl"],
        "reserved_test_opened": False,
        "audit_file_opened": False,
        "class_counts": {label: int(np.sum(y == i)) for i, label in enumerate(LABELS)},
    }
    return X, y, identifiers, provenance


def validate_config(config):
    if config.get("dataset_version") != "pilot_v2" or config.get("label_version") != LABEL_VERSION:
        raise ValueError("Training configuration version mismatch")
    if config.get("selection") != SELECTION or set(config.get("models", {})) != set(LEARNED):
        raise ValueError("Use all four candidates and the declared selection rule")
    if type(config.get("cv_folds")) is not int or config["cv_folds"] < 2:
        raise ValueError("At least two folds required")
    if type(config.get("random_state")) is not int or config["random_state"] < 0:
        raise ValueError("Nonnegative integer seed required")
    if not isinstance(config.get("experiment_id"), str) or not config["experiment_id"]:
        raise ValueError("Experiment ID required")
    for name in LEARNED:
        if "random_state" in config["models"][name]:
            raise ValueError("Set the seed once at experiment level")


def build_pipelines(config):
    validate_config(config)
    seed = config["random_state"]
    estimators = {
        "majority": DummyClassifier(strategy="most_frequent", random_state=seed),
        "logistic_regression": LogisticRegression(
            random_state=seed, **config["models"]["logistic_regression"]
        ),
        "decision_tree": DecisionTreeClassifier(random_state=seed, **config["models"]["decision_tree"]),
        "random_forest": RandomForestClassifier(random_state=seed, **config["models"]["random_forest"]),
        "xgboost": XGBClassifier(random_state=seed, **config["models"]["xgboost"]),
    }

    def pipeline(estimator):
        transform = ColumnTransformer(
            [
                ("numeric", StandardScaler(), NUMERIC),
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
        return Pipeline([("preprocess", transform), ("classifier", estimator)])

    return {name: pipeline(estimator) for name, estimator in estimators.items()}


def probabilities(pipeline, X):
    if list(X.columns) != list(FEATURES):
        raise ValueError("Predict with the ordered feature allowlist only")
    classes = list(pipeline.named_steps["classifier"].classes_)
    if set(classes) != set(range(4)):
        raise ValueError("Saved class mapping is incomplete")
    p = np.asarray(pipeline.predict_proba(X), dtype=np.float64)[:, [classes.index(i) for i in range(4)]]
    if p.shape != (len(X), 4) or not np.isfinite(p).all() or (p < 0).any() or (p > 1).any():
        raise ValueError("Invalid model probabilities")
    if not np.allclose(p.sum(axis=1), 1.0, atol=1e-6):
        raise ValueError("Probabilities do not sum to one")
    return p / p.sum(axis=1, keepdims=True)


def reference_probabilities(X):
    y = [LABELS.index(benchmark_reference(row)["urgency_label"]) for row in X.to_dict(orient="records")]
    return np.eye(4)[y]


def metrics(y, p):
    predicted = p.argmax(axis=1)
    cm = confusion_matrix(y, predicted, labels=range(4))
    report = classification_report(
        y, predicted, labels=range(4), target_names=list(LABELS), zero_division=0, output_dict=True
    )
    confidence = p.max(axis=1)
    correct = predicted == y
    bins, ece = [], 0.0
    for index in range(10):
        lower, upper = index / 10, (index + 1) / 10
        mask = (confidence >= lower) & (confidence <= upper if index == 9 else confidence < upper)
        n = int(mask.sum())
        accuracy = float(correct[mask].mean()) if n else None
        average = float(confidence[mask].mean()) if n else None
        if n:
            ece += n / len(y) * abs(accuracy - average)
        bins.append({"lower": lower, "upper": upper, "count": n, "accuracy": accuracy, "confidence": average})
    critical_count = int(cm[3].sum())
    errors = int(cm[3, :2].sum())
    return {
        "accuracy": float(accuracy_score(y, predicted)),
        "macro_f1": float(f1_score(y, predicted, labels=range(4), average="macro", zero_division=0)),
        "weighted_f1": float(f1_score(y, predicted, average="weighted", zero_division=0)),
        "critical_recall": float(report["critical"]["recall"]),
        "critical_to_low_or_medium_count": errors,
        "critical_to_low_or_medium_rate": errors / critical_count if critical_count else None,
        "log_loss": float(log_loss(y, p, labels=list(range(4)))),
        "multiclass_brier_unscaled": float(np.mean(np.sum((p - np.eye(4)[y]) ** 2, axis=1))),
        "top_label_ece_10_bins": float(ece),
        "calibration_bins": bins,
        "confusion_matrix": cm.tolist(),
        "per_class": {label: report[label] for label in LABELS},
        "class_order": list(LABELS),
        "n": len(y),
    }


def fit_checked(pipeline, X, y):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        pipeline.fit(X, y)
    if caught:
        raise RuntimeError("Fit warning requires review: " + "; ".join(str(item.message) for item in caught))
    return pipeline


def cross_validate(X, y, identifiers, config, progress=print):
    if min(Counter(y).values()) < config["cv_folds"]:
        raise ValueError("Every class needs at least one validation example per fold")
    folds = list(
        StratifiedKFold(n_splits=config["cv_folds"], shuffle=True, random_state=config["random_state"]).split(
            X, y
        )
    )
    assignment = np.full(len(y), -1, dtype=int)
    for number, (training, validation) in enumerate(folds):
        if set(training) & set(validation) or (assignment[validation] != -1).any():
            raise AssertionError("Invalid fold assignment")
        assignment[validation] = number
    assert (assignment >= 0).all()
    fold_rows = [{**ids, "validation_fold": int(assignment[i])} for i, ids in enumerate(identifiers)]
    candidates = {"reference_rule": None, **build_pipelines(config)}
    results, predictions = {}, {}
    for name, template in candidates.items():
        oof = np.full((len(y), 4), np.nan)
        fold_results = []
        for number, (training, validation) in enumerate(folds):
            start = time.perf_counter()
            fitted = (
                fit_checked(clone(template), X.iloc[training], y[training]) if template is not None else None
            )
            fitted_at = time.perf_counter()
            p = (
                probabilities(fitted, X.iloc[validation])
                if fitted is not None
                else reference_probabilities(X.iloc[validation])
            )
            predicted_at = time.perf_counter()
            oof[validation] = p
            score = metrics(y[validation], p)
            fold_results.append(
                {
                    "fold": number,
                    "train_n": len(training),
                    "validation_n": len(validation),
                    "fit_seconds": fitted_at - start,
                    "batch_prediction_ms_per_row": 1000 * (predicted_at - fitted_at) / len(validation),
                    "metrics": score,
                }
            )
            progress(f"{name}: fold {number + 1}/{len(folds)} macro-F1={score['macro_f1']:.4f}")
        assert np.isfinite(oof).all()
        summaries = {}
        for key in ("accuracy", "macro_f1", "weighted_f1", "critical_recall", "log_loss"):
            values = [r["metrics"][key] for r in fold_results]
            summaries[key] = {"mean": float(np.mean(values)), "sample_sd": float(np.std(values, ddof=1))}
        results[name] = {
            "pooled_oof": metrics(y, oof),
            "fold_summary": summaries,
            "folds": fold_results,
            "fit_seconds_total": sum(r["fit_seconds"] for r in fold_results),
            "mean_batch_prediction_ms_per_row": float(
                np.mean([r["batch_prediction_ms_per_row"] for r in fold_results])
            ),
        }
        predictions[name] = oof
    return results, predictions, fold_rows


def select_candidate(results):
    def key(name):
        score = results[name]["fold_summary"]
        return (
            -score["macro_f1"]["mean"],
            -score["critical_recall"]["mean"],
            score["log_loss"]["mean"],
            name,
        )

    return min(LEARNED, key=key)


def environment():
    return {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "numpy": np.__version__,
        "pandas": pd.__version__,
        "scikit_learn": sklearn.__version__,
        "xgboost": xgboost.__version__,
        "joblib": joblib.__version__,
    }


def refit_and_save(X, y, config, provenance, output, progress=print):
    output = Path(output)
    models = output / "models"
    models.mkdir(parents=True, exist_ok=True)
    smoke = X.iloc[:16].copy()
    checks = {}
    for name, pipeline in build_pipelines(config).items():
        fit_checked(pipeline, X, y)
        expected = probabilities(pipeline, smoke)
        bundle = {
            "format_version": 1,
            "name": name,
            "model_version": config["experiment_id"] + ":" + name,
            "features": list(FEATURES),
            "labels": list(LABELS),
            "label_version": LABEL_VERSION,
            "pipeline": pipeline,
            "provenance": provenance,
            "environment": environment(),
            "configuration": config,
            "probability_calibration": "not calibrated",
        }
        path = models / f"{name}.joblib"
        joblib.dump(bundle, path, compress=3)
        reloaded = load_bundle(path)
        actual = probabilities(reloaded["pipeline"], smoke)
        if not np.array_equal(actual, expected):
            raise AssertionError(f"Model reload predictions changed: {name}")
        checks[name] = {
            "sha256": digest(path),
            "reload_predictions_identical": True,
            "smoke_n": len(smoke),
            "relative_path": f"models/{name}.joblib",
        }
        progress(f"Refitted and reload-verified: {name}")
    write_json(output / "reload_verification.json", checks)
    write_jsonl(output / "smoke_features.jsonl", smoke.to_dict(orient="records"))
    return checks


def load_bundle(path):
    """For trusted locally generated joblib artifacts only."""
    bundle = joblib.load(path)
    if not isinstance(bundle, dict) or bundle.get("format_version") != 1:
        raise ValueError("Unsupported model bundle")
    if (
        bundle.get("features") != list(FEATURES)
        or bundle.get("labels") != list(LABELS)
        or bundle.get("label_version") != LABEL_VERSION
    ):
        raise ValueError("Model feature/class/label-version mismatch")
    if bundle.get("provenance", {}).get("reference_scorer_sha256") != digest(
        ROOT / "core/urgency_reference.py"
    ):
        raise ValueError("Reference scorer differs from the model's training contract")
    saved = bundle.get("environment", {})
    installed = environment()
    for package in ("python", "numpy", "pandas", "scikit_learn", "xgboost", "joblib"):
        if saved.get(package) != installed[package]:
            raise ValueError(f"Model environment mismatch: {package}")
    return bundle


def predict_snapshot(bundle, snapshot):
    reference = score_snapshot(snapshot)
    response = {
        "prediction_status": reference["prediction_status"],
        "urgency_label": None,
        "probabilities": None,
        "model_version": bundle["model_version"],
        "reference_rule_explanation": reference,
        "model_explanation": "not implemented",
        "probability_calibration": "not calibrated",
        "advisory_only": True,
    }
    if reference["prediction_status"] != "ready":
        return response
    X = pd.DataFrame([{f: snapshot[f] for f in FEATURES}], columns=list(FEATURES))
    try:
        p = probabilities(bundle["pipeline"], X)[0]
    except Exception as exc:  # noqa: BLE001 -- adapter returns an explicit observable failure, never a label.
        response.update(prediction_status="error", error_type=type(exc).__name__, reason=str(exc))
        return response
    response["urgency_label"] = LABELS[int(p.argmax())]
    response["probabilities"] = {label: float(p[i]) for i, label in enumerate(LABELS)}
    return response
