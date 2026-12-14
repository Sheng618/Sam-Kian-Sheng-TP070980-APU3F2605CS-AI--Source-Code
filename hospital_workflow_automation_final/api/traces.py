"""Read-only encounter traces assembled from saved evidence, without snapshot limits."""

import json
from datetime import UTC, datetime

from core.access import Access, require_workspace, workspace_ids
from core.insurance_case_flow import can_read

JSON_FIELDS = frozenset(
    {
        "payload",
        "evidence",
        "snapshot",
        "previous_state",
        "new_state",
        "command_payload",
        "context_snapshot",
        "generated_tasks",
        "source_snapshot",
        "outstanding_work",
        "probabilities",
        "explanation",
        "specimen",
        "measurements",
    }
)
LAB_EVENT_TITLES = {
    "lab.requested": "Laboratory request created",
    "lab.specimen_collected": "Specimen collected",
    "lab.specimen_received": "Specimen accepted",
    "lab.specimen_rejected": "Specimen rejected",
    "lab.specimen_recollected": "Specimen recollected",
    "lab.processing_started": "Laboratory processing started",
    "lab.results_submitted": "Results submitted for verification",
    "lab.results_returned": "Laboratory results returned for correction",
    "lab.released": "Laboratory results verified and released",
    "lab.cancelled": "Laboratory request cancelled",
    "lab.evaluated": "Laboratory evidence sent for coordination",
}
LAB_ROUTING_TITLES = {
    "lab_findings_evaluated": "Released laboratory findings evaluated",
    "lab_specimen_rejection_evaluated": "Specimen rejection evaluated",
    "lab_routing_evaluated": "Laboratory evidence routed by Coordinator",
    "lab_release_notified": "Requesting staff notified of laboratory release",
    "lab_review_requested": "Laboratory result review requested",
    "lab_critical_review_requested": "Urgent laboratory result review requested",
    "lab_recollection_requested": "Specimen recollection requested",
    "lab_recollection_closed": "Specimen recollection task closed",
    "lab_routing_obsolete": "Laboratory routing superseded by staff action",
    "lab_review_acknowledged": "Laboratory review acknowledged",
    "lab_review_closed": "Laboratory result review closed",
}
EVENT_DEPARTMENTS = {
    "patient.registered": "registration",
    "visit.started": "registration",
    "observations.submitted": "observations",
    "vitals.assessed": "observations",
    "risk.assessed": "ml",
    "forecast.requested": "ml",
    "forecast.assessed": "ml",
    **dict.fromkeys(LAB_EVENT_TITLES, "laboratory"),
    "lab.failed": "laboratory",
    "schedule.requested": "scheduling",
    "pharmacy.requested": "pharmacy",
    "insurance.requested": "insurance",
}
AGENT_DEPARTMENTS = {
    "coordinator": "coordinator",
    "vitals_monitoring": "observations",
    "patient_risk": "ml",
    "lab_results": "laboratory",
    "scheduler": "scheduling",
    "pharmacy": "pharmacy",
    "insurance": "insurance",
}
EVENT_FIELDS = (
    "sequence",
    "event_id",
    "patient_id",
    "encounter_id",
    "event_type",
    "source_agent",
    "occurred_at",
    "received_at",
    "correlation_id",
    "causation_id",
    "payload",
)
ALERT_CREATION_FIELDS = (
    "alert_id",
    "event_id",
    "alert_key",
    "indicator",
    "urgency",
    "required_action",
    "created_at",
    "prediction_id",
    "kind",
    "evidence",
    "signature",
    "forecast_prediction_id",
)


def _evidence(table, row):
    evidence = {"source_table": table, **dict(row)}
    for key in JSON_FIELDS.intersection(evidence):
        if isinstance(evidence[key], str):
            try:
                evidence[key] = json.loads(evidence[key])
            except json.JSONDecodeError:
                pass  # Preserve legacy source text rather than inventing data.
    return evidence


