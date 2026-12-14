"""Read-only activity feed and investigation endpoints."""

import re
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

from api.activity_sources import SOURCES, TABLES, UNION
from api.traces import LAB_EVENT_TITLES, LAB_ROUTING_TITLES, _evidence
from core.access import Access, require_workspace
from core.handover_refs import handover_reference_state, legacy_alert_matches, severe_review
from core.review_freshness import review_observations

AGENTS = {
    "coordinator": "Coordinator Agent",
    "vitals_monitoring": "Vitals Monitoring Agent",
    "patient_risk": "Patient Risk Prediction Agent",
    "lab_results": "Lab Results Agent",
    "scheduler": "Scheduler Agent",
    "pharmacy": "Pharmacy Agent",
    "insurance": "Insurance Agent",
}
VERBS = {
    "patient.registered": "Patient registered",
    "visit.started": "Return visit opened",
    "observations.submitted": "Observations submitted",
    "vitals.assessed": "Vitals assessment sent to the risk agent",
    "risk.assessed": "Current assessment sent to the coordinator",
    "forecast.assessed": "Forecast sent to the coordinator",
    "forecast.requested": "Future risk forecast requested",
    "risk_assessed": "Current urgency assessed",
    "forecast_assessed": "Future risk assessed",
    "vitals_assessed": "Observations validated",
    "advisory_routed": "Current assessment reviewed for routing",
    "forecast_advisory_routed": "Forecast reviewed for routing",
    "review_requested": "Staff review requested",
    "current_urgency": "Current urgency assessment saved",
    "future_forecast": "Future risk forecast saved",
    "event_failed": "Worker could not process the event",
    "retry_event": "Worker retry requested",
    "alert_confirmed": "Staff confirmed the recommendation",
    "alert_overridden": "Staff overrode the recommendation",
    "alert_rejected": "Staff closed the recommendation",
    "acknowledge_alert": "Staff acknowledged the review",
    "transfer_alert": "Review ownership transferred",
    "handover_created": "Handover assigned",
    "handover_acknowledge": "Handover received",
    "handover_complete": "Handover completed",
    "handover_cancel": "Handover cancelled",
    "schedule_assessed": "Appointment availability assessed",
    "schedule_confirm": "Appointment confirmed",
    "schedule_cancel": "Appointment cancelled",
    "schedule_complete": "Appointment completed",
    "schedule_priority_proposed": "Queue priority change proposed",
    "schedule_priority_approved": "Queue priority change approved",
    "schedule_priority_rejected": "Queue priority change declined",
    "record_encounter_age": "Encounter age updated",
    "login": "Sign-in attempt",
    "bootstrap": "Initial administrator provisioned",
    "create_user": "Staff account created",
    "service_attempt": "Simulated service response recorded",
    **LAB_EVENT_TITLES,
    **LAB_ROUTING_TITLES,
}
FILTERS = {
    "category": "category",
    "status": "status",
    "agent": "agent",
    "event_type": "event_type",
    "action": "action",
    "initiator": "initiator",
    "patient": "patient_id",
    "encounter": "encounter_id",
    "correlation": "correlation_id",
}
PRESETS = {
    "all": "1",
    "attention": "attention",
    "agent-decisions": "category='decision' AND initiator='agent'",
    "overrides": "action='alert_overridden' AND initiator='staff'",
    "failures": """(status IN ('failed','error','timeout','invalid','server_error')
        OR (source='workflow_events' AND worker_status='failed' AND attention))""",
    "handovers": "domain='handover'",
}
SORTS = {
    "newest": "stamp DESC,source,source_id",
    "oldest": "stamp ASC,source,source_id",
    "severity": """CASE severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2
        WHEN 'low' THEN 3 ELSE 4 END, stamp DESC,source,source_id""",
    "category": """CASE category WHEN 'workflow' THEN 0 WHEN 'agent' THEN 1 ELSE 2 END,
        stamp DESC,source,source_id""",
}
PAGE_SIZE = 50
RELATED_LIMIT = 12
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
PHYSICAL_TABLES = tuple(dict.fromkeys(TABLES.values()))
# Lab history supplies the staff action row. The workflow event remains separately inspectable.
DISPLAYED_RECORD = """NOT (source='workflow_events' AND event_type GLOB 'lab.*' AND EXISTS (
    SELECT 1 FROM lab_history h WHERE h.event_id=feed.event_id AND h.action IS NOT NULL
    AND h.rowid <= :lab_history))"""
