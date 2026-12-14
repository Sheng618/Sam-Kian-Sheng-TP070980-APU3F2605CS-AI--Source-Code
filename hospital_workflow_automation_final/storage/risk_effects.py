"""Worker-only, allowlisted SQL effects in its atomic completion transaction."""

import json

from core.events import AgentError, utcnow
from core.review_freshness import assessment_observation, latest_observation
from core.risk_workflow import alert_policy, identity


def apply_records(c, repo, event, agent, records):
    for record in records:
        if record["kind"] == "prediction" and agent.name == "patient_risk":
            if event.event_type != "vitals.assessed" or record["prediction_id"] != identity(
                event.event_id, "prediction"
            ):
                raise AgentError("Current prediction must belong to its vitals assessment")
            result = record["result"]
            status = {"ready": "available", "invalid_input": "invalid_input"}.get(
                result["prediction_status"], "unavailable"
            )
            c.execute(
                "INSERT INTO risk_predictions VALUES (?,?,?,?,?,?,?,?)",
                (
                    record["prediction_id"],
                    event.event_id,
                    result["urgency_label"],
                    status,
                    json.dumps(result["probabilities"]) if result["probabilities"] is not None else None,
                    result["model_version"],
                    json.dumps(result, allow_nan=False),
                    utcnow(),
                ),
            )
        elif record["kind"] == "alert" and agent.name == "coordinator":
            prediction = repo.risk_prediction(c, event)
            if record.get("prediction_id") != prediction["prediction_id"] or record.get(
                "alert"
            ) != alert_policy(event.payload["result"]):
                raise AgentError("Current advisory must match its saved policy")
            alert = record["alert"]
            source_id = assessment_observation(c, event, prediction)
            latest = latest_observation(c, event.patient_id, event.encounter_id)
            if latest["event_id"] != source_id:
                repo.audit(c, agent.name, "alert_superseded", "Newer readings already submitted", event=event)
                continue
            previous = c.execute(
                "SELECT a.alert_id,a.signature,a.status FROM alerts a "
                "JOIN workflow_events e ON e.event_id=a.current_observation_id "
                "WHERE e.patient_id=? AND e.encounter_id=? ORDER BY e.sequence DESC LIMIT 1",
                (event.patient_id, event.encounter_id),
            ).fetchone()
            evidence = json.dumps(alert["evidence"], allow_nan=False)
            if (
                previous
                and previous["signature"] == alert["signature"]
                and previous["status"] in {"open", "acknowledged"}
            ):
                c.execute(
                    "UPDATE alerts SET prediction_id=?,current_observation_id=?,evidence=?,revision=revision+1 "
                    "WHERE alert_id=?",
                    (record["prediction_id"], source_id, evidence, previous["alert_id"]),
                )
                repo.audit(
                    c,
                    agent.name,
                    "alert_suppressed",
                    "Matching active alert updated with latest evidence: " + previous["alert_id"],
                    event=event,
                )
                continue
            alert_id = identity(event.event_id, "alert")
            c.execute(
                "INSERT INTO alerts (alert_id,event_id,alert_key,indicator,urgency,status,required_action,"
                "created_at,prediction_id,kind,evidence,signature,current_observation_id) "
                "VALUES (?,?,?,?,?,'open',?,?,?,?,?,?,?)",
                (
                    alert_id,
                    event.event_id,
                    alert_id,
                    alert["indicator"],
                    alert["urgency"],
                    alert["required_action"],
                    utcnow(),
                    record["prediction_id"],
                    alert["kind"],
                    evidence,
                    alert["signature"],
                    source_id,
                ),
            )
        else:
            raise AgentError("Unsupported record effect or agent owner")
