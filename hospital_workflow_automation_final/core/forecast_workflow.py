"""Separate advisory policy for a simulated future event, never a current urgency."""

import hashlib
import json
import math
from datetime import datetime

from core.events import utcnow
from core.forecast_profiles import LEGACY_THRESHOLD, allowed_forecast_threshold
from core.simulation_context import forecast_window

FORECAST_STATUSES = frozenset(
    {
        "ready",
        "insufficient_history",
        "insufficient_data",
        "invalid_input",
        "out_of_scope",
        "not_at_risk",
        "error",
    }
)
MAX_QUEUE_AGE_MINUTES = 5


def assess_forecast(event, context, predictor=None):
    from core.forecast_features import ENDPOINT_VERSION, FEATURE_VERSION

    history = context["forecast"]
    as_of, evaluated_wall_at = history["prediction_as_of"], utcnow()
    simulation = history.get("simulation")
    evaluated_at = simulation["clinical_evaluated_at"] if simulation else evaluated_wall_at
    result = {
        "prediction_status": "error",
        "probability": None,
        "threshold": LEGACY_THRESHOLD,
        "horizon_minutes": 30,
        "lookback_minutes": 30,
        "prediction_as_of": as_of,
        "evaluated_at": evaluated_at,
        "patient_id": event.patient_id,
        "encounter_id": event.encounter_id,
        "source_event_id": history["source_event_id"],
        "source_event_ids": [],
        "source_observation_ids": [],
        "source_timestamps": [],
        "features": None,
        "model_version": None,
        "feature_version": FEATURE_VERSION,
        "endpoint_version": ENDPOINT_VERSION,
        "advisory_only": True,
        "probability_calibration": "uncalibrated synthetic event probability",
    }
    if simulation:
        result.update(
            simulation_run_id=simulation["run_id"],
            simulation_tick=simulation["tick"],
            evaluated_wall_at=evaluated_wall_at,
            wall_source_received_at=history["wall_source_received_at"],
        )
    queue_age = (
        datetime.fromisoformat(evaluated_wall_at)
        - datetime.fromisoformat(history.get("wall_source_received_at", as_of))
    ).total_seconds() / 60
    if not 0 <= queue_age <= MAX_QUEUE_AGE_MINUTES:
        result.update(
            prediction_status="insufficient_data",
            reason="Submission is outside the five-minute live processing window; submit fresh readings",
        )
        return result
    try:
        window = forecast_window(history, patient_id=event.patient_id, encounter_id=event.encounter_id)
        result.update(window)
        result["source_event_ids"] = result["source_observation_ids"]
        if window["prediction_status"] != "ready":
            return result
        if predictor is None:
            from core.forecast_pipeline import predict_history

            predictor = predict_history
        prediction = predictor(
            history["snapshots"],
            as_of=as_of,
            patient_id=event.patient_id,
            encounter_id=event.encounter_id,
        )
        if not isinstance(prediction, dict) or prediction.get("prediction_status") not in {"ready", "error"}:
            raise ValueError("Ready history requires a forecast or an explicit model failure")
        for key in (
            "features",
            "reference",
            "source_observation_ids",
            "source_timestamps",
            "feature_version",
            "endpoint_version",
            "horizon_minutes",
            "lookback_minutes",
        ):
            if key in prediction and prediction[key] != window[key]:
                raise ValueError("Model response changed the validated history contract")
        probability = prediction.get("probability")
        if prediction["prediction_status"] == "ready":
            model_version = prediction.get("model_version")
            threshold = prediction.get("threshold", LEGACY_THRESHOLD)
            if (
                type(probability) not in (int, float)
                or not math.isfinite(probability)
                or not 0 <= probability <= 1
                or not isinstance(model_version, str)
                or not model_version.strip()
                or not allowed_forecast_threshold(model_version, threshold)
            ):
                raise ValueError("Invalid forecast model output")
            result.update(
                prediction_status="ready",
                probability=probability,
                model_version=model_version,
                threshold=threshold,
                reason=None,
            )
        else:
            if probability is not None:
                raise ValueError("Unavailable forecast cannot carry a probability")
            result.update(
                prediction_status="error",
                probability=None,
                reason="Forecast unavailable; check the model and data history",
            )
    except Exception as error:  # noqa: BLE001 -- retain safe explicit model failure.
        result.update(
            prediction_status="error",
            probability=None,
            model_version=None,
            error_type=type(error).__name__,
            reason="Forecast unavailable; check the model and data history",
        )
    # These values come from the persisted source, never a client or model clock.
    result.update(
        prediction_as_of=as_of,
        evaluated_at=evaluated_at,
        patient_id=event.patient_id,
        encounter_id=event.encounter_id,
        source_event_id=history["source_event_id"],
        advisory_only=True,
        source_event_ids=result["source_observation_ids"],
    )
    return result


def forecast_alert_policy(result):
    """A forecast only requests review; the independent present-state policy remains authoritative."""
    if result["prediction_status"] != "ready" or result["probability"] < result["threshold"]:
        return None
    signature = hashlib.sha256(
        json.dumps(
            {
                "kind": "forecast_review",
                "model_version": result["model_version"],
                "endpoint_version": result["endpoint_version"],
                "threshold": result["threshold"],
                "horizon_minutes": result["horizon_minutes"],
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    return {
        "kind": "review",
        "urgency": None,
        "signature": signature,
        "indicator": "Future simulated warning probability reached the advisory review threshold",
        "required_action": "Review recent readings and the future forecast; retain the current urgency assessment.",
        "evidence": result,
    }
