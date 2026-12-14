"""Validate scheduler effects and persist proposal/history in the worker transaction."""

from datetime import datetime

from core.events import AgentError, utcnow
from core.risk_workflow import identity
from core.scheduling import (
    confirmed_bookings,
    history,
    propose_slot,
    require_active,
    saved_schedule_request,
    schedule_request_payload,
)


def apply_schedule_proposal(c, event, agent, record):
    if agent.name != "scheduler" or event.event_type != "schedule.requested":
        raise AgentError("Unsupported scheduling effect owner")
    row = saved_schedule_request(c, record["appointment_id"])
    if (
        not row
        or row["appointment_id"] != event.event_id
        or row["request_event_id"] != event.event_id
        or row["patient_id"] != event.patient_id
        or row["encounter_id"] != event.encounter_id
        or row["requested_by"] != event.source_agent
        or event.payload != schedule_request_payload(row)
    ):
        raise AgentError("Scheduling effect does not match its saved request")
    if row["status"] == "cancelled":
        return  # Staff cancellation wins over a queued or in-flight assessment.
    if row["status"] != "pending":
        raise AgentError("Scheduling request is no longer pending")
    if row["source_alert_id"]:
        source = c.execute(
            "SELECT a.*,d.decision_id,d.new_value,d.decision,e.patient_id,e.encounter_id,e.correlation_id "
            "FROM alerts a JOIN staff_decisions d ON d.alert_id=a.alert_id "
            "JOIN workflow_events e ON e.event_id=a.event_id WHERE a.alert_id=?",
            (row["source_alert_id"],),
        ).fetchone()
        if (
            not source
            or source["kind"] != "urgency"
            or source["status"] != "resolved"
            or source["revision"] != row["source_alert_revision"]
            or source["decision_id"] != row["source_decision_id"]
            or source["decision"] not in {"confirmed", "overridden"}
            or source["staff_urgency"] != row["reviewed_priority"]
            or source["new_value"] != row["reviewed_priority"]
            or source["patient_id"] != event.patient_id
            or source["encounter_id"] != event.encounter_id
            or source["event_id"] != event.causation_id
            or source["correlation_id"] != event.correlation_id
        ):
            raise AgentError("Scheduling review source does not match the saved staff decision")
    try:
        evaluated = datetime.fromisoformat(record["evaluated_at"])
        if not datetime.fromisoformat(event.received_at) <= evaluated <= datetime.fromisoformat(utcnow()):
            raise ValueError("Invalid scheduling evaluation time")
    except (TypeError, ValueError, KeyError) as error:
        raise AgentError("Invalid scheduling evaluation time") from error
    try:
        require_active(c, event.patient_id, event.encounter_id)
    except ValueError:
        result = {
            "status": "unavailable",
            "slot": row["requested_slot"],
            "reason": "Patient or encounter closed before assessment; no booking made",
        }
    else:
        result = propose_slot(dict(row), confirmed_bookings(c, row["is_simulation"]), record["evaluated_at"])
        if result != record["result"]:
            raise AgentError("Availability changed during assessment; retry the scheduling event")
    c.execute(
        "UPDATE appointments SET status=?,slot=?,proposal_reason=?,updated_at=?,revision=revision+1 "
        "WHERE appointment_id=?",
        (result["status"], result["slot"], result["reason"], record["evaluated_at"], row["appointment_id"]),
    )
    updated = c.execute(
        "SELECT * FROM appointments WHERE appointment_id=?", (row["appointment_id"],)
    ).fetchone()
    history(
        c,
        updated,
        identity(event.event_id, "schedule:assessed"),
        agent.name,
        "schedule_assessed",
        result["reason"],
        record["evaluated_at"],
        previous=row,
    )
