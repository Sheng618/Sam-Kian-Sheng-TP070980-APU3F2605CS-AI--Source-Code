"""Administrative work derived from saved encounter records, shared by journey and drafts."""

LAB_STEPS = {
    "requested": ("Collect specimen", "Nurse / Administrator"),
    "specimen_collected": ("Receive specimen", "Administrator"),
    "specimen_received": ("Start laboratory processing", "Administrator"),
    "processing": ("Enter laboratory results", "Administrator"),
    "pending_verification": ("Verify laboratory results", "Administrator"),
    "rejected": ("Recollect specimen", "Nurse / Administrator"),
}


def encounter_records(state, patient_id, encounter_id):
    keys = (
        "alerts",
        "appointments",
        "labs",
        "pharmacy_checks",
        "pharmacy_collections",
        "insurance_checks",
        "insurance_claims",
        "insurance_cases",
        "handovers",
        "events",
        "predictions",
        "forecasts",
    )
    return {
        key: [
            r
            for r in state.get(key, [])
            if r["patient_id"] == patient_id and r["encounter_id"] == encounter_id
        ]
        for key in keys
    }


def outstanding_work(records, state):
    """Report coordination steps only; completion remains an explicit staff decision."""
    work = []

    def add(action, owner, status, workspace, table, identifier):
        work.append(
            {
                "Work": action,
                "Owner": owner,
                "State": status,
                "Workspace": workspace,
                "Source table": table,
                "Source ID": identifier,
            }
        )

    context_alerts = records.get("alert_ref_purposes", {})
    inactive_reviews = {
        item["source_id"]
        for item in state.get("review_inbox", ())
        if item["source_table"] == "alerts" and not item["attention"]
    }
    recollection_reviews = set()
    for alert in records["alerts"]:
        if alert.get("lab_review_kind") and alert["status"] != "resolved":
            recollection = alert["lab_review_kind"] == "recollection"
            if recollection:
                recollection_reviews.add(alert["lab_result_id"])
            add(
                "Recollect specimen"
                if recollection
                else (
                    "Review critical laboratory finding"
                    if alert["lab_severity"] == "critical"
                    else "Review abnormal laboratory finding"
                ),
                alert["owner"] or "Nurse / Administrator",
                alert["status"],
                "Review Inbox",
                "alerts",
                alert["alert_id"],
            )
            continue
        if (
            alert["status"] != "resolved"
            and context_alerts.get(alert["alert_id"]) != "context"
            and alert["alert_id"] not in inactive_reviews
        ):
            add(
                "Review advisory alert",
                alert["owner"] or "Nurse/admin review queue",
                alert["status"],
                "Observations & alerts",
                "alerts",
                alert["alert_id"],
            )
    for appointment in records["appointments"]:
        action = {
            "pending": "Await Scheduler Agent assessment",
            "proposed": "Review and confirm appointment proposal",
            "unavailable": "Review unavailable request; cancel before replacing",
            "confirmed": "Track confirmed appointment; record completion after slot ends",
        }.get(appointment["status"])
        if action:
            add(
                action,
                appointment["owner"] or appointment["requested_by"] or "Scheduling staff",
                appointment["status"],
                "Scheduling",
                "appointments",
                appointment["appointment_id"],
            )
    for lab in records["labs"]:
        stage = lab["status"]
        if stage in LAB_STEPS and lab["result_id"] not in recollection_reviews:
            action, owner = LAB_STEPS[stage]
            add(action, owner, stage, "Laboratory", "lab_results", lab["result_id"])
        elif stage in {"pending", "failed"}:
            action = (
                "Await simulated lab result" if lab["status"] == "pending" else "Inspect failed lab request"
            )
            add(
                action,
                lab["requested_by"] or "Nurse/admin",
                lab["status"],
                "Labs",
                "lab_results",
                lab["result_id"],
            )
    for check in records["pharmacy_checks"]:
        action = {
            "pending": "Await pharmacy check",
            "failed": "Inspect failure; submit a new check if needed",
            "unavailable": "Review unavailable mock inventory status with pharmacy staff",
            "unknown": "Review unknown mock inventory status with pharmacy staff",
        }.get(check["status"])
        if action:
            add(
                action,
                check["requested_by"],
                check["status"],
                "Pharmacy",
                "pharmacy_checks",
                check["request_id"],
            )
    for collection in records.get("pharmacy_collections", []):
        action = {
            "requested": "Pharmacy staff to review the authorised synthetic collection request",
            "preparing": "Pharmacy staff to update synthetic preparation status",
            "ready": "Confirm synthetic collection explicitly with pharmacy staff",
        }.get(collection["status"])
        if action:
            add(
                action,
                "Pharmacy staff",
                collection["status"],
                "Pharmacy",
                "pharmacy_collections",
                collection["collection_id"],
            )
    for case in records.get("insurance_cases", []):
        action = case["next_action"]
        if action:
            add(action["label"], action["owner"], case["stage"], "Insurance", "insurance_cases", case["case_id"])
    for check in records.get("insurance_checks", []):
        action = {
            "pending": "Await insurance eligibility check",
            "failed": "Inspect insurance service failure; submit a new check if needed",
            "ineligible": "Review ineligible mock policy status with insurance staff",
            "unknown": "Review unknown mock eligibility with insurance staff",
        }.get(check["status"])
        if action:
            add(
                action,
                check["requested_by"],
                check["status"],
                "Insurance",
                "insurance_checks",
                check["request_id"],
            )
    for claim in records.get("insurance_claims", []):
        action = {
            "requested": "Insurance staff to review and record simulated claim submission",
            "submitted": "Insurance staff to record the simulated claim decision",
        }.get(claim["status"])
        if action:
            add(
                action, "Insurance staff", claim["status"], "Insurance", "insurance_claims", claim["claim_id"]
            )
    references = state.get("handover_alert_refs", [])
    matches = state.get("handover_legacy_matches", [])
    linked_tasks = {ref.get("legacy_task_id") for ref in references} | {m["task_id"] for m in matches}
    blocked = {ref["handover_id"] for ref in references if ref["blocks_completion"]}
    unlinked = {m["handover_id"] for m in matches}
    for handover in records["handovers"]:
        if handover["workflow_version"] != 1 or handover["status"] not in {"pending", "acknowledged"}:
            continue
        if handover["status"] == "pending":
            add(
                "Acknowledge handover receipt",
                handover["receiving_owner"],
                "pending",
                "Handovers",
                "handovers",
                handover["handover_id"],
            )
        pending = [
            t
            for t in state["handover_tasks"]
            if t["handover_id"] == handover["handover_id"]
            and t["status"] == "pending"
            and t["task_id"] not in linked_tasks
        ]
        for task in pending:
            owner = (
                handover["outgoing_owner"] if handover["status"] == "pending" else handover["receiving_owner"]
            )
            add(
                task["description"],
                owner,
                "pending handover task",
                "Handovers",
                "handover_tasks",
                task["task_id"],
            )
        if handover["status"] == "acknowledged" and handover["handover_id"] in unlinked:
            add(
                "Link verified checklist copies",
                handover["receiving_owner"],
                "acknowledged",
                "Handovers",
                "handovers",
                handover["handover_id"],
            )
        elif handover["status"] == "acknowledged" and not pending and handover["handover_id"] not in blocked:
            add(
                "Complete acknowledged handover",
                handover["receiving_owner"],
                "acknowledged",
                "Handovers",
                "handovers",
                handover["handover_id"],
            )
    for event in records["events"]:
        if event["processing_status"] == "failed":
            add(
                "Inspect failed worker event",
                "Administrator",
                "failed",
                "Activity log",
                "workflow_events",
                event["event_id"],
            )
        elif event["processing_status"] == "pending" and event["event_type"] not in {
            "lab.requested",
            "schedule.requested",
            "pharmacy.requested",
            "insurance.requested",
        }:
            add(
                "Track pending worker processing",
                "Worker / administrator",
                "pending",
                "Activity log",
                "workflow_events",
                event["event_id"],
            )
    return work
