from core.events import AgentError, AgentResult, StateChange
from core.forecast_workflow import forecast_alert_policy
from core.lab_coordination import LAB_EVALUATED
from core.risk_workflow import alert_policy, followup


class CoordinatorAgent:
    name = "coordinator"
    accepted_events = frozenset(
        {"patient.registered", "visit.started", "risk.assessed", "forecast.assessed", LAB_EVALUATED}
    )

    @staticmethod
    def case_recipient(case, stage):
        from core.insurance_case_flow import STEPS

        return case[STEPS[stage][0]]

    def handle(self, event, context):
        if event.event_type not in self.accepted_events:
            raise AgentError("Unsupported coordinator event")
        if event.event_type == "visit.started":
            return AgentResult("visit_recorded", "Return visit opened for an existing patient")
        if event.event_type == LAB_EVALUATED:
            return AgentResult(
                "lab_routing_evaluated",
                "Applied synthetic laboratory routing policy",
                records=({"kind": "lab_routing"},),
            )
        if event.event_type == "forecast.assessed":
            alert = forecast_alert_policy(event.payload["result"])
            return AgentResult(
                "forecast_advisory_routed",
                "Future forecast assessed for staff review; current urgency is unchanged",
                records=(
                    {
                        "kind": "forecast_alert",
                        "forecast_prediction_id": event.payload["forecast_prediction_id"],
                        "alert": alert,
                    },
                ),
            )
        if event.event_type == "risk.assessed":
            simulation = context.get("simulation")
            if simulation and simulation["purpose"] == "warmup":
                return AgentResult("warmup_recorded", "Historical monitor sample creates no advisories")
            return AgentResult(
                "advisory_routed",
                "Applied simulation alert policy; staff retain final control",
                records=(
                    {
                        "kind": "alert",
                        "prediction_id": event.payload["prediction_id"],
                        "alert": alert_policy(event.payload["result"]),
                    },
                ),
                output_events=()
                if context.get("forecast_exists") or (simulation and simulation["purpose"] != "canonical")
                else (
                    followup(
                        event,
                        "forecast.requested",
                        self.name,
                        {"prediction_id": event.payload["prediction_id"]},
                    ),
                ),
            )
        return AgentResult(
            action="registration_recorded",
            reason="Synthetic patient accepted into the demonstration workflow",
            state_changes=(
                StateChange("patients", event.patient_id, "status", context["patient"]["status"], "active"),
            ),
            logs=("Registration completed; no urgency prediction was performed.",),
        )
