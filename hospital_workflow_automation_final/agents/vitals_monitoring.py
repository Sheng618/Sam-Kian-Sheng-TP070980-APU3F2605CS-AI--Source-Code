from core.events import AgentError, AgentResult, utcnow
from core.risk_workflow import followup
from core.urgency_reference import score_snapshot


class VitalsMonitoringAgent:
    name = "vitals_monitoring"
    accepted_events = frozenset({"observations.submitted"})

    def handle(self, event, context):
        if event.event_type not in self.accepted_events:
            raise AgentError("Unsupported vitals event")
        simulation = context.get("simulation")
        snapshot = {
            **(simulation["snapshot"] if simulation else event.payload["snapshot"]),
            "prediction_time": simulation["clinical_evaluated_at"] if simulation else utcnow(),
        }
        reference = score_snapshot(snapshot)
        if simulation and simulation["purpose"] == "warmup":
            if reference["prediction_status"] != "ready":
                raise AgentError("Historical simulation sample failed physiological validation")
            return AgentResult(
                "warmup_validated", "Validated historical synthetic monitor sample", logs=("ready",)
            )
        return AgentResult(
            action="vitals_assessed",
            reason="Validated synthetic readings at worker processing time",
            output_events=(
                followup(event, "vitals.assessed", self.name, {"snapshot": snapshot, "reference": reference}),
            ),
            logs=(reference["prediction_status"],),
        )