def build_trace(repository, token, encounter_id):
    """Return a frozen projection of this encounter's full recorded history."""
    with repository.read() as c:
        # One read transaction prevents mixed revisions when the worker commits concurrently.
        c.execute("BEGIN")
        actor = Access.identity(c, token, "read")
        require_workspace(actor, "observations")
        audit_access = "activity" in workspace_ids(actor["role"])
        encounter = c.execute(
            "SELECT e.*,p.display_name,p.status patient_status FROM encounters e "
            "JOIN patients p ON p.patient_id=e.patient_id WHERE e.encounter_id=?",
            (encounter_id,),
        ).fetchone()
        if encounter is None:
            raise ValueError("Encounter not found")
        events = [
            dict(row)
            for row in c.execute(
                "SELECT * FROM workflow_events WHERE encounter_id=? ORDER BY sequence", (encounter_id,)
            )
        ]
        by_event = {row["event_id"]: row for row in events}
        lab_milestones = {
            row["event_id"]: _evidence("lab_history", row)
            for row in c.execute(
                "SELECT h.* FROM lab_history h JOIN lab_results l ON l.result_id=h.result_id "
                "WHERE l.encounter_id=? AND h.action IS NOT NULL AND h.event_id IS NOT NULL",
                (encounter_id,),
            )
        }
        steps = {}

        def add(table, row, identity, when, title, actor, department, kind, status, event_id=None):
            if not when:
                return
            event = by_event.get(event_id, {})
            key = f"{table}:{identity}"
            evidence = _evidence(table, row)
            if not audit_access:
                if table in {"workflow_events", "api_responses"}:
                    evidence.pop("payload", None)
                elif table in {"agent_actions", "decision_logs"}:
                    evidence.pop("reason", None)
            steps[key] = {
                "id": key,
                "occurred_at": when,
                "title": title,
                "actor": actor,
                "department": department,
                "event_id": event_id,
                "event_type": event.get("event_type"),
                "source_agent": event.get("source_agent"),
                "correlation_id": event.get("correlation_id"),
                "causation_id": event.get("causation_id"),
                "kind": kind,
                "status": status,
                "evidence": evidence,
            }

        for event in events:
            event_type = event["event_type"]
            department = EVENT_DEPARTMENTS.get(event_type, "coordinator")
            # Processing status, retry count and last_error can change later. They
            # belong to the live snapshot, never to evidence at submission time.
            submitted = {field: event[field] for field in EVENT_FIELDS}
            submitted["evidence_scope"] = "immutable_submission_fields"
            milestone = lab_milestones.get(event["event_id"])
            if milestone:
                submitted["lab_transition"] = milestone
            title = event_type
            if milestone or event_type == "lab.evaluated":
                title = LAB_EVENT_TITLES[event_type]
            add(
                "workflow_events",
                submitted,
                event["event_id"],
                event["occurred_at"],
                title,
                event["source_agent"],
                department,
                "staff_action" if milestone else "event",
                milestone["status"] if milestone else "submitted",
                event["event_id"],
            )
            if event["completed_at"] and (
                not milestone or event_type in {"lab.released", "lab.specimen_rejected"}
            ):
                completed = {
                    **submitted,
                    "completed_at": event["completed_at"],
                    "evidence_scope": "recorded_completion_fields",
                }
                add(
                    "workflow_events",
                    completed,
                    event["event_id"] + ":completed",
                    event["completed_at"],
                    "Laboratory event processed" if milestone else event_type + " processed",
                    "worker",
                    department,
                    "completion",
                    "completed",
                    event["event_id"],
                )

        for row in c.execute("SELECT * FROM encounter_age_changes WHERE encounter_id=?", (encounter_id,)):
            add(
                "encounter_age_changes",
                row,
                row["command_id"],
                row["recorded_at"],
                "Encounter age confirmed" if row["previous_age_years"] is None else "Encounter age corrected",
                row["actor"],
                "registration",
                "staff_action",
                "saved",
            )

        for row in c.execute(
            "SELECT a.* FROM agent_actions a JOIN workflow_events e ON e.event_id=a.event_id "
            "WHERE e.encounter_id=?",
            (encounter_id,),
        ):
            add(
                "agent_actions",
                row,
                row["action_id"],
                row["created_at"],
                LAB_ROUTING_TITLES.get(row["action"], row["action"]),
                row["agent"],
                AGENT_DEPARTMENTS.get(row["agent"], "coordinator"),
                "agent_action",
                row["outcome"],
                row["event_id"],
            )

        for table, identifier, status in (
            ("risk_predictions", "prediction_id", "status"),
            ("forecast_predictions", "forecast_prediction_id", "prediction_status"),
        ):
            for row in c.execute(
                f"SELECT r.* FROM {table} r JOIN workflow_events e ON e.event_id=r.event_id "
                "WHERE e.encounter_id=?",
                (encounter_id,),
            ):
                add(
                    table,
                    row,
                    row[identifier],
                    row["created_at"],
                    "Current urgency result" if table == "risk_predictions" else "Future forecast result",
                    "patient_risk",
                    "ml",
                    "prediction",
                    row[status],
                    row["event_id"],
                )

        for row in c.execute(
            "SELECT a.* FROM alerts a JOIN workflow_events e ON e.event_id=a.event_id WHERE e.encounter_id=?",
            (encounter_id,),
        ):
            # Matching current assessments can refresh evidence on a retained
            # alert. Its creation event still carries the original prediction.
            created = {field: row[field] for field in ALERT_CREATION_FIELDS}
            lab_kind = row["lab_review_kind"]
            title = "Coordinator staff review request"
            acknowledgement = "Staff acknowledged review"
            if lab_kind:
                created.update(
                    {key: row[key] for key in ("lab_result_id", "lab_review_kind", "lab_severity")}
                )
                action = "lab_review_requested"
                if lab_kind == "recollection":
                    action = "lab_recollection_requested"
                elif row["lab_severity"] == "critical":
                    action = "lab_critical_review_requested"
                title = LAB_ROUTING_TITLES[action]
                acknowledgement = LAB_ROUTING_TITLES["lab_review_acknowledged"]
            origin = by_event[row["event_id"]]
            if origin["event_type"] == "risk.assessed":
                payload = json.loads(origin["payload"])
                created.update(prediction_id=payload["prediction_id"], evidence=payload["result"])
            created.update(status="open", evidence_scope="creation_fields")
            add(
                "alerts",
                created,
                row["alert_id"],
                row["created_at"],
                title,
                "coordinator",
                "coordinator",
                "review_request",
                "awaiting_review",
                row["event_id"],
            )
            if row["acknowledged_at"]:
                acknowledged = {
                    "alert_id": row["alert_id"],
                    "event_id": row["event_id"],
                    "acknowledged_at": row["acknowledged_at"],
                    "acknowledged_by": row["acknowledged_by"],
                    "status": "acknowledged",
                    "evidence_scope": "recorded_acknowledgement_fields",
                }
                add(
                    "alerts",
                    acknowledged,
                    row["alert_id"] + ":acknowledged",
                    row["acknowledged_at"],
                    acknowledgement,
                    row["acknowledged_by"],
                    "laboratory" if lab_kind else "observations",
                    "staff_action",
                    "acknowledged",
                    row["event_id"],
                )

        for row in c.execute(
            "SELECT h.*,a.event_id,a.lab_review_kind FROM alert_review_commands h "
            "JOIN alerts a ON a.alert_id=h.alert_id "
            "JOIN workflow_events e ON e.event_id=a.event_id WHERE e.encounter_id=? AND h.action='transfer'",
            (encounter_id,),
        ):
            title = (
                "Laboratory review ownership transferred"
                if row["lab_review_kind"]
                else "Review ownership transferred"
            )
            add(
                "alert_review_commands",
                row,
                row["command_id"],
                row["recorded_at"],
                title,
                row["actor"],
                "laboratory" if row["lab_review_kind"] else "observations",
                "staff_action",
                "transferred",
                row["event_id"],
            )

        for row in c.execute(
            "SELECT d.*,a.current_observation_id,h.previous_state,h.new_state,h.evidence,"
            "h.command_payload,h.actor_role,a.lab_review_kind FROM staff_decisions d "
            "LEFT JOIN alerts a ON a.alert_id=d.alert_id JOIN workflow_events e ON e.event_id=d.event_id "
            "LEFT JOIN alert_review_commands h ON h.command_id=d.decision_id AND h.action='decide' "
            "WHERE e.encounter_id=?",
            (encounter_id,),
        ):
            lab_kind = row["lab_review_kind"]
            add(
                "staff_decisions",
                row,
                row["decision_id"],
                row["created_at"],
                LAB_ROUTING_TITLES["lab_review_closed"] if lab_kind else "Staff " + row["decision"],
                row["actor"],
                "laboratory" if lab_kind else "observations",
                "staff_decision",
                "resolved" if lab_kind else row["decision"],
                row["event_id"],
            )

        histories = (
            ("lab_history", "lab_results", "result_id", "history_id", "laboratory", "request_event_id"),
            (
                "schedule_history",
                "appointments",
                "appointment_id",
                "history_id",
                "scheduling",
                "request_event_id",
            ),
            ("handover_history", "handovers", "handover_id", "command_id", "handovers", None),
            ("pharmacy_history", "pharmacy_checks", "request_id", "sequence", "pharmacy", "event_id"),
            (
                "pharmacy_collection_history",
                "pharmacy_collections",
                "collection_id",
                "command_id",
                "pharmacy",
                None,
            ),
            ("insurance_history", "insurance_checks", "request_id", "sequence", "insurance", "event_id"),
            ("insurance_claim_history", "insurance_claims", "claim_id", "command_id", "insurance", None),
        )
        for table, parent, parent_id, identifier, department, event_field in histories:
            # Every interpolated identifier above is fixed locally, never request-controlled.
            source = f"p.{event_field}" if event_field else "NULL"
            for row in c.execute(
                f"SELECT h.*,{source} source_event_id FROM {table} h JOIN {parent} p "
                f"ON p.{parent_id}=h.{parent_id} WHERE p.encounter_id=?",
                (encounter_id,),
            ):
                row = dict(row)
                event_id = row["event_id"] if "event_id" in row else row["source_event_id"]
                event_id = event_id or row["source_event_id"]
                if table == "lab_history":
                    if row["action"] is not None and event_id in lab_milestones:
                        continue
                    action = status = row["status"]
                elif "action" in row:
                    action = row["action"]
                    saved_state = json.loads(row["new_state"])
                    status = saved_state.get("handover", saved_state).get("status", action)
                else:
                    action = status = row["status"]
                add(
                    table,
                    row,
                    row[identifier],
                    row["recorded_at"],
                    department.title() + ": " + action,
                    row["actor"],
                    department,
                    "staff_action" if table == "insurance_claim_history" else "department_history",
                    status,
                    event_id,
                )

        for row in c.execute(
            "SELECT r.*,a.event_id,a.service FROM api_responses r JOIN api_requests a "
            "ON a.request_id=r.request_id JOIN workflow_events e ON e.event_id=a.event_id "
            "WHERE e.encounter_id=?",
            (encounter_id,),
        ):
            row = dict(row)
            row["timestamp_note"] = (
                "Storage records attempts when outcomes are persisted; individual HTTP timing is unavailable."
            )
            attempt = row["attempt_number"]
            title = row["service"].title() + " HTTP attempt" + (f" {attempt}" if attempt is not None else "")
            add(
                "api_responses",
                row,
                row["response_id"],
                row["received_at"],
                title,
                row["service"],
                row["service"],
                "transport_attempt",
                row["outcome"],
                row["event_id"],
            )

        for row in c.execute("SELECT * FROM handover_drafts WHERE encounter_id=?", (encounter_id,)):
            add(
                "handover_drafts",
                row,
                row["draft_id"],
                row["captured_at"],
                "Administrative handover draft saved",
                row["prepared_by"],
                "handovers",
                "staff_action",
                "awaiting_review",
            )

        for row in c.execute(
            "SELECT l.* FROM decision_logs l JOIN workflow_events e ON e.event_id=l.event_id "
            "WHERE e.encounter_id=? AND (l.action IN ('event_failed','retry_event','lab_release_notified') "
            "OR l.outcome='failed')",
            (encounter_id,),
        ):
            event = by_event[row["event_id"]]
            is_notification = row["action"] == "lab_release_notified"
            department = (
                "coordinator"
                if is_notification
                else EVENT_DEPARTMENTS.get(event["event_type"], "coordinator")
            )
            add(
                "decision_logs",
                row,
                row["log_id"],
                row["created_at"],
                LAB_ROUTING_TITLES[row["action"]] if is_notification else row["action"],
                row["actor"],
                department,
                "agent_action" if is_notification else "processing_history",
                "pending" if row["action"] == "retry_event" else row["outcome"],
                row["event_id"],
            )

        for case in c.execute("SELECT * FROM insurance_cases WHERE encounter_id=?", (encounter_id,)):
            if can_read(actor, case):
                for row in c.execute(
                    "SELECT event_id,case_id,source_id,actor,recipient,kind,recorded_at,status "
                    "FROM insurance_case_events WHERE case_id=? ORDER BY sequence", (case["case_id"],)
                ):
                    add("insurance_case_events", row, row["event_id"], row["recorded_at"],
                        row["kind"].replace("_", " "), row["actor"], "insurance", "staff_action", row["status"])

        def sort_key(step):
            event = by_event.get(step["event_id"], {})
            depth, parent, seen = 0, event.get("causation_id"), set()
            while parent in by_event and parent not in seen:
                seen.add(parent)
                depth += 1
                parent = by_event[parent]["causation_id"]
            when = datetime.fromisoformat(step["occurred_at"]).astimezone(UTC)
            phase = {
                "event": 0,
                "prediction": 1,
                "transport_attempt": 1,
                "department_history": 2,
                "review_request": 2,
                "agent_action": 3,
                "completion": 4,
            }.get(step["kind"], 5)
            evidence = step["evidence"]
            source_order = evidence.get("expected_revision", evidence.get("attempt_number")) or 0
            return when, depth, event.get("sequence", 0), phase, source_order, step["id"]

        return {
            "encounter": dict(encounter),
            "encounter_evidence_scope": "current_saved_record",
            "steps": sorted(steps.values(), key=sort_key),
        }
