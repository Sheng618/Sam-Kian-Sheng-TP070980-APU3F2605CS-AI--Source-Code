"""Process specimen rejections and verified synthetic results."""

from core.events import AgentError, AgentResult
from core.lab_coordination import LAB_EVALUATED, LAB_TRIGGER_STATUS, evaluate_lab_transition
from core.lab_workflow import failed_result, simulate_lab, validate_request, validate_result
from core.risk_workflow import followup


class LabResultsAgent:
    name = "lab_results"
    accepted_events = frozenset({"lab.requested", *LAB_TRIGGER_STATUS})

    def __init__(self, simulator=None):
        self.simulator = simulate_lab if simulator is None else simulator

    def handle(self, event, context):
        if event.event_type not in self.accepted_events:
            raise AgentError("Unsupported lab event")
        if event.event_type in LAB_TRIGGER_STATUS:
            evidence = evaluate_lab_transition(event, context["lab_transition"])
            rejection = evidence["trigger"] == "rejection"
            return AgentResult(
                action="lab_specimen_rejection_evaluated" if rejection else "lab_findings_evaluated",
                reason="Saved specimen rejection identified for recollection"
                if rejection
                else "Verified results evaluated using saved synthetic laboratory thresholds",
                output_events=(followup(event, LAB_EVALUATED, self.name, evidence),),
            )
        payload = event.payload
        if (
            set(payload) != {"result_id", "test_name", "simulation_outcome", "synthetic"}
            or payload["result_id"] != event.event_id
            or payload["synthetic"] is not True
        ):
            raise AgentError("Invalid synthetic lab request")
        test_name = payload["test_name"]
        try:
            validate_request(test_name, payload["simulation_outcome"])
        except ValueError as error:
            raise AgentError(str(error)) from error
        try:
            result = self.simulator(test_name, payload["simulation_outcome"])
        except Exception as error:  # noqa: BLE001 -- never expose arbitrary simulator exception text.
            result = failed_result(test_name, "Lab simulator unavailable: " + type(error).__name__)
        else:
            try:
                validate_result(test_name, result)
            except ValueError, TypeError, OverflowError:
                result = failed_result(test_name, "Invalid simulated lab response; no result released")
        return AgentResult(
            action="lab_" + result["status"],
            reason="Simulated lab result released"
            if result["status"] == "released"
            else result["failure_reason"],
            records=({"kind": "lab_result", "result_id": payload["result_id"], "result": result},),
        )
