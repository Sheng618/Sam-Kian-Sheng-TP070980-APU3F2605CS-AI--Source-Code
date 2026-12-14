"""Source-backed work in staff handovers. Reviewing a handover never writes to an alert."""

import json
from collections import Counter

from core.review_freshness import review_observations


def severe_review(alert):
    if alert["urgency"] in {"high", "critical"}:
        return True
    evidence = alert.get("evidence") or {}
    if isinstance(evidence, str):
        evidence = json.loads(evidence)
    trigger = (evidence.get("reference_rule_explanation") or {}).get("observed_trigger")
    return trigger in {"aggregate_at_least_7", "aggregate_5_to_6"}


def captured_purpose(c, alert, patient_id, encounter_id):
    if alert["status"] == "resolved" or alert.get("lab_review_kind"):
        return "context"
    if not alert.get("forecast_prediction_id") and not severe_review(alert):
        state = review_observations(c, patient_id, encounter_id, alert["current_observation_id"])
        if state["review_freshness"] == "superseded":
            return "context"
    return "requires_review"


def legacy_alert_matches(c, handover_id):
    """Only link exact, unique lines with a matching captured source and submitted draft."""
    handover = c.execute(
        "SELECT h.*,d.source_snapshot,d.generated_tasks,d.outstanding_work "
        "FROM handovers h JOIN handover_drafts d ON d.draft_id=h.source_draft_id "
        "AND d.patient_id=h.patient_id AND d.encounter_id=h.encounter_id AND d.prepared_by=h.outgoing_owner "
        "WHERE h.handover_id=? AND h.workflow_version=1 AND h.status IN ('pending','acknowledged') "
        "AND d.generator_version IN ('administrative_templates_v1','administrative_templates_v2',"
        "'administrative_templates_v3','administrative_templates_v4')",
        (handover_id,),
    ).fetchone()
    if not handover:
        return []
    snapshot = json.loads(handover["source_snapshot"])
    if snapshot != json.loads(handover["context_snapshot"]):
        return []
    encounter = snapshot.get("encounter", {})
    if (encounter.get("patient_id"), encounter.get("encounter_id")) != (
        handover["patient_id"],
        handover["encounter_id"],
    ):
        return []
    generated = json.loads(handover["generated_tasks"])
    generated_counts = Counter(generated)
    tasks = c.execute("SELECT * FROM handover_tasks WHERE handover_id=?", (handover_id,)).fetchall()
    submitted_counts = Counter(task["description"] for task in tasks)
    work = [
        item
        for item in json.loads(handover["outstanding_work"])
        if item.get("Source table") == "alerts" and item.get("Work") == "Review advisory alert"
    ]
    work_counts = Counter(item["Source ID"] for item in work)
    sources = snapshot.get("alerts", [])
    counts = Counter(a["alert_id"] for a in sources)
    captured = {a["alert_id"]: a for a in sources if counts[a["alert_id"]] == 1}
    live_ids = {
        r[0]
        for r in c.execute(
            "SELECT a.alert_id FROM alerts a JOIN workflow_events e ON e.event_id=a.event_id "
            "WHERE e.patient_id=? AND e.encounter_id=? "
            "AND NOT EXISTS (SELECT 1 FROM handover_alert_refs r WHERE r.handover_id=? AND r.alert_id=a.alert_id)",
            (handover["patient_id"], handover["encounter_id"], handover_id),
        )
    }
    descriptions = {
        f"{item['Work']} [alerts:{item['Source ID']}]": item["Source ID"]
        for item in work
        if work_counts[item["Source ID"]] == 1
    }
    matches = []
    for task in tasks:
        description = task["description"]
        alert_id = descriptions.get(description)
        if (
            alert_id not in live_ids
            or alert_id not in captured
            or submitted_counts[description] != 1
            or generated_counts[description] != 1
            or task["position"] >= len(generated)
            or generated[task["position"]] != description
        ):
            continue
        alert = captured[alert_id]
        matches.append(
            {
                "handover_id": handover_id,
                "task_id": task["task_id"],
                "alert_id": alert_id,
                "captured_revision": alert["revision"],
                # Old drafts had no captured freshness. Keep every proven open source required
                # and follow routine successors instead of claiming to reconstruct that state.
                "purpose": "context" if alert["status"] == "resolved" else "requires_review",
            }
        )
    return matches


