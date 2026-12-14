"""Deterministic administrative drafts: no model calls, interpretation or clinical orders."""

import json
from collections import Counter
from datetime import datetime, timedelta
from uuid import UUID

from core.encounter_work import outstanding_work
from core.events import utcnow
from core.handover_refs import captured_purpose
from core.insurance_case_flow import summary as insurance_case_summary
from core.scheduling import require_active

GENERATOR_VERSION = "administrative_templates_v5"


def capture_context(c, patient_id, encounter_id, *, include_review_links=False):
    """Capture only persisted sources, in stable order inside the caller's transaction."""
    queries = {
        "labs": "SELECT result_id,test_name,status,value,unit,requested_by,requested_at,updated_at,failure_reason,"
        "panel_code,lab_priority,completed_at,CASE WHEN status='released' THEN measurements END measurements "
        "FROM lab_results WHERE patient_id=? AND encounter_id=? ORDER BY result_id",
        "appointments": "SELECT a.appointment_id,a.resource,a.slot,a.status,a.priority,a.owner,a.requested_by,"
        "a.revision,a.updated_at,l.source_alert_id,l.source_decision_id,l.reviewed_priority "
        "FROM appointments a LEFT JOIN appointment_review_links l ON l.appointment_id=a.appointment_id "
        "WHERE a.patient_id=? AND a.encounter_id=? ORDER BY a.appointment_id",
        "alerts": "SELECT a.alert_id,a.event_id,a.kind,a.urgency,a.staff_urgency,a.status,a.owner,a.revision,"
        "a.created_at,a.acknowledged_at,a.lab_result_id,a.lab_review_kind,a.lab_severity "
        "FROM alerts a JOIN workflow_events e ON e.event_id=a.event_id "
        "WHERE e.patient_id=? AND e.encounter_id=? ORDER BY a.alert_id",
        "decisions": "SELECT d.decision_id,d.alert_id,d.actor,d.decision,d.previous_value,d.new_value,d.reason,d.created_at "
        "FROM staff_decisions d JOIN alerts a ON a.alert_id=d.alert_id JOIN workflow_events e ON e.event_id=a.event_id "
        "WHERE e.patient_id=? AND e.encounter_id=? ORDER BY d.created_at,d.decision_id",
        "pharmacy_checks": "SELECT request_id,medication_code,quantity,status,available_quantity,requested_by,"
        "requested_at,completed_at,failure_code,failure_reason FROM pharmacy_checks "
        "WHERE patient_id=? AND encounter_id=? ORDER BY request_id",
        "insurance_checks": "SELECT request_id,policy_id,status,reason_code,result_reason,requested_by,"
        "requested_at,completed_at,failure_code,failure_reason FROM insurance_checks "
        "WHERE patient_id=? AND encounter_id=? ORDER BY request_id",
        "pharmacy_collections": "SELECT * FROM pharmacy_collections "
        "WHERE patient_id=? AND encounter_id=? ORDER BY collection_id",
        "insurance_claims": "SELECT * FROM insurance_claims "
        "WHERE patient_id=? AND encounter_id=? AND case_id IS NULL ORDER BY claim_id",
        "handovers": "SELECT handover_id,workflow_version,status,outgoing_owner,receiving_owner,revision,updated_at "
        "FROM handovers WHERE patient_id=? AND encounter_id=? ORDER BY handover_id",
        "handover_tasks": "SELECT t.task_id,t.handover_id,t.description,t.status,t.completed_by,t.completed_at "
        "FROM handover_tasks t JOIN handovers h ON h.handover_id=t.handover_id "
        "WHERE h.patient_id=? AND h.encounter_id=? ORDER BY t.handover_id,t.position",
        "events": "SELECT event_id,event_type,processing_status,source_agent,received_at,retry_count "
        "FROM workflow_events WHERE patient_id=? AND encounter_id=? ORDER BY sequence",
        "priority_proposals": "SELECT p.proposal_id,p.appointment_id,p.status,p.proposed_by,p.proposed_priority,"
        "p.decided_by,p.decided_at FROM schedule_priority_proposals p JOIN appointments a "
        "ON a.appointment_id=p.appointment_id WHERE a.patient_id=? AND a.encounter_id=? ORDER BY p.proposal_id",
    }
    encounter = dict(
        c.execute(
            "SELECT e.encounter_id,e.patient_id,e.status,p.status patient_status FROM encounters e "
            "JOIN patients p ON p.patient_id=e.patient_id WHERE e.patient_id=? AND e.encounter_id=?",
            (patient_id, encounter_id),
        ).fetchone()
    )
    context = {
        "captured_at": utcnow(),
        "encounter": encounter,
        **{
            key: [dict(r) for r in c.execute(query, (patient_id, encounter_id))]
            for key, query in queries.items()
        },
    }
    for lab in context["labs"]:
        measurements = lab.pop("measurements")
        if lab["panel_code"] is None:
            for key in ("panel_code", "lab_priority", "completed_at"):
                del lab[key]
        elif measurements:
            lab["classifications"] = sorted(
                {reading["classification"] for reading in json.loads(measurements)["readings"]}
            )
    for alert in context["alerts"]:
        if alert["lab_result_id"] is None:
            for key in ("lab_result_id", "lab_review_kind", "lab_severity"):
                del alert[key]
    cases = [
        insurance_case_summary(row)
        for row in c.execute(
            "SELECT * FROM insurance_cases WHERE patient_id=? AND encounter_id=? ORDER BY case_id",
            (patient_id, encounter_id),
        )
    ]
    if cases:
        for case in cases:
            if case["next_action"]:
                del case["next_action"]["overdue"]  # Passage of time must not invalidate a handover.
        context["insurance_cases"] = cases
    if include_review_links:
        live = c.execute(
            "SELECT a.* FROM alerts a JOIN workflow_events e ON e.event_id=a.event_id "
            "WHERE e.patient_id=? AND e.encounter_id=? ORDER BY a.alert_id",
            (patient_id, encounter_id),
        )
        context["alert_ref_purposes"] = {
            a["alert_id"]: captured_purpose(c, dict(a), patient_id, encounter_id) for a in live
        }
    return context


