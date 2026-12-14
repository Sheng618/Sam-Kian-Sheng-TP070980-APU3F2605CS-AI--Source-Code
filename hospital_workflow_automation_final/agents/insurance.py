"""Turn validated HTTP evidence into insurance records; no clinical or billing mutation."""

from core.events import AgentError, AgentResult
from core.insurance_workflow import FAILURE_MESSAGES, REASON_MESSAGES, validate_attempts, validate_request


class InsuranceAgent:
    name = "insurance"
    accepted_events = frozenset({"insurance.requested"})

    @staticmethod
    def process_case(connection, case, kind, event_id):
        from core import insurance_case_worker as work

        if kind == "assemble_application":
            return work.assemble(connection, case, event_id)
        handler = {
            "verify_policy": work.verify,
            "evaluate_application": work.evaluate_application,
            "reconcile_claim": work.reconcile_claim,
        }[kind]
        return handler(connection, case)

    def handle(self, event, context):
        if event.event_type not in self.accepted_events or event.payload.get("request_id") != event.event_id:
            raise AgentError("Unsupported insurance event or request identity")
        try:
            validate_request(event.payload)
            attempts = context["insurance_attempts"]
            validate_attempts(event.payload, attempts)
        except (KeyError, ValueError, TypeError) as error:
            raise AgentError("Invalid insurance request or HTTP evidence") from error
        last = attempts[-1]
        status = last["response"]["status"] if last["outcome"] == "success" else "failed"
        reason = (
            REASON_MESSAGES[last["response"]["reason_code"]]
            if status != "failed"
            else FAILURE_MESSAGES[last["failure_code"]]
        )
        return AgentResult(
            action="insurance_checked",
            reason=reason,
            records=({"kind": "insurance_result", "request_id": event.event_id, "attempts": attempts},),
        )