BASE = f"""
    WITH failed_events AS MATERIALIZED (
        SELECT event_id, MAX(rowid) AS last_failure
        FROM decision_logs WHERE action='event_failed' AND outcome='failed' AND event_id IS NOT NULL
        GROUP BY event_id
    ), saved(source,source_id,timestamp,category,actor,actor_kind,action,status,patient_id,encounter_id,
         event_id,event_type,correlation_id,causation_id,reason,severity,attention,owner,domain,entity_id) AS (
        {UNION}
    ), feed AS (
        SELECT saved.*, audit_timestamp(timestamp) AS stamp,
            COALESCE(actor_kind,
              CASE WHEN actor IN ('worker','migration','simulation','system','anonymous','unverified session')
                   THEN 'system'
                   WHEN EXISTS (SELECT 1 FROM users u WHERE u.username=saved.actor) THEN 'staff'
                   WHEN audit_agent(actor) IS NOT NULL THEN 'agent' ELSE 'staff' END) AS initiator,
            CASE WHEN actor_kind='agent' OR (actor_kind IS NULL
                AND audit_agent(actor) IS NOT NULL
                AND NOT EXISTS (SELECT 1 FROM users u WHERE u.username=saved.actor))
                THEN actor END AS agent,
            audit_label(action) AS title,
            CASE WHEN source='workflow_events' OR (source='lab_history'
                AND event_type IN ('lab.specimen_rejected','lab.released')) THEN (
                SELECT e.processing_status FROM workflow_events e WHERE e.event_id=saved.event_id
            ) END AS worker_status
        FROM saved
    )
"""


def label(value):
    return VERBS.get(value, value.replace("_", " ").replace(".", " ").capitalize())


def _timestamp(value):
    try:
        recorded = datetime.fromisoformat(value)
        elapsed = recorded - EPOCH
    except ValueError, TypeError:
        return None
    return (elapsed.days * 86400 + elapsed.seconds) * 1000000 + elapsed.microseconds


def _read_position(c, position=None):
    if position:
        parts = position.split(".")
        if len(parts) != len(PHYSICAL_TABLES) or any(not re.fullmatch(r"[0-9]{1,18}", n) for n in parts):
            raise ValueError("Invalid activity page snapshot")
        return dict(zip(PHYSICAL_TABLES, map(int, parts)))
    return {
        table: c.execute(f"SELECT COALESCE(MAX(rowid),0) FROM {table}").fetchone()[0]
        for table in PHYSICAL_TABLES
    }


@contextmanager
def _activity_read(repository, token):
    with repository.read() as c:
        c.execute("PRAGMA query_only=ON")
        c.execute("BEGIN")
        actor = Access.identity(c, token, "read")
        require_workspace(actor, "activity")

        def review_attention(event_id, observation_id, forecast_id, urgency, evidence):
            if forecast_id or severe_review({"urgency": urgency, "evidence": evidence}):
                return 1
            event = c.execute(
                "SELECT patient_id,encounter_id FROM workflow_events WHERE event_id=?", (event_id,)
            )
            patient, encounter = event.fetchone()
            return int(
                review_observations(c, patient, encounter, observation_id)["review_freshness"] != "superseded"
            )

        def handover_attention(handover_id, status):
            if status == "pending" or legacy_alert_matches(c, handover_id):
                return 1
            links = handover_reference_state(c, handover_id)
            if not any(link["blocks_completion"] for link in links):
                return 1
            linked_tasks = {link["legacy_task_id"] for link in links}
            tasks = c.execute(
                "SELECT task_id FROM handover_tasks WHERE handover_id=? AND status='pending'", (handover_id,)
            )
            return int(any(task[0] not in linked_tasks for task in tasks))

        c.create_function("audit_review_attention", 5, review_attention)
        c.create_function("audit_handover_attention", 2, handover_attention)
        c.create_function("audit_agent", 1, AGENTS.get, deterministic=True)
        c.create_function("audit_label", 1, label, deterministic=True)
        c.create_function("audit_timestamp", 1, _timestamp, deterministic=True)
        yield c, actor


