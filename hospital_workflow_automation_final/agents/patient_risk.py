import os
from pathlib import Path

from core.events import AgentError, AgentResult, utcnow
from core.forecast_workflow import assess_forecast
from core.risk_workflow import followup, identity
from core.urgency_reference import score_snapshot

ROOT = Path(__file__).resolve().parents[1]


class PatientRiskAgent:
    name = "patient_risk"
    accepted_events = frozenset({"vitals.assessed", "forecast.requested"})

    def __init__(self, predictor=None, *, forecast_predictor=None):
        self.predictor = predictor
        self.forecast_predictor = forecast_predictor

    def handle(self, event, context):
        if event.event_type not in self.accepted_events:
            raise AgentError("Unsupported risk event")
        if event.event_type == "forecast.requested":
            forecast_id = identity(context["forecast"]["vitals_event_id"], "forecast_prediction")
            forecast = assess_forecast(event, context, self.forecast_predictor)
            outputs = ()
            if forecast["prediction_status"] == "ready":
                outputs = (
                    followup(
                        event,
                        "forecast.assessed",
                        self.name,
                        {"forecast_prediction_id": forecast_id, "result": forecast},
                    ),
                )
            return AgentResult(
                "forecast_assessed",
                "Future forecast: " + forecast["prediction_status"],
                output_events=outputs,
                records=(
                    {
                        "kind": "forecast_prediction",
                        "forecast_prediction_id": forecast_id,
                        "result": forecast,
                    },
                ),
            )
        simulation = context.get("simulation")
        snapshot = {
            **(simulation["snapshot"] if simulation else event.payload["snapshot"]),
            "prediction_time": simulation["clinical_evaluated_at"] if simulation else utcnow(),
        }
        reference = score_snapshot(snapshot)
        result = {
            "prediction_status": reference["prediction_status"],
            "urgency_label": None,
            "probabilities": None,
            "model_version": None,
            "advisory_only": True,
            "reference_rule_explanation": reference,
            "model_explanation": "not implemented",
            "probability_calibration": "not calibrated",
            "evaluated_at": snapshot["prediction_time"],
        }
        if reference["prediction_status"] == "ready":
            try:
                if self.predictor is None:
                    from scripts.predict_risk import predict_from_run

                    run = Path(
                        os.environ.get("HWA_MODEL_RUN", ROOT / "outputs/model_training/pilot_v2_baseline_v1")
                    )
                    result.update(predict_from_run(run, snapshot))
                else:
                    result.update(self.predictor(snapshot))
            except Exception as error:  # noqa: BLE001 -- preserve reference evidence and explicit model failure.
                result.update(
                    prediction_status="error",
                    urgency_label=None,
                    probabilities=None,
                    error_type=type(error).__name__,
                    reason="Model unavailable; staff review required",
                )
        # A delayed source can legitimately age out while 1x monitoring continues.
        # Compare model outputs only when that source is still eligible to score.
        if simulation and reference["prediction_status"] == "ready":
            cached = simulation["cached_result"]
            if cached and any(
                result.get(key) != cached.get(key)
                for key in ("prediction_status", "urgency_label", "probabilities", "model_version")
            ):
                raise AgentError("Monitor and workflow current-model results differ")
        prediction_id = identity(event.event_id, "prediction")
        outputs = (
            followup(event, "risk.assessed", self.name, {"prediction_id": prediction_id, "result": result}),
        )
        return AgentResult(
            "risk_assessed",
            "Current advisory: " + result["prediction_status"],
            output_events=outputs,
            records=({"kind": "prediction", "prediction_id": prediction_id, "result": result},),
        )
