"""Turn validated HTTP evidence into pharmacy records; no clinical or inventory mutation."""

from core.events import AgentError, AgentResult
from core.pharmacy_workflow import FAILURE_MESSAGES, validate_attempts, validate_request


class PharmacyAgent:
    name = "pharmacy"
    accepted_events = frozenset({"pharmacy.requested"})

    def handle(self, event, context):
        if event.event_type not in self.accepted_events or event.payload.get("request_id") != event.event_id:
            raise AgentError("Unsupported pharmacy event or request identity")
        try:
            validate_request(event.payload)
            attempts = context["pharmacy_attempts"]
            validate_attempts(event.payload, attempts)
        except (KeyError, ValueError, TypeError) as error:
            raise AgentError("Invalid pharmacy request or HTTP evidence") from error
        last = attempts[-1]
        status = last["response"]["status"] if last["outcome"] == "success" else "failed"
        reason = (
            "Synthetic inventory check: " + status
            if status != "failed"
            else FAILURE_MESSAGES[last["failure_code"]]
        )
        return AgentResult(
            action="pharmacy_checked",
            reason=reason,
            records=({"kind": "pharmacy_result", "request_id": event.event_id, "attempts": attempts},),
        )