def source_content(context):
    return {key: value for key, value in context.items() if key != "captured_at"}


def recent_laboratory_findings(context):
    captured = datetime.fromisoformat(context["captured_at"])
    since = captured - timedelta(hours=24)
    candidates = [
        row
        for row in context["labs"]
        if row["status"] == "released"
        and row.get("completed_at")
        and since <= datetime.fromisoformat(row["completed_at"]) <= captured
        and any(value != "normal" for value in row.get("classifications", ()))
    ]
    return sorted(candidates, key=lambda row: row["completed_at"], reverse=True)


def generate(context):
    """Counts describe every source; complete IDs and detail stay in the linked snapshot."""
    encounter = context["encounter"]
    lines = [
        f"Administrative handover for patient {encounter['patient_id']}, encounter {encounter['encounter_id']}.",
        f"Saved records captured at {context['captured_at']} (UTC).",
        "Staff review is required. These are workflow facts and administrative suggestions.",
    ]
    for label, key, field in (
        ("Staff review requests", "alerts", "status"),
        ("Saved staff reviews", "decisions", "decision"),
        ("Appointments", "appointments", "status"),
        ("Simulated labs", "labs", "status"),
        ("Mock pharmacy checks", "pharmacy_checks", "status"),
        ("Synthetic pharmacy collections", "pharmacy_collections", "status"),
        ("Mock insurance checks", "insurance_checks", "status"),
        ("Synthetic insurance claims", "insurance_claims", "status"),
    ):
        counts = Counter(row[field] for row in context[key])
        description = ", ".join(f"{status}: {count}" for status, count in sorted(counts.items()))
        lines.append(f"{label}: {description or 'none recorded'}.")
    if context["decisions"]:
        latest = context["decisions"][-1]
        alert = next((row for row in context["alerts"] if row["alert_id"] == latest["alert_id"]), {})
        if alert.get("lab_result_id"):
            lines.append(f"{latest['actor']} closed a laboratory review [labs:{alert['lab_result_id']}].")
        else:
            lines.append(
                f"Latest saved review: {latest['decision']} by {latest['actor']}; "
                f"staff priority {latest['new_value'] or 'not assigned'} [staff_decisions:{latest['decision_id']}]."
            )
    recent_labs = recent_laboratory_findings(context)
    if recent_labs:
        latest_lab = recent_labs[0]
        severity = (
            "critical"
            if any(value.startswith("critical_") for value in latest_lab["classifications"])
            else "abnormal"
        )
        lines.append(
            f"{len(recent_labs)} abnormal or critical laboratory panel(s) released in the last 24 hours. "
            f"Latest was {latest_lab['test_name']} with {severity} findings [labs:{latest_lab['result_id']}]."
        )
    active_appointments = [
        a for a in context["appointments"] if a["status"] in {"pending", "proposed", "confirmed"}
    ]
    if active_appointments:
        appointment = min(active_appointments, key=lambda a: (a["slot"], a["appointment_id"]))
        lines.append(
            f"Earliest active appointment record: {appointment['slot']} (UTC), {appointment['resource']}, "
            f"{appointment['status']}; booking owner {appointment['owner'] or 'not confirmed'} "
            f"[appointments:{appointment['appointment_id']}]."
        )
    work = outstanding_work(context, context)
    for proposal in context["priority_proposals"]:
        if proposal["status"] == "pending":
            work.append(
                {
                    "Work": "Review pending appointment priority proposal",
                    "Owner": "Nurse/admin/scheduler",
                    "State": "pending",
                    "Workspace": "Scheduling",
                    "Source table": "schedule_priority_proposals",
                    "Source ID": proposal["proposal_id"],
                }
            )
    lines.append(
        f"Outstanding tracked work: {len(work)} item(s). See source records for IDs, owners, times and details."
    )
    if not work:
        lines.append("No outstanding tracked items does not establish discharge or clinical readiness.")
    return "\n".join(lines), [], work


