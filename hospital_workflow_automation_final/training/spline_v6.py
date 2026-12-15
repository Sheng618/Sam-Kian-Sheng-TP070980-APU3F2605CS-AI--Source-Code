"""Refit the released F0 Spline V6 candidate using synthetic development windows only.

Run from the release root with python -m training.spline_v6. This standalone
version retains the original feature order, patient folds and warning replay.
It does not recreate or use any independent evaluation cohort.
"""

import argparse
import hashlib
import io
import json
from collections import defaultdict
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, SplineTransformer, StandardScaler
from threadpoolctl import threadpool_limits

from core import forecast_pipeline as fp
from core.forecast_features import ENDPOINT_VERSION, FEATURE_VERSION, TEMPORAL_FEATURES
from core.urgency_reference import CONSCIOUSNESS


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "training/data/spline_v6"
RELEASE = ROOT / "outputs/model_training/forecast_spline_v6"
SPEC = {"feature_set": "F0", "selector": "all", "family": "spline_LR", "parameters": {"C": 0.1}}
# Reference hashes from the frozen candidate package and the original candidate
# score vectors in development_oof.json and development_packages.json (float64 LE).
MODEL_SHA = "85e9aa6aa92a71b54dee616a284dcef60d5a59ac8b3457e3a3b53054636696a0"
OOF_SHA = "9b2edc171c1adb667411eb1a5c6ce6dc4d88eeab152ec4a1e80ec5d758dbda4a"
REFIT_SHA = "5be059ec67ff63c3a4be249aa457d76b77ddddefdbd864d5c3336da6cfd2d625"


def read_data():
    inputs = json.loads((RELEASE / "freeze.json").read_text(encoding="utf-8"))["input_sha256"]
    for name in ("development_windows.jsonl", "partitions.json"):
        original = "outputs/evaluation/forecast_representation_v4_20261105/cohort/" + name
        with (DATA / name).open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != inputs[original]:
                raise ValueError(f"{name} differs from the frozen training input")

    parts = json.loads((DATA / "partitions.json").read_text(encoding="utf-8"))
    folds = {p["patient_id"]: p["outer_fold"] for p in parts if p["role"] == "outer_validation"}
    features, labels, patients = [], [], []
    groups = defaultdict(list)
    with (DATA / "development_windows.jsonl").open(encoding="utf-8") as f:
        for i, line in enumerate(f):
            row = json.loads(line)
            features.append(row["features"])
            labels.append(row["target"])
            patients.append(row["patient_id"])
            at = fp.timestamp(row["prediction_as_of"]).timestamp()
            event = fp.timestamp(row["event_at"]).timestamp() if row["target"] else None
            groups[(row["patient_id"], row["encounter_id"])].append((at, i, event))

    counts = len(folds), len(set(patients)), len(labels), sum(labels)
    if counts != (2560, 2392, 61034, 3770) or set(folds.values()) != {0, 1, 2}:
        raise ValueError(f"Unexpected patient or window counts: {counts}")
    X = pd.DataFrame(features, columns=list(TEMPORAL_FEATURES))
    y = np.asarray(labels, dtype=np.int64)
    outer = np.asarray([folds[patient] for patient in patients])
    return X, y, outer, groups


def pipeline():
    numeric = [c for c in TEMPORAL_FEATURES if c not in ("consciousness", "supplemental_oxygen")]
    splines = SplineTransformer(
        n_knots=3, degree=2, knots="quantile", include_bias=False,
        extrapolation="constant", handle_missing="error",
    )
    numeric_transform = Pipeline([("splines", splines), ("scale", StandardScaler())])
    encoder = OneHotEncoder(categories=[list(CONSCIOUSNESS)], handle_unknown="error", sparse_output=False)
    preprocess = ColumnTransformer([
        ("numeric", numeric_transform, numeric),
        ("consciousness", encoder, ["consciousness"]),
        ("oxygen", "passthrough", ["supplemental_oxygen"]),
    ])
    classifier = LogisticRegression(C=SPEC["parameters"]["C"], max_iter=3000, random_state=20260919)
    return Pipeline([("preprocess", preprocess), ("classifier", classifier)])