def _where(args, params):
    clauses = []
    for key, field in FILTERS.items():
        values = list(dict.fromkeys(args.getlist(key)))
        if not values:
            continue
        if len(values) > 25 or any(not value.strip() or len(value) > 180 for value in values):
            raise ValueError(f"Invalid activity {key} filter")
        names = [f"{key}{index}" for index in range(len(values))]
        params.update(zip(names, values))
        matched = ",".join(":" + name for name in names)
        clauses.append(
            f"(status IN ({matched}) OR worker_status IN ({matched}))"
            if key == "status"
            else f"{field} IN ({matched})"
        )
    start, end = args.get("from"), args.get("to")
    if start and end and start > end:
        raise ValueError("From date must be on or before To date")
    for key, value, op, offset in (("start", start, ">=", 0), ("end", end, "<", 1)):
        if not value:
            continue
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError("Use YYYY-MM-DD for activity dates")
        try:
            params[key] = (date.fromisoformat(value) + timedelta(days=offset)).isoformat() + "T00:00:00+08:00"
        except ValueError, OverflowError:
            raise ValueError("Invalid activity date") from None
        clauses.append(f"stamp {op} audit_timestamp(:{key})")
    search = args.get("q", "").strip()
    if len(search) > 180:
        raise ValueError("Activity search is limited to 180 characters")
    if search:
        params["search"] = search.lower()
        expressions = (
            "title",
            "actor",
            "agent",
            "audit_agent(agent)",
            "action",
            "event_type",
            "patient_id",
            "encounter_id",
            "event_id",
            "source_id",
            "correlation_id",
            "reason",
            "status",
        )
        fields = " || ' ' || ".join(f"COALESCE({field},'')" for field in expressions)
        clauses.append(f"instr(lower({fields}), :search)>0")
    preset = PRESETS.get(args.get("preset", "all"))
    if preset is None:
        raise ValueError("Unknown activity preset")
    return " AND ".join([DISPLAYED_RECORD, preset, *clauses])


SUMMARY = """source,source_id,timestamp,category,actor,initiator,agent,audit_agent(agent) AS agent_label,
    action,title,status,patient_id,
    encounter_id,event_id,event_type,correlation_id,causation_id,severity,attention,
    CASE WHEN attention THEN owner END AS owner,domain,entity_id,
    worker_status,
    EXISTS (SELECT 1 FROM simulation_runs r WHERE r.encounter_id=feed.encounter_id) AS is_simulation"""


def _row(row):
    item = dict(row)
    item["attention"] = bool(item["attention"])
    item["is_simulation"] = bool(item["is_simulation"])
    if item["source"] == "risk_predictions" and item["severity"]:
        item["title"] = f"Current urgency assessed as {item['severity']}"
    return item


def list_activity(repository, token, args):
    with _activity_read(repository, token) as (c, _actor):
        watermarks = _read_position(c, args.get("position"))
        params = dict(watermarks)
        where = _where(args, params)
        order = SORTS.get(args.get("sort", "newest"))
        page = args.get("page", "1")
        if not order or not re.fullmatch(r"[1-9][0-9]{0,7}", page):
            raise ValueError("Invalid activity sort or page")
        total = c.execute(f"{BASE} SELECT COUNT(*) FROM feed WHERE {where}", params).fetchone()[0]
        page = min(int(page), max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE))
        params.update(limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE)
        records = c.execute(
            f"{BASE} SELECT {SUMMARY} FROM feed WHERE {where} ORDER BY {order} LIMIT :limit OFFSET :offset",
            params,
        )
        options = {}
        if args.get("options") == "1":
            # Exact patient, encounter and correlation searches avoid unbounded lists of identifiers.
            for key, column in (
                ("status", "status"),
                ("agent", "agent"),
                ("event_type", "event_type"),
                ("action", "action"),
            ):
                values = f"SELECT DISTINCT {column} FROM feed WHERE {column} IS NOT NULL AND {DISPLAYED_RECORD}"
                if key == "status":
                    values += f" UNION SELECT worker_status FROM feed WHERE worker_status IS NOT NULL AND {DISPLAYED_RECORD}"
                options[key] = [
                    {
                        "value": value,
                        "label": AGENTS.get(value, label(value)) if key == "agent" else label(value),
                    }
                    for (value,) in c.execute(f"{BASE} {values} ORDER BY 1 LIMIT 250", params)
                ]
        return {
            "rows": [_row(row) for row in records],
            "total": total,
            "page": page,
            "page_size": PAGE_SIZE,
            "position": ".".join(map(str, watermarks.values())),
            "options": options,
            "has_activity": any(watermarks.values()),
        }


