"""Apply laboratory worker effects to the saved workflow."""

import json

from core.events import AgentError, utcnow
from core.lab_coordination import LAB_EVALUATED, LAB_TRIGGER_STATUS, evaluate_lab_transition
from core.lab_workflow import validate_result
from core.risk_workflow import identity


def read_lab_transition(c, event):
    request = c.execute(
        "SELECT * FROM lab_results WHERE result_id=? AND patient_id=? AND encounter_id=?",
        (event.correlation_id, event.patient_id, event.encounter_id),
    ).fetchone()
    transition = c.execute(
        "SELECT * FROM lab_history WHERE event_id=? AND result_id=?",
        (event.event_id, event.correlation_id),
    ).fetchone()
    if not request or not transition:
        raise AgentError("Laboratory transition was not saved")
    return {"request": dict(request), "transition": dict(transition)}


def validate_lab_evaluation(c, source, agent, output):
    if (
        source.event_type not in LAB_TRIGGER_STATUS
        or agent.name != "lab_results"
        or output.source_agent != agent.name
        or output.event_id != identity(source.event_id, LAB_EVALUATED)
        or output.payload != evaluate_lab_transition(source, read_lab_transition(c, source))
    ):
        raise AgentError("Laboratory evaluation does not match its saved transition")


def apply_lab_routing(c, repo, event, agent):
    if agent.name != "coordinator" or event.event_type != LAB_EVALUATED:
        raise AgentError("Unsupported laboratory routing owner or event")
    source_row = c.execute(
        "SELECT * FROM workflow_events WHERE event_id=? AND processing_status='completed'",
        (event.causation_id,),
    ).fetchone()
    if not source_row:
        raise AgentError("Laboratory routing requires a completed source event")
    source = repo.event(source_row)
    if (
        source.event_type not in LAB_TRIGGER_STATUS
        or source.correlation_id != event.correlation_id
        or source.patient_id != event.patient_id
        or source.encounter_id != event.encounter_id
        or event.source_agent != "lab_results"
        or event.event_id != identity(source.event_id, LAB_EVALUATED)
    ):
        raise AgentError("Laboratory routing requires a matching evaluation")
    context = read_lab_transition(c, source)
    evidence = evaluate_lab_transition(source, context)
    if evidence != event.payload:
        raise AgentError("Laboratory routing evidence does not match saved findings")

    severity = None
    if evidence["trigger"] == "rejection":
        request = context["request"]
        if request["status"] != "rejected" or request["revision"] != context["transition"]["revision"]:
            repo.audit(
                c, agent.name, "lab_routing_obsolete", "Specimen no longer requires recollection", event=event
            )
            return
        review_kind = "recollection"
        indicator = "Specimen rejected"
        action = "Recollect the requested specimen"
    else:
        repo.audit(
            c,
            agent.name,
            "lab_release_notified",
            "Released laboratory update recorded for the requester",
            event=event,
        )
        if evidence["classification"] == "normal":
            return
        review_kind = "finding"
        severity = "critical" if evidence["classification"] == "critical" else "high"
        indicator = f"{evidence['classification'].capitalize()} laboratory finding"
        action = "Review verified synthetic laboratory findings"
        if severity == "critical":
            action = "Urgently review verified synthetic laboratory findings"

    c.execute(
        "INSERT INTO alerts(alert_id,event_id,alert_key,indicator,status,required_action,created_at,kind,evidence,"
        "lab_result_id,lab_review_kind,lab_severity) VALUES (?,?,?,?,'open',?,?,'review',?,?,?,?)",
        (
            identity(source.event_id, "lab_review"),
            event.event_id,
            f"lab:{source.event_id}",
            indicator,
            action,
            utcnow(),
            json.dumps(evidence, allow_nan=False),
            evidence["result_id"],
            review_kind,
            severity,
        ),
    )
    audit_action = "lab_recollection_requested" if review_kind == "recollection" else "lab_review_requested"
    repo.audit(c, agent.name, audit_action, action, event=event)


def apply_lab_result(c, event, agent, record):
    if agent.name != "lab_results" or event.event_type != "lab.requested":
        raise AgentError("Unsupported lab record owner or event")
    row = c.execute("SELECT * FROM lab_results WHERE result_id=?", (record["result_id"],)).fetchone()
    if (
        not row
        or row["result_id"] != event.payload.get("result_id")
        or row["request_event_id"] != event.event_id
        or row["patient_id"] != event.patient_id
        or row["encounter_id"] != event.encounter_id
        or row["test_name"] != event.payload.get("test_name")
        or row["simulation_outcome"] != event.payload.get("simulation_outcome")
        or row["requested_by"] != event.source_agent
        or event.payload.get("synthetic") is not True
    ):
        raise AgentError("Lab result does not match its saved request")
    result = record["result"]
    try:
        validate_result(row["test_name"], result)
    except (ValueError, TypeError, OverflowError) as error:
        raise AgentError("Invalid lab record effect") from error
    if row["status"] != "pending":
        if all(row[key] == result[key] for key in ("status", "value", "unit", "failure_reason")):
            return  # Exact repeated delivery must not add history or change timestamps.
        raise AgentError("A completed lab result cannot be changed; submit a new request")
    now = utcnow()
    updated = c.execute(
        "UPDATE lab_results SET status=?,value=?,unit=?,failure_reason=?,updated_at=?,completed_at=? "
        "WHERE result_id=? AND status='pending'",
        (
            result["status"],
            result["value"],
            result["unit"],
            result["failure_reason"],
            now,
            now,
            row["result_id"],
        ),
    )
    if updated.rowcount != 1:
        raise AgentError("Lab request state changed during processing")
    c.execute(
        "INSERT INTO lab_history (history_id,result_id,event_id,previous_status,status,value,unit,"
        "failure_reason,recorded_at,actor,reason) VALUES (?,?,?,'pending',?,?,?,?,?,?,?)",
        (
            identity(event.event_id, "lab:" + result["status"]),
            row["result_id"],
            event.event_id,
            result["status"],
            result["value"],
            result["unit"],
            result["failure_reason"],
            now,
            agent.name,
            "Simulated lab result released" if result["status"] == "released" else result["failure_reason"],
        ),
    )
