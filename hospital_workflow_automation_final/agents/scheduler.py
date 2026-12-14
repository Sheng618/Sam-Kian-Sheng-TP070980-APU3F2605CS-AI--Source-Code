"""Suggest a simulated slot; only authenticated staff can confirm the booking."""

from core.events import AgentError, AgentResult, utcnow
from core.scheduling import propose_slot


class SchedulerAgent:
    name = "scheduler"
    accepted_events = frozenset({"schedule.requested"})

    def handle(self, event, context):
        if event.event_type not in self.accepted_events or not context["schedule"]["request"]:
            raise AgentError("Unsupported or missing scheduling request")
        schedule = context["schedule"]
        evaluated_at = utcnow()
        result = propose_slot(schedule["request"], schedule["bookings"], evaluated_at)
        return AgentResult(
            "schedule_assessed",
            "Scheduling request evaluated; see persisted appointment history for the outcome",
            records=(
                {
                    "kind": "schedule_proposal",
                    "appointment_id": event.event_id,
                    "evaluated_at": evaluated_at,
                    "result": result,
                },
            ),
        )