def _saved(c, source, source_id):
    if not source_id:
        return None
    spec = SOURCES[source]
    identifier = spec.id.replace("e.", "s.")
    row = c.execute(f"SELECT s.* FROM {TABLES[source]} s WHERE {identifier}=?", (source_id,)).fetchone()
    return _evidence(TABLES[source], row) if row else None


def _review_details(c, item):
    alert_id = (
        item["entity_id"]
        if item["source"] in {"alerts", "staff_decisions", "alert_acknowledgements", "alert_review_commands"}
        else None
    )
    if not alert_id and item["source"] in {"risk_predictions", "forecast_predictions"}:
        field = "forecast_prediction_id" if item["source"] == "forecast_predictions" else "prediction_id"
        matches = c.execute(
            f"SELECT a.alert_id FROM alerts a JOIN workflow_events e ON e.event_id=a.event_id "
            f"WHERE a.{field}=? OR json_extract(e.payload, '$.{field}')=? LIMIT 2",
            (item["source_id"], item["source_id"]),
        ).fetchall()
        alert_id = matches[0][0] if len(matches) == 1 else None
    alert = _saved(c, "alerts", alert_id)
    if not alert:
        return None

    recommendation = {
        "timestamp": alert["created_at"],
        "actor": AGENTS["coordinator"],
    }
    if alert["lab_review_kind"]:
        evidence = alert["evidence"] or {}
        recommendation.update(
            laboratory=True,
            reason=alert["required_action"],
            severity=alert["lab_severity"],
            lab_result_id=alert["lab_result_id"],
            lab_review_kind=alert["lab_review_kind"],
            classification=evidence.get("classification"),
            panel=evidence.get("panel"),
            specimen_id=evidence.get("specimen_id"),
        )
    else:
        origin = _saved(c, "workflow_events", alert["event_id"])
        payload = origin["payload"]
        # A retained current alert can be refreshed. The origin still holds its initial assessment.
        result = payload.get("result") or {}
        current_prediction = _saved(
            c, "risk_predictions", payload.get("prediction_id") or alert["prediction_id"]
        )
        forecast = _saved(c, "forecast_predictions", alert["forecast_prediction_id"]) or {}
        recommendation.update(
            reason=result.get("reason") or alert["required_action"],
            severity=result.get("urgency_label") or (current_prediction or {}).get("urgency"),
            forecast_probability=forecast.get("probability"),
            forecast_threshold=forecast.get("threshold"),
            horizon_minutes=forecast.get("horizon_minutes"),
            probabilities=result.get("probabilities") or (current_prediction or {}).get("probabilities"),
            reference=result.get("reference_rule_explanation"),
        )
    decisions = [
        _evidence("staff_decisions", row)
        for row in c.execute(
            "SELECT * FROM staff_decisions WHERE alert_id=? ORDER BY created_at,decision_id", (alert_id,)
        )
    ]
    history = [
        _evidence("alert_review_commands", row)
        for row in c.execute(
            "SELECT * FROM alert_review_commands WHERE alert_id=? ORDER BY recorded_at,command_id",
            (alert_id,),
        )
    ]
    disposition = decisions[-1] if decisions else None
    if alert["lab_review_kind"] == "recollection" and alert["status"] == "resolved":
        disposition = c.execute(
            "SELECT l.actor,l.created_at FROM decision_logs l JOIN workflow_events e ON e.event_id=l.event_id "
            "JOIN workflow_events trigger ON trigger.event_id=? AND e.sequence>trigger.sequence "
            "WHERE e.correlation_id=trigger.correlation_id AND l.action='lab_recollection_closed' "
            "ORDER BY e.sequence LIMIT 1",
            (alert["event_id"],),
        ).fetchone()
    return {
        "recommendation": recommendation,
        "decisions": decisions,
        "history": history,
        "outcome": {
            "status": alert["status"],
            "staff_urgency": alert["staff_urgency"],
            "owner": alert["owner"],
            "timestamp": disposition["created_at"] if disposition else alert["acknowledged_at"],
            "actor": disposition["actor"] if disposition else alert["acknowledged_by"],
        },
        "acknowledgement": {"actor": alert["acknowledged_by"], "timestamp": alert["acknowledged_at"]},
    }


