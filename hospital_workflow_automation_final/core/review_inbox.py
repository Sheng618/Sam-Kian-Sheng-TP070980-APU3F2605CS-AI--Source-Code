"""Nurse review queue derived within the authenticated workflow snapshot."""

import json
from collections import defaultdict

from core.handover_refs import handover_reference_state, legacy_alert_matches, severe_review


def populate_inbox(c, actor, state):
    username = actor["username"]
    writable = actor["role"] in {"nurse", "admin"}
    handovers = {
        h["handover_id"]: h
        for h in state["handovers"]
        if h["workflow_version"] == 1 and h["status"] in {"pending", "acknowledged"}
    }
    visits = {row["encounter_id"]: row for row in state["encounters"]}
    visit_handovers = defaultdict(list)
    for hid, h in handovers.items():
        visit_handovers[h["encounter_id"]].append(hid)
    links = defaultdict(set)
    refs, matches = [], []
    legacy_handovers = set()
    linked_tasks, blocked = set(), set()
    for hid in handovers:
        for ref in handover_reference_state(c, hid):
            refs.append(ref)
            links[ref["alert_id"]].add(hid)
            if ref.get("effective_alert_id"):
                links[ref["effective_alert_id"]].add(hid)
            if ref.get("legacy_task_id"):
                linked_tasks.add(ref["legacy_task_id"])
            if ref["blocks_completion"]:
                blocked.add(hid)
        for match in legacy_alert_matches(c, hid):
            matches.append(match)
            legacy_handovers.add(hid)
            linked_tasks.add(match["task_id"])
            links[match["alert_id"]].add(hid)
    # Closed handovers display their recorded references, but never own live inbox work.
    closed_refs = c.execute(
        "SELECT r.*,a.status AS source_status,a.status,a.revision AS live_revision,a.lab_result_id "
        "FROM handover_alert_refs r JOIN handovers h USING(handover_id) JOIN alerts a USING(alert_id) "
        "WHERE h.status IN ('completed','cancelled')"
    )
    refs.extend(
        {**dict(r), "blocks_completion": False, "effective_alert_id": r["alert_id"]} for r in closed_refs
    )
    state["handover_alert_refs"] = refs
    state["handover_legacy_matches"] = matches
    items = []

    def add(
        source,
        table,
        identifier,
        category,
        title,
        producer,
        *,
        owner=None,
        attention=True,
        permitted=False,
        severity=None,
        freshness=None,
        handover_ids=(),
        forecast=None,
    ):
        visit = visits.get(source["encounter_id"], {})
        items.append(
            {
                "source_table": table,
                "source_id": identifier,
                "patient_id": source["patient_id"],
                "encounter_id": source["encounter_id"],
                "category": category,
                "title": title,
                "producer": producer,
                "status": source.get("status", source.get("prediction_status")),
                "severity": severity,
                "freshness": freshness,
                "owner": owner,
                "attention": attention,
                "actionable": bool(attention and writable and permitted),
                "revision": source.get("revision"),
                "received": any(handovers[h]["receiving_owner"] == username for h in handover_ids),
                "handover_ids": sorted(handover_ids),
                "is_simulation": bool(visit.get("is_simulation")),
                **(
                    {
                        "lab_result_id": source["lab_result_id"],
                        "lab_review_kind": source.get("lab_review_kind"),
                        "as_of": source["created_at"],
                    }
                    if source.get("lab_result_id")
                    else {}
                ),
                **(
                    {
                        key: forecast[key]
                        for key in ("prediction_as_of", "endpoint_version", "horizon_minutes")
                    }
                    if forecast
                    else {}
                ),
            }
        )

    forecasts = {f["forecast_prediction_id"]: f for f in state["forecasts"]}
    triggers = set()
    for alert in state["alerts"]:
        owner = alert["owner"]
        if alert.get("lab_review_kind"):
            add(
                alert,
                "alerts",
                alert["alert_id"],
                "lab_" + alert["lab_review_kind"],
                alert["required_action"]
                if alert["lab_review_kind"] == "recollection"
                else alert["indicator"],
                "Lab Results Agent",
                owner=owner,
                attention=alert["status"] != "resolved",
                permitted=owner in (None, username),
                severity=alert["lab_severity"],
                handover_ids=links[alert["alert_id"]],
            )
            continue
        fresh = alert.get("review_freshness")
        severity = alert["urgency"]
        severe = severe_review(alert)
        attention = alert["status"] != "resolved" and (fresh != "superseded" or severe)
        if alert.get("forecast_prediction_id"):
            category, title = "forecast", "Review future warning"
            triggers.add(alert["forecast_prediction_id"])
        elif alert["kind"] == "review":
            category, title = "data_quality", "Review incomplete or unavailable assessment"
            if severe:
                trigger = json.loads(alert["evidence"])["reference_rule_explanation"]["observed_trigger"]
                severity = "critical" if trigger == "aggregate_at_least_7" else "high"
                title = f"Review {severity} reference warning · incomplete assessment"
        else:
            category, title = "current", f"Current urgency · {severity or 'unavailable'}"
        if fresh == "superseded":
            title = "Earlier assessment · " + (severity or "review")
        permitted = owner in (None, username) and (
            fresh not in {"failed", "pending"} or alert["status"] == "acknowledged"
        )
        add(
            alert,
            "alerts",
            alert["alert_id"],
            category,
            title,
            "Patient Risk",
            owner=owner,
            attention=attention,
            permitted=permitted,
            severity=severity,
            freshness=fresh,
            handover_ids=links[alert["alert_id"]],
            forecast=forecasts.get(alert.get("forecast_prediction_id")),
        )

    for update in c.execute(
        "SELECT l.result_id lab_result_id,l.patient_id,l.encounter_id,l.test_name,l.status,"
        "e.completed_at created_at FROM workflow_events e JOIN lab_results l ON l.result_id=e.correlation_id "
        "AND l.release_event_id=e.causation_id AND l.patient_id=e.patient_id AND l.encounter_id=e.encounter_id "
        "WHERE e.event_type='lab.evaluated' AND e.processing_status='completed' "
        "AND l.requested_by=? ORDER BY e.sequence DESC",
        (username,),
    ):
        add(
            dict(update),
            "lab_results",
            update["lab_result_id"],
            "lab_update",
            f"{update['test_name']} results released",
            "Lab Results Agent",
            owner=username,
            attention=False,
        )

    for forecast in state["forecasts"]:
        if forecast["forecast_prediction_id"] not in triggers:
            add(
                forecast,
                "forecasts",
                forecast["forecast_prediction_id"],
                "information",
                "Forecast update",
                "Patient Risk",
                attention=False,
                handover_ids=visit_handovers[forecast["encounter_id"]],
                forecast=forecast,
            )

    pending = defaultdict(list)
    for task in state["handover_tasks"]:
        hid = task["handover_id"]
        if hid in handovers and task["status"] == "pending" and task["task_id"] not in linked_tasks:
            pending[hid].append(task)
    for hid, h in handovers.items():
        received = h["status"] == "acknowledged"
        receiver = h["receiving_owner"]
        active = visits.get(h["encounter_id"], {}).get("status") == "open"
        for task in pending[hid]:
            add(
                {**h, "status": task["status"]},
                "handover_tasks",
                task["task_id"],
                "task",
                task["description"],
                "Handover",
                owner=receiver if received else h["outgoing_owner"],
                permitted=received and receiver == username and active,
                handover_ids=[hid],
            )
        if received and hid in legacy_handovers:
            add(
                h,
                "handovers",
                hid,
                "handover",
                "Link verified checklist copies",
                "Handover",
                owner=receiver,
                permitted=receiver == username or actor["role"] == "admin",
                handover_ids=[hid],
            )
        elif not received or not pending[hid] and hid not in blocked:
            add(
                h,
                "handovers",
                hid,
                "handover",
                "Finish handover" if received else "Receive handover",
                "Handover",
                owner=receiver,
                permitted=receiver == username and active,
                handover_ids=[hid],
            )

    appointments = {a["appointment_id"]: a for a in state["appointments"]}
    for appointment in appointments.values():
        if appointment["status"] == "proposed":
            add(
                appointment,
                "appointments",
                appointment["appointment_id"],
                "task",
                "Review appointment proposal",
                "Scheduler",
                permitted=True,
            )
    for proposal in state["schedule_priority_proposals"]:
        appointment = appointments.get(proposal["appointment_id"])
        if appointment and proposal["status"] == "pending":
            add(
                {**appointment, "status": proposal["status"]},
                "schedule_priority_proposals",
                proposal["proposal_id"],
                "task",
                "Review proposed queue priority",
                "Scheduling",
                permitted=True,
            )
    state["review_inbox"] = items