def require_no_open_handover(c, encounter_id):
    if c.execute(
        "SELECT 1 FROM handovers WHERE encounter_id=? AND workflow_version=1 "
        "AND status IN ('pending','acknowledged')",
        (encounter_id,),
    ).fetchone():
        raise ValueError("This encounter already has an open handover; complete or cancel it first")


class HandoverDraftServices:
    def prepare_handover(self, token, patient_id, encounter_id, draft_id):
        UUID(draft_id)
        with self.authorised(token, "handover") as (c, actor):
            previous = c.execute("SELECT * FROM handover_drafts WHERE draft_id=?", (draft_id,)).fetchone()
            if previous:
                if (previous["patient_id"], previous["encounter_id"], previous["prepared_by"]) != (
                    patient_id,
                    encounter_id,
                    actor["username"],
                ):
                    raise ValueError("Draft ID reused with different content or staff member")
                return dict(previous)
            require_active(c, patient_id, encounter_id)
            require_no_open_handover(c, encounter_id)
            context = capture_context(c, patient_id, encounter_id, include_review_links=True)
            summary, tasks, work = generate(context)
            # Use the same existing field limits; never silently truncate source facts.
            if len(summary) > 2000 or any(len(task) > 500 for task in tasks):
                raise ValueError("Encounter identifiers exceed draft field limits; use a manual handover")
            c.execute(
                "INSERT INTO handover_drafts (draft_id,patient_id,encounter_id,prepared_by,captured_at,"
                "generator_version,generated_summary,generated_tasks,source_snapshot,outstanding_work) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    draft_id,
                    patient_id,
                    encounter_id,
                    actor["username"],
                    context["captured_at"],
                    GENERATOR_VERSION,
                    summary,
                    json.dumps(tasks),
                    json.dumps(context),
                    json.dumps(work),
                ),
            )
            self.repo.audit(
                c,
                actor["username"],
                "handover_draft_prepared",
                f"Administrative draft {draft_id} for encounter {encounter_id}",
            )
            return dict(c.execute("SELECT * FROM handover_drafts WHERE draft_id=?", (draft_id,)).fetchone())
