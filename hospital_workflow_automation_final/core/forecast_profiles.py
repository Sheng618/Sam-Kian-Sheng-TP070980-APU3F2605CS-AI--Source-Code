"""Explicit worker profiles for the legacy forecast and verified synthetic spline."""

import hashlib
import json
import os
from io import BytesIO
from pathlib import Path

FORECAST_PROFILES = ("legacy", "spline-v6")
DEFAULT_FORECAST_PROFILE = "spline-v6"
LEGACY_THRESHOLD = 0.5
SPLINE_THRESHOLD = 0.445
SPLINE_MODEL_VERSION = "forecast_spline_validation_v6:f0_spline_lr"
DEFAULT_SPLINE_PACKAGE = Path(__file__).resolve().parents[1] / "outputs/model_training/forecast_spline_v6"

_SPLINE_HASH = "85e9aa6aa92a71b54dee616a284dcef60d5a59ac8b3457e3a3b53054636696a0"
_MODEL_FREEZE_HASH = "a16ebc058aa106a1d3aacd9dcff91e20563fb26b803653bcdc9b8c68b77938f7"
_PREPARATION_HASH = "7684fc8bb2ab377a9b57018bc823c1ae3e3bbea9182cba3765cf8895aee5cb08"
_ENVIRONMENT_KEYS = ("python", "numpy", "pandas", "scikit_learn", "xgboost", "joblib")


class ForecastProfileError(ValueError):
    """The requested worker forecast profile cannot be enabled."""


def allowed_forecast_threshold(model_version, threshold):
    """Accept the exact policy for saved forecasts regardless of active worker profile."""
    expected = SPLINE_THRESHOLD if model_version == SPLINE_MODEL_VERSION else LEGACY_THRESHOLD
    return type(threshold) in (int, float) and threshold == expected


def _verified_bytes(path, expected):
    try:
        content = path.read_bytes()
    except OSError as error:
        raise ForecastProfileError(f"Cannot read required spline-v6 package file {path}") from error
    if hashlib.sha256(content).hexdigest() != expected:
        raise ForecastProfileError(f"Checksum mismatch for spline-v6 package file {path}")
    return content


def _load_spline_predictor(directory):
    candidate = _verified_bytes(directory / "candidate.joblib", _SPLINE_HASH)
    frozen = json.loads(_verified_bytes(directory / "model_freeze.json", _MODEL_FREEZE_HASH))
    preparation = json.loads(_verified_bytes(directory / "freeze.json", _PREPARATION_HASH))
    policy = frozen["thresholds"]["candidate"]
    if (
        frozen["stage"] != "models_frozen_before_validation"
        or frozen["preparation_sha256"] != _PREPARATION_HASH
        or frozen["files"]["models/candidate.joblib"] != _SPLINE_HASH
        or policy["policy_state"] != "active"
        or policy["threshold"] != SPLINE_THRESHOLD
    ):
        raise ForecastProfileError("Approved spline-v6 package and frozen policy do not match")

    try:
        import joblib
        import pandas as pd

        from core import forecast_pipeline as fp
    except ImportError as error:
        raise ForecastProfileError(f"Cannot import spline-v6 model dependencies ({error})") from error

    environment = fp.environment()
    for name in _ENVIRONMENT_KEYS:
        expected = preparation["environment"][name]
        if environment[name] != expected:
            raise ForecastProfileError(
                f"Spline-v6 requires {name} {expected}. Installed version is {environment[name]}"
            )
    for source in (*fp.SOURCE_FILES, "core/ml_pipeline.py"):
        if fp.digest(fp.ROOT / source) != preparation["source_sha256"].get(source):
            raise ForecastProfileError(f"Spline-v6 forecasting source {source} differs from the freeze")

    # Deserialize the same trusted bytes that passed the checksum check.
    try:
        bundle = joblib.load(BytesIO(candidate))
    except Exception as error:
        raise ForecastProfileError(
            f"Cannot load approved spline-v6 package ({type(error).__name__})"
        ) from error
    expected_metadata = {
        "schema_version": 1,
        "arm": "candidate",
        "offline_only": True,
        "spec": preparation["config"]["candidate"],
        "features": list(fp.TEMPORAL_FEATURES),
        "feature_version": fp.FEATURE_VERSION,
        "endpoint_version": fp.ENDPOINT_VERSION,
    }
    if (
        not isinstance(bundle, dict)
        or set(bundle) != expected_metadata.keys() | {"model"}
        or any(bundle[key] != expected for key, expected in expected_metadata.items())
    ):
        raise ForecastProfileError(
            "Spline-v6 package does not match the approved feature and endpoint contract"
        )
    model = bundle["model"]

    def predict(snapshots, *, as_of, patient_id, encounter_id):
        result = fp.build_window(snapshots, as_of=as_of, patient_id=patient_id, encounter_id=encounter_id)
        if result["prediction_status"] != "ready":
            return result
        fp.validate_features(result["features"])
        frame = pd.DataFrame([result["features"]], columns=list(fp.TEMPORAL_FEATURES))
        return {
            **result,
            "probability": float(fp.probabilities(model, frame)[0]),
            "threshold": SPLINE_THRESHOLD,
            "model_version": SPLINE_MODEL_VERSION,
        }

    return predict


def load_forecast_predictor(profile, package=None):
    """Resolve the profile before opening the worker database."""
    if profile == "legacy":
        if package is not None:
            raise ForecastProfileError("--forecast-package requires --forecast-profile spline-v6")
        return None  # Preserve the default legacy predictor and its model path override.
    if profile != "spline-v6":
        raise ForecastProfileError(f"Unknown forecast profile {profile}")
    if os.environ.get("HWA_FORECAST_MODEL"):
        raise ForecastProfileError("Unset HWA_FORECAST_MODEL before selecting the spline-v6 forecast profile")
    return _load_spline_predictor(Path(package) if package is not None else DEFAULT_SPLINE_PACKAGE)