def _schedule_details(c, item):
    if item["domain"] != "schedule" or item["category"] != "decision":
        return None
    transitions = [
        _evidence("schedule_history", row)
        for row in c.execute(
            "SELECT * FROM schedule_history WHERE appointment_id=? ORDER BY sequence", (item["entity_id"],)
        )
    ]
    if not transitions:
        return None
    return {
        "proposal": next((row for row in transitions if row["action"] == "schedule_assessed"), None),
        "decisions": [
            row
            for row in transitions
            if row["action"]
            in {
                "confirm",
                "cancel",
                "priority_proposed",
                "priority_approved",
                "priority_rejected",
            }
        ],
        "outcome": transitions[-1],
    }


def activity_detail(repository, token, source, identity):
    with _activity_read(repository, token) as (c, _actor):
        if source not in SOURCES or len(identity) > 180:
            return None
        params = _read_position(c)
        params.update(source=source, identity=identity)
        row = c.execute(
            f"{BASE} SELECT {SUMMARY},reason FROM feed WHERE source=:source AND source_id=:identity", params
        ).fetchone()
        if row is None:
            return None
        item = _row(row)
        evidence = _saved(c, source, identity)
        event = _saved(c, "workflow_events", item["event_id"])
        review = _review_details(c, item)
        matching_audits = []
        if source == "agent_actions":
            matching_audits = [
                _evidence("decision_logs", log)
                for log in c.execute(
                    "SELECT * FROM decision_logs WHERE event_id=? AND actor=? AND action=? "
                    "AND outcome='completed' AND (reason=? OR substr(reason,1,length(?)+1)=? || ' ') "
                    "ORDER BY created_at,log_id LIMIT ?",
                    (
                        item["event_id"],
                        item["actor"],
                        item["action"],
                        evidence["reason"],
                        evidence["reason"],
                        evidence["reason"],
                        RELATED_LIMIT,
                    ),
                )
            ]
        related = []
        if item["encounter_id"] and (item["correlation_id"] or item["entity_id"]):
            params.update(
                correlation=item["correlation_id"],
                encounter=item["encounter_id"],
                patient=item["patient_id"],
                cause=item["causation_id"],
                event=item["event_id"],
                domain=item["domain"],
                entity=item["entity_id"],
                handover=(evidence.get("command_payload") or {}).get("handover_id")
                if source == "alert_review_commands"
                else None,
            )
            related = [
                _row(link)
                for link in c.execute(
                    f"""{BASE} SELECT {SUMMARY} FROM feed WHERE encounter_id=:encounter AND patient_id=:patient
                        AND (correlation_id=:correlation OR (domain=:domain AND entity_id=:entity)
                            OR (domain='handover' AND entity_id=:handover))
                        AND {DISPLAYED_RECORD}
                        AND NOT (source=:source AND source_id=:identity)
                        ORDER BY CASE WHEN event_id=:cause THEN 0
                                      WHEN event_id=:event THEN 1 ELSE 2 END,
                                 stamp DESC,source,source_id LIMIT {RELATED_LIMIT}""",
                    params,
                )
            ]
        return {
            "item": item,
            "event": event,
            "evidence": evidence,
            "review": review,
            "schedule": _schedule_details(c, item),
            "matching_audits": matching_audits,
            "related": related,
        }


def recovery_events(repository, token, page):
    with _activity_read(repository, token) as (c, actor):
        if actor["role"] != "admin":
            raise PermissionError("Only administrators can retry worker events")
        if not re.fullmatch(r"[1-9][0-9]{0,7}", page):
            raise ValueError("Invalid worker recovery page")
        rows = c.execute(
            "SELECT event_id,event_type,last_error,retry_count FROM workflow_events "
            "WHERE processing_status='failed' AND retry_count<3 ORDER BY sequence DESC LIMIT ? OFFSET ?",
            (PAGE_SIZE + 1, (int(page) - 1) * PAGE_SIZE),
        ).fetchall()
        return {"events": [dict(row) for row in rows[:PAGE_SIZE]], "has_more": len(rows) > PAGE_SIZE}
