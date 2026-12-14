"""Commit HTTP outcomes, inventory status and history together with worker completion."""

import json

from core.events import AgentError, utcnow
from core.pharmacy_workflow import FAILURE_MESSAGES, validate_attempts, validate_request
from core.risk_workflow import identity


def validate_saved_request(c, event):
    try:
        validate_request(event.payload)
    except (ValueError, TypeError) as error:
        raise AgentError("Invalid saved pharmacy payload") from error
    row = c.execute(
        "SELECT p.*,a.payload,a.service,a.status api_status,a.event_id api_event_id FROM pharmacy_checks p "
        "JOIN api_requests a ON a.request_id=p.request_id WHERE p.request_id=?",
        (event.event_id,),
    ).fetchone()
    if (
        event.event_type != "pharmacy.requested"
        or not row
        or event.payload["request_id"] != event.event_id
        or row["event_id"] != event.event_id
        or row["api_event_id"] != event.event_id
        or row["patient_id"] != event.patient_id
        or row["encounter_id"] != event.encounter_id
        or row["requested_by"] != event.source_agent
        or row["service"] != "pharmacy"
        or json.loads(row["payload"]) != event.payload
        or any(row[k] != event.payload[k] for k in ("medication_code", "quantity", "scenario"))
        or row["status"] != "pending"
        or row["api_status"] != "pending"
    ):
        raise AgentError("Pharmacy event does not match a pending saved request")
    return row


def apply_pharmacy_result(c, event, agent, record):
    if agent.name != "pharmacy" or record["request_id"] != event.event_id:
        raise AgentError("Unsupported pharmacy effect owner or identity")
    row = validate_saved_request(c, event)
    attempts = record["attempts"]
    try:
        validate_attempts(event.payload, attempts)
    except (ValueError, TypeError, KeyError) as error:
        raise AgentError("Invalid pharmacy response effects") from error
    last, now = attempts[-1], utcnow()
    success = last["outcome"] == "success"
    status = last["response"]["status"] if success else "failed"
    stock = last["response"]["available_quantity"] if success else None
    failure = None if success else FAILURE_MESSAGES[last["failure_code"]]
    c.execute(
        "UPDATE pharmacy_checks SET status=?,available_quantity=?,failure_code=?,failure_reason=?,completed_at=? "
        "WHERE request_id=? AND status='pending'",
        (status, stock, last["failure_code"], failure, now, row["request_id"]),
    )
    c.execute(
        "UPDATE api_requests SET status=?,retry_count=? WHERE request_id=?",
        ("completed" if success else "failed", len(attempts) - 1, row["request_id"]),
    )
    for number, attempt in enumerate(attempts, 1):
        c.execute(
            "INSERT INTO api_responses(response_id,request_id,status_code,payload,outcome,received_at,attempt_number,failure_code) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                identity(event.event_id, f"pharmacy:attempt:{number}"),
                event.event_id,
                attempt["status_code"],
                json.dumps(attempt["response"]) if attempt["response"] is not None else None,
                attempt["outcome"],
                now,
                number,
                attempt["failure_code"],
            ),
        )
    c.execute(
        "INSERT INTO pharmacy_history(request_id,status,recorded_at,actor,reason) VALUES (?,?,?,?,?)",
        (event.event_id, status, now, agent.name, failure or "Synthetic inventory check: " + status),
    )
