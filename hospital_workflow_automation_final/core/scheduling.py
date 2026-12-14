"""Fixed-slot simulation policy; priorities order staff review, never displace bookings."""

import json
from datetime import UTC, datetime, timedelta, timezone

RESOURCES = {
    "review_room_a": "Review room A",
    "review_room_b": "Review room B",
    "assessment_station": "Assessment station",
}
PRIORITIES = ("low", "medium", "high", "critical")
LOCAL_TZ = timezone(timedelta(hours=8))
SLOT_MINUTES = 30
SEARCH_DAYS = 7


def parse_slot(value):
    if not isinstance(value, str):
        raise TypeError("A timezone-aware appointment time is required")
    try:
        result = datetime.fromisoformat(value)
    except ValueError as error:
        raise ValueError("Invalid appointment time") from error
    if result.utcoffset() is None:
        raise ValueError("Appointment time requires a timezone")
    local = result.astimezone(LOCAL_TZ)
    if local.minute not in (0, 30) or local.second or local.microsecond or not 9 <= local.hour < 17:
        raise ValueError("Choose a 30-minute slot between 09:00 and 16:30 Malaysia time")
    return result.astimezone(UTC)


def canonical_slot(value):
    return parse_slot(value).isoformat(timespec="seconds")


def validate_priority(priority):
    if type(priority) is not int or priority not in range(4):
        raise ValueError("Select low, medium, high or critical queue priority")


def validate_reason(reason):
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
        raise ValueError("Enter a reason of 1 to 500 characters")
    return reason.strip()


def require_active(c, patient_id, encounter_id):
    row = c.execute(
        "SELECT e.status,p.status patient_status,p.synthetic FROM encounters e JOIN patients p "
        "ON p.patient_id=e.patient_id WHERE e.encounter_id=? AND e.patient_id=?",
        (encounter_id, patient_id),
    ).fetchone()
    if not row or row["status"] != "open" or row["patient_status"] != "active" or row["synthetic"] != 1:
        raise ValueError("Select an active synthetic patient with an open matching encounter")


def confirmed_bookings(c, is_simulation):
    return [
        dict(row)
        for row in c.execute(
            "SELECT * FROM appointments WHERE status='confirmed' AND is_simulation=?", (is_simulation,)
        )
    ]


def slot_conflict(bookings, resource, patient_id, slot, appointment_id=None):
    for row in bookings:
        if row["appointment_id"] == appointment_id:
            continue
        if row["resource"] != resource and row["patient_id"] != patient_id:
            continue
        if row["request_event_id"] is None:
            return "A legacy confirmed booking needs manual reconciliation before using this resource/patient"
        if row["slot"] == slot:
            return "Resource or patient already has a confirmed booking in this slot"
    return None


def propose_slot(request, bookings, now):
    start = parse_slot(request["requested_slot"])
    horizon = start + timedelta(days=SEARCH_DAYS)
    current = datetime.fromisoformat(now).astimezone(UTC)
    candidate = start
    while candidate < horizon:
        local = candidate.astimezone(LOCAL_TZ)
        if candidate > current and 9 <= local.hour < 17:
            slot = candidate.isoformat(timespec="seconds")
            conflict = slot_conflict(bookings, request["resource"], request["patient_id"], slot)
            if conflict is None:
                return {
                    "status": "proposed",
                    "slot": slot,
                    "reason": "Requested slot is available; staff confirmation required"
                    if candidate == start
                    else "Next available slot within seven days; staff confirmation required",
                }
            if "legacy" in conflict:
                return {"status": "unavailable", "slot": request["requested_slot"], "reason": conflict}
        candidate += timedelta(minutes=SLOT_MINUTES)
    return {
        "status": "unavailable",
        "slot": request["requested_slot"],
        "reason": "No future slot available in the seven-day search window; submit a new request",
    }


def schedule_context(c, event):
    row = c.execute("SELECT * FROM appointments WHERE appointment_id=?", (event.event_id,)).fetchone()
    return {
        "request": dict(row) if row else None,
        "bookings": confirmed_bookings(c, row["is_simulation"]) if row else [],
    }


def saved_schedule_request(c, appointment_id):
    return c.execute(
        "SELECT a.*,l.source_alert_id,l.source_decision_id,l.source_alert_revision,l.reviewed_priority,"
        "l.acknowledged_observation_id "
        "FROM appointments a LEFT JOIN appointment_review_links l ON l.appointment_id=a.appointment_id "
        "WHERE a.appointment_id=?",
        (appointment_id,),
    ).fetchone()


def valid_review_source(decision_at, next_observation_at):
    """A historical decision was valid only if it preceded the first newer submission."""
    try:
        return datetime.fromisoformat(decision_at) < datetime.fromisoformat(next_observation_at)
    except TypeError, ValueError:
        return False


def schedule_request_payload(row):
    payload = {
        "resource": row["resource"],
        "requested_slot": row["requested_slot"],
        "priority": row["priority"],
        "reason": row["request_reason"],
        "synthetic": True,
    }
    if row["source_alert_id"]:
        source = {
            "alert_id": row["source_alert_id"],
            "decision_id": row["source_decision_id"],
            "alert_revision": row["source_alert_revision"],
            "staff_urgency": row["reviewed_priority"],
        }
        if row["acknowledged_observation_id"] is not None:
            source["acknowledged_observation_id"] = row["acknowledged_observation_id"]
        payload["review_source"] = source
    return payload


def history(c, appointment, history_id, actor, action, reason, now, previous=None, payload=None):
    keys = ("status", "priority", "slot", "owner", "revision")
    c.execute(
        "INSERT INTO schedule_history (history_id,appointment_id,event_id,actor,action,reason,"
        "recorded_at,previous_state,new_state,command_payload) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            history_id,
            appointment["appointment_id"],
            appointment["request_event_id"],
            actor,
            action,
            reason,
            now,
            json.dumps({k: previous[k] for k in keys}) if previous else None,
            json.dumps({k: appointment[k] for k in keys}),
            json.dumps(payload, sort_keys=True) if payload else None,
        ),
    )