def attach_legacy_matches(c, matches):
    c.executemany(
        "INSERT INTO handover_alert_refs(handover_id,alert_id,captured_revision,purpose,legacy_task_id) "
        "VALUES (:handover_id,:alert_id,:captured_revision,:purpose,:task_id)",
        matches,
    )


def handover_reference_state(c, handover_id):
    """Compute blockers at the moment of the read or the guarded write."""
    rows = c.execute(
        "SELECT r.*,a.status,a.urgency,a.evidence,a.revision AS live_revision,"
        "a.current_observation_id,a.forecast_prediction_id,a.lab_result_id,e.patient_id,e.encounter_id "
        "FROM handover_alert_refs r JOIN alerts a ON a.alert_id=r.alert_id "
        "JOIN workflow_events e ON e.event_id=a.event_id WHERE r.handover_id=? ORDER BY r.alert_id",
        (handover_id,),
    )
    result = []
    for row in rows:
        ref = dict(row)
        ref["after_capture"] = False
        ref["source_status"] = ref["status"]
        ref["effective_alert_id"] = ref["alert_id"]
        required = ref["purpose"] == "requires_review" and ref["status"] != "resolved"
        if required and not ref["forecast_prediction_id"] and not severe_review(ref):
            current = review_observations(
                c, ref["patient_id"], ref["encounter_id"], ref["current_observation_id"]
            )
            if current["review_freshness"] != "current":
                ref["status"] = current["review_freshness"]
                ref["effective_alert_id"] = None
                if ref["status"] == "superseded":
                    successor = c.execute(
                        "SELECT a.alert_id,a.status FROM alerts a JOIN workflow_events e ON e.event_id=a.event_id "
                        "WHERE a.current_observation_id=? AND e.patient_id=? AND e.encounter_id=? "
                        "AND a.forecast_prediction_id IS NULL ORDER BY e.sequence DESC LIMIT 1",
                        (current["latest_observation_id"], ref["patient_id"], ref["encounter_id"]),
                    ).fetchone()
                    if successor:
                        ref["effective_alert_id"], ref["status"] = successor
        ref["blocks_completion"] = required and ref["status"] != "resolved"
        for key in ("evidence", "current_observation_id", "forecast_prediction_id"):
            del ref[key]
        if ref["lab_result_id"] is None:
            del ref["lab_result_id"]
        result.append(ref)
    represented = {ref["effective_alert_id"] for ref in result if ref["blocks_completion"]}
    # A severe signal can arrive during the shift and be superseded before the
    # receiver opens the handover. It still needs its own human disposition.
    live_warnings = c.execute(
        "SELECT h.handover_id,e.patient_id,e.encounter_id,a.alert_id,a.status,a.urgency,a.evidence,"
        "a.revision AS live_revision, NOT EXISTS (SELECT 1 FROM json_each(h.context_snapshot,'$.alerts') s "
        "WHERE json_extract(s.value,'$.alert_id')=a.alert_id) AS after_capture "
        "FROM handovers h JOIN workflow_events e ON e.patient_id=h.patient_id AND e.encounter_id=h.encounter_id "
        "JOIN alerts a ON a.event_id=e.event_id LEFT JOIN handover_drafts d ON d.draft_id=h.source_draft_id "
        "WHERE h.handover_id=? AND h.status IN ('pending','acknowledged') AND a.status!='resolved' "
        "AND a.forecast_prediction_id IS NULL AND a.lab_review_kind IS NULL "
        "AND (d.generator_version='administrative_templates_v5' OR EXISTS "
        "(SELECT 1 FROM handover_alert_refs link WHERE link.handover_id=h.handover_id)) "
        "AND NOT EXISTS (SELECT 1 FROM handover_alert_refs r WHERE r.handover_id=h.handover_id "
        "AND r.alert_id=a.alert_id) ORDER BY e.sequence",
        (handover_id,),
    )
    for row in live_warnings:
        ref = dict(row)
        if ref["alert_id"] in represented or not severe_review(ref):
            continue
        ref.pop("evidence")
        ref.update(
            captured_revision=None,
            purpose="requires_review",
            legacy_task_id=None,
            source_status=ref["status"],
            effective_alert_id=ref["alert_id"],
            blocks_completion=True,
            after_capture=bool(ref["after_capture"]),
        )
        result.append(ref)
    return result
