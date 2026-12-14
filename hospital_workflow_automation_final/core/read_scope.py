"""Role-scoped saved state and the shared encounter status projection."""

from core.access import workspace_ids

SCHEDULER_ALERTS = """
    SELECT a.alert_id,e.patient_id,e.encounter_id,a.status,a.kind,a.staff_urgency,a.revision,
        a.current_observation_id,d.created_at decision_at
    FROM alerts a JOIN workflow_events e ON e.event_id=a.event_id
    JOIN staff_decisions d ON d.alert_id=a.alert_id AND d.event_id=a.event_id
        AND d.decision IN ('confirmed','overridden') AND d.new_value=a.staff_urgency
    WHERE a.kind='urgency' AND a.status='resolved'
    ORDER BY e.sequence DESC
"""

DEPARTMENT_TABLES = {
    "scheduler": frozenset({"alerts", "appointments", "schedule_history", "schedule_priority_proposals"}),
    "pharmacy": frozenset(
        {
            "pharmacy_checks",
            "pharmacy_history",
            "pharmacy_collections",
            "pharmacy_collection_history",
            "pharmacy_attempts",
        }
    ),
    "insurance": frozenset(
        {
            "insurance_checks",
            "insurance_history",
            "insurance_claims",
            "insurance_claim_history",
            "insurance_attempts",
        }
    ),
}

NURSE_TABLES = frozenset(
    {
        "patients",
        "encounters",
        "events",
        "actions",
        "observations",
        "predictions",
        "forecasts",
        "forecast_requests",
        "alerts",
        "decisions",
        "labs",
        "lab_history",
        "appointments",
        "schedule_history",
        "schedule_priority_proposals",
        "handovers",
        "handover_tasks",
        "handover_history",
        "handover_drafts",
        "handover_staff",
    }
).union(DEPARTMENT_TABLES["pharmacy"], DEPARTMENT_TABLES["insurance"])

NURSE_OVERRIDES = {
    "events": "SELECT event_id,patient_id,encounter_id,event_type,source_agent,occurred_at,received_at,"
    "completed_at,correlation_id,causation_id,processing_status FROM workflow_events ORDER BY sequence DESC",
    "actions": "SELECT action_id,event_id,agent,action,outcome,created_at FROM agent_actions ORDER BY created_at DESC",
}

INTAKE_QUERIES = {
    "patients": "SELECT patient_id,display_name,status FROM patients ORDER BY created_at DESC",
    "encounters": "SELECT e.encounter_id,e.patient_id,e.status,e.started_at,p.display_name,"
    "p.status patient_status,r.run_id IS NOT NULL AS is_simulation "
    "FROM encounters e JOIN patients p ON p.patient_id=e.patient_id "
    "LEFT JOIN simulation_runs r ON r.encounter_id=e.encounter_id ORDER BY e.started_at DESC",
}


def snapshot_rows(c, role, queries):
    if "activity" in workspace_ids(role):
        allowed = queries
    elif role == "nurse":
        allowed = {key: NURSE_OVERRIDES.get(key, queries[key]) for key in NURSE_TABLES}
    else:
        allowed = {key: queries[key] for key in DEPARTMENT_TABLES.get(role, ())}
        if role in DEPARTMENT_TABLES:
            allowed.update(INTAKE_QUERIES)
        if role == "scheduler":
            allowed["alerts"] = SCHEDULER_ALERTS

    state = {key: [dict(row) for row in c.execute(allowed[key])] if key in allowed else [] for key in queries}
    simulated = [row for row in state["encounters"] if row.get("is_simulation")]
    if simulated:
        simulated_visits = {row["encounter_id"] for row in simulated}
        simulated_patients = {row["patient_id"] for row in simulated}
        for group in state.values():
            for row in group:
                encounter_id = row.get("encounter_id")
                if encounter_id in simulated_visits or (
                    encounter_id is None and row.get("patient_id") in simulated_patients
                ):
                    row["is_simulation"] = True
    if "activity" not in workspace_ids(role):
        for key in ("labs", "appointments", "pharmacy_checks", "insurance_checks", "forecast_requests"):
            for row in state[key]:
                row["processing_error"] = None
        for key in ("pharmacy_attempts", "insurance_attempts"):
            for row in state[key]:
                row["payload"] = None
    if role == "scheduler":
        for row in state["appointments"]:
            for key in ("source_decision_id", "reviewed_by", "review_reason", "reviewed_at"):
                row[key] = None
    if role in DEPARTMENT_TABLES:
        state["workflow_summary"] = workflow_summary(c)
    return state


def workflow_summary(c):
    # A domain shows its current actionable state first, then its latest saved result.
    # The shared projection contains status codes and encounter IDs only.
    rows = c.execute(
        """WITH domain_status(encounter_id,domain,status,changed_at) AS (
            SELECT e.encounter_id,'registration',p.status,p.created_at
            FROM encounters e JOIN patients p ON p.patient_id=e.patient_id
            UNION ALL
            SELECT e.encounter_id,'observations',a.status,COALESCE(a.acknowledged_at,a.created_at)
            FROM alerts a JOIN workflow_events e ON e.event_id=a.event_id
            WHERE a.lab_review_kind IS NULL
            UNION ALL
            SELECT encounter_id,'observations','recorded',MAX(observed_at)
            FROM observations GROUP BY encounter_id
            UNION ALL
            SELECT e.encounter_id,'forecasts',f.prediction_status,f.prediction_as_of
            FROM forecast_predictions f JOIN workflow_events e ON e.event_id=f.event_id
            UNION ALL
            SELECT encounter_id,'labs',status,updated_at FROM lab_results
            UNION ALL
            SELECT encounter_id,'scheduling',status,updated_at FROM appointments
            UNION ALL
            SELECT encounter_id,'handovers',status,updated_at FROM handovers
            UNION ALL
            SELECT encounter_id,'pharmacy',status,COALESCE(completed_at,requested_at) FROM pharmacy_checks
            UNION ALL
            SELECT encounter_id,'pharmacy',status,updated_at FROM pharmacy_collections
            UNION ALL
            SELECT encounter_id,'insurance',status,COALESCE(completed_at,requested_at) FROM insurance_checks
            UNION ALL
            SELECT encounter_id,'insurance',status,updated_at FROM insurance_claims
            UNION ALL
            SELECT encounter_id,'insurance',stage,updated_at FROM insurance_cases
        ), ranked AS (
            SELECT encounter_id,domain,status,ROW_NUMBER() OVER (
                PARTITION BY encounter_id,domain ORDER BY
                    CASE
                        WHEN domain='observations' AND status IN ('open','acknowledged') THEN 0
                        WHEN domain='observations' AND status='recorded' THEN 2
                        WHEN domain='labs' AND status IN ('specimen_collected','specimen_received',
                            'processing','pending_verification','rejected') THEN 0
                        WHEN domain NOT IN ('forecasts','observations') AND status IN
                            ('pending','proposed','requested','preparing','ready','submitted','acknowledged') THEN 0
                        ELSE 1
                    END,
                    changed_at DESC,status
            ) AS position
            FROM domain_status WHERE encounter_id IS NOT NULL
        )
        SELECT encounter_id,domain,status FROM ranked WHERE position=1 ORDER BY encounter_id,domain"""
    )
    summaries = {}
    for encounter_id, domain, status in rows:
        summaries.setdefault(encounter_id, {})[domain] = status
    return [{"encounter_id": encounter_id, "domains": domains} for encounter_id, domains in summaries.items()]