def replay(groups, scores):
    """Replay each threshold independently with a 30-minute encounter cooldown."""
    grid = np.r_[np.linspace(0, 1, 201), np.inf]  # Last option disables warnings.
    early, detected, false = (np.zeros(len(grid), dtype=int) for _ in range(3))
    events = 0
    for windows in groups.values():
        events += any(event is not None for _, _, event in windows)
        last = np.full(len(grid), -np.inf)
        lead = np.full(len(grid), -np.inf)
        for at, index, event in sorted(windows):
            alert = (scores[index] >= grid) & (at - last >= 1800)
            last[alert] = at
            if event is None:
                false += alert
            else:
                lead[alert] = np.maximum(lead[alert], (event - at) / 60)
        detected += np.isfinite(lead)
        early += lead >= 15
    hours = len(scores) * 5 / 60
    points = [
        {
            "threshold": float(t) if np.isfinite(t) else None,
            "forecastable_events": events,
            "detected_events": int(detected[i]),
            "detected_at_least_15_minutes": int(early[i]),
            "false_alert_episodes": int(false[i]),
            "false_alerts_per_100_eligible_hours": 100 * int(false[i]) / hours,
        }
        for i, t in enumerate(grid)
    ]
    # Prefer early detections, then total detections, then fewer false alerts.
    best = max(
        np.flatnonzero(false * 100 <= 5 * hours),
        key=lambda i: (early[i], detected[i], -false[i], grid[i]),
    )
    return points[best], points


def score_hash(values):
    return hashlib.sha256(np.asarray(values, dtype="<f8").tobytes()).hexdigest()


def train(output):
    if output.exists():
        raise FileExistsError(f"Select a new directory with --output. Already exists: {output}")
    X, y, outer, groups = read_data()
    oof = np.full(len(y), np.nan)
    for fold in range(3):
        fit, valid = np.flatnonzero(outer != fold), np.flatnonzero(outer == fold)
        model = fp.fit_checked(pipeline(), X.iloc[fit], y[fit])
        oof[valid] = fp.probabilities(model, X.iloc[valid])
        print(f"Fold {fold + 1}/3: {len(valid):,} held-out development windows", flush=True)
    if not np.isfinite(oof).all():
        raise ValueError("Incomplete out-of-fold predictions")
    selected, points = replay(groups, oof)
    reference = json.loads((RELEASE / "model_freeze.json").read_text(encoding="utf-8"))
    expected = reference["thresholds"]["candidate"]
    if any(value != expected[key] for key, value in selected.items()):
        raise ValueError(f"Threshold replay differs from the frozen result: {selected}")

    model = fp.fit_checked(pipeline(), X, y)
    scores = fp.probabilities(model, X)
    # Deserialize only the exact trusted release and our own in-memory refit.
    original = (RELEASE / "candidate.joblib").read_bytes()
    if hashlib.sha256(original).hexdigest() != MODEL_SHA:
        raise ValueError("The released Spline V6 artifact failed its integrity check")
    released = joblib.load(io.BytesIO(original))["model"]
    baseline = fp.probabilities(released, X)
    np.testing.assert_allclose(scores, baseline, rtol=0, atol=1e-8)
    package = {
        "schema_version": 1, "model": model, "features": list(TEMPORAL_FEATURES),
        "feature_version": FEATURE_VERSION, "endpoint_version": ENDPOINT_VERSION,
        "arm": "candidate", "spec": SPEC, "offline_only": True,
    }
    stream = io.BytesIO()
    joblib.dump(package, stream)
    payload = stream.getvalue()
    restored = joblib.load(io.BytesIO(payload))["model"]
    np.testing.assert_array_equal(scores, fp.probabilities(restored, X))
    summary = {
        "development_windows": len(X), "features": len(X.columns),
        "selected_on_out_of_fold_predictions": selected,
        "max_abs_probability_difference_from_release": float(np.max(np.abs(scores - baseline))),
        "exact_original_oof_scores": score_hash(oof) == OOF_SHA,
        "exact_original_refit_scores": score_hash(scores) == REFIT_SHA,
        "model_bytes_match_release": hashlib.sha256(payload).hexdigest() == MODEL_SHA,
    }
    output.mkdir(parents=True, exist_ok=False)
    (output / "candidate.joblib").write_bytes(payload)
    for name, data in (("summary", summary), ("threshold_sweep", points)):
        (output / f"{name}.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    np.save(output / "oof_scores.npy", oof, allow_pickle=False)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "training/runs/spline_v6")
    with threadpool_limits(limits=2):
        train(parser.parse_args().output)
