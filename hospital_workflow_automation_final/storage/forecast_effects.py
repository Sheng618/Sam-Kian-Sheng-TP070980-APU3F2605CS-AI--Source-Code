"""Validated, atomic persistence for future forecasts and their separate review alerts."""

import json
import math
from datetime import datetime, timedelta

from core.events import AgentError, utcnow
from core.forecast_profiles import allowed_forecast_threshold
from core.forecast_workflow import FORECAST_STATUSES, MAX_QUEUE_AGE_MINUTES, forecast_alert_policy
from core.risk_workflow import identity
from core.simulation_context import forecast_window, simulation_context


def _timestamp(value):
    if not isinstance(value, str):
        raise AgentError("Forecast timestamps must be strings")
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError as error:
        raise AgentError("Invalid forecast timestamp") from error
    if timestamp.utcoffset() is None:
        raise AgentError("Forecast timestamps need a timezone")
    return timestamp


def _validate_result(c, repo, event, result):
    from core.forecast_features import ENDPOINT_VERSION, FEATURE_VERSION

    source = repo.forecast_context(c, event)
    if (
        result.get("patient_id") != event.patient_id
        or result.get("encounter_id") != event.encounter_id
        or result.get("source_event_id") != source["source_event_id"]
        or result.get("prediction_as_of") != source["prediction_as_of"]
        or result.get("feature_version") != FEATURE_VERSION
        or result.get("endpoint_version") != ENDPOINT_VERSION
        or result.get("horizon_minutes") != 30
        or result.get("lookback_minutes") != 30
        or result.get("advisory_only") is not True
    ):
        raise AgentError("Forecast identity, source or version mismatch")
    status = result.get("prediction_status")
    probability, threshold = result.get("probability"), result.get("threshold")
    if status not in FORECAST_STATUSES:
        raise AgentError("Unknown forecast status")
    policy_version = result.get("model_version") if status == "ready" else None
    if not allowed_forecast_threshold(policy_version, threshold):
        raise AgentError("Invalid forecast threshold")
    if status == "ready":
        if (
            type(probability) not in (float, int)
            or not math.isfinite(probability)
            or not 0 <= probability <= 1
            or not isinstance(result.get("model_version"), str)
            or not result["model_version"].strip()
        ):
            raise AgentError("Ready forecast requires a finite probability and model version")
    elif probability is not None:
        raise AgentError("Unavailable forecast cannot carry a probability")
    evaluated = _timestamp(result.get("evaluated_at"))
    if evaluated < _timestamp(result["prediction_as_of"]):
        raise AgentError("Forecast evaluated before its source was available")
    if source.get("simulation"):
        simulation = source["simulation"]
        if (
            result.get("simulation_run_id") != simulation["run_id"]
            or result.get("simulation_tick") != simulation["tick"]
            or result.get("wall_source_received_at") != source["wall_source_received_at"]
            or evaluated > _timestamp(simulation["clinical_evaluated_at"])
        ):
            raise AgentError("Forecast simulation clock or provenance mismatch")
        age = (
            _timestamp(result.get("evaluated_wall_at")) - _timestamp(source["wall_source_received_at"])
        ).total_seconds() / 60
    else:
        age = (evaluated - _timestamp(result["prediction_as_of"])).total_seconds() / 60
    if age < 0:
        raise AgentError("Forecast evaluated before its wall-clock receipt")
    guard = forecast_window(source, patient_id=event.patient_id, encounter_id=event.encounter_id)
    if age > MAX_QUEUE_AGE_MINUTES:
        if status != "insufficient_data":
            raise AgentError("Delayed source cannot receive a live forecast")
    elif guard["prediction_status"] != "ready":
        if status != guard["prediction_status"]:
            raise AgentError("Forecast bypassed the history readiness guard")
    elif status not in {"ready", "error"}:
        raise AgentError("Ready history requires a prediction or explicit model failure")
    if status == "ready" and result.get("features") != guard["features"]:
        raise AgentError("Forecast features differ from available history")
    source_ids = result.get("source_event_ids")
    allowed = {snapshot["batch_event_id"] for snapshot in source["snapshots"]}
    if (
        not isinstance(source_ids, list)
        or not all(isinstance(item, str) for item in source_ids)
        or len(source_ids) != len(set(source_ids))
        or not set(source_ids) <= allowed
        or (status == "ready" and source["source_event_id"] not in source_ids)
        or source_ids != result.get("source_observation_ids")
        or (status == "ready" and source_ids != guard["source_observation_ids"])
    ):
        raise AgentError("Forecast history must match available source observations")
    json.dumps(result, allow_nan=False)


def validate_forecast_output(c, event, agent, output):
    """Only the persisted ready result can become an advisory routing event."""
    if agent.name != "patient_risk" or event.event_type != "forecast.requested":
        raise AgentError("Unsupported forecast event owner")
    row = c.execute(
        "SELECT * FROM forecast_predictions WHERE forecast_prediction_id=? AND event_id=?",
        (output.payload.get("forecast_prediction_id"), event.event_id),
    ).fetchone()
    if (
        row is None
        or row["prediction_status"] != "ready"
        or output.source_agent != "patient_risk"
        or json.loads(row["evidence"]) != output.payload.get("result")
    ):
        raise AgentError("Forecast event must match its persisted ready result")


def apply_forecast_record(c, repo, event, agent, record):
    kind = record["kind"]
    if kind == "forecast_prediction":
        if agent.name != "patient_risk" or event.event_type != "forecast.requested":
            raise AgentError("Unsupported forecast prediction owner")
        _, vitals_event_id = repo.forecast_origin(c, event)
        prediction_id = identity(vitals_event_id, "forecast_prediction")
        if record.get("forecast_prediction_id") != prediction_id:
            raise AgentError("Forecast prediction identity mismatch")
        result = record["result"]
        _validate_result(c, repo, event, result)
        c.execute(
            "INSERT INTO forecast_predictions (forecast_prediction_id,event_id,source_event_id,"
            "prediction_status,probability,threshold,horizon_minutes,lookback_minutes,prediction_as_of,"
            "evaluated_at,model_version,feature_version,endpoint_version,evidence,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                prediction_id,
                event.event_id,
                result["source_event_id"],
                result["prediction_status"],
                result["probability"],
                result["threshold"],
                result["horizon_minutes"],
                result["lookback_minutes"],
                result["prediction_as_of"],
                result["evaluated_at"],
                result["model_version"],
                result["feature_version"],
                result["endpoint_version"],
                json.dumps(result, allow_nan=False),
                utcnow(),
            ),
        )
        return
    if kind != "forecast_alert" or agent.name != "coordinator" or event.event_type != "forecast.assessed":
        raise AgentError("Unsupported forecast alert owner")
    prediction = c.execute(
        "SELECT f.*,e.patient_id,e.encounter_id FROM forecast_predictions f "
        "JOIN workflow_events e ON e.event_id=f.event_id WHERE f.forecast_prediction_id=?",
        (record.get("forecast_prediction_id"),),
    ).fetchone()
    if (
        prediction is None
        or prediction["event_id"] != event.causation_id
        or prediction["patient_id"] != event.patient_id
        or prediction["encounter_id"] != event.encounter_id
        or event.payload.get("forecast_prediction_id") != prediction["forecast_prediction_id"]
    ):
        raise AgentError("Forecast alert prediction association mismatch")
    evidence = json.loads(prediction["evidence"])
    if evidence != event.payload.get("result"):
        raise AgentError("Forecast event evidence differs from stored prediction")
    alert = forecast_alert_policy(evidence)
    if evidence["prediction_status"] != "ready" or record.get("alert") != alert:
        raise AgentError("Forecast review must match the stored advisory policy")
    simulation = simulation_context(c, event)
    published_at = utcnow()
    if alert is not None:
        attempted_at = simulation["clinical_evaluated_at"] if simulation else published_at
        window_end = _timestamp(prediction["prediction_as_of"]) + timedelta(
            minutes=prediction["horizon_minutes"]
        )
        if _timestamp(attempted_at) >= window_end:
            repo.audit(
                c,
                agent.name,
                "forecast_alert_expired",
                f"Forecast expired at {window_end.isoformat()}. Publication attempted at {attempted_at}.",
                event=event,
            )
            return
    if simulation and simulation["latest_endpoint_at"] is not None:
        repo.audit(
            c,
            agent.name,
            "forecast_alert_superseded",
            "The monitor already observed the first high/critical reference state",
            event=event,
        )
        return
    # Detached computation can finish after a newer submission. Keep the historical
    # result, but do not let it create or revise a current review over newer evidence.
    newer = c.execute(
        "SELECT 1 FROM workflow_events WHERE patient_id=? AND encounter_id=? "
        "AND event_type='observations.submitted' AND sequence > "
        "(SELECT sequence FROM workflow_events WHERE event_id=?) LIMIT 1",
        (event.patient_id, event.encounter_id, prediction["source_event_id"]),
    ).fetchone()
    if newer:
        repo.audit(
            c, agent.name, "forecast_alert_superseded", "Newer readings already submitted", event=event
        )
        return
    c.execute(
        "UPDATE alerts SET revision=revision+1 WHERE status IN ('open','acknowledged') "
        "AND forecast_prediction_id IS NOT NULL AND event_id IN "
        "(SELECT event_id FROM workflow_events WHERE patient_id=? AND encounter_id=?)",
        (event.patient_id, event.encounter_id),
    )
    if alert is None:
        return
    if simulation:
        if simulation["purpose"] != "canonical":
            raise AgentError("Only canonical monitor forecasts can publish warnings")
        run = c.execute(
            "SELECT current_tick FROM simulation_runs WHERE run_id=?", (simulation["run_id"],)
        ).fetchone()
        c.execute(
            "INSERT OR IGNORE INTO simulation_warnings "
            "(forecast_prediction_id,run_id,tick,clinical_at,published_at) VALUES (?,?,?,?,?)",
            (
                prediction["forecast_prediction_id"],
                simulation["run_id"],
                run["current_tick"],
                simulation["clinical_evaluated_at"],
                published_at,
            ),
        )
    # An active review belongs to the encounter and forecast endpoint across model changes.
    previous = c.execute(
        "SELECT a.alert_id FROM alerts a JOIN workflow_events e ON e.event_id=a.event_id "
        "JOIN forecast_predictions f ON f.forecast_prediction_id=a.forecast_prediction_id "
        "WHERE e.patient_id=? AND e.encounter_id=? AND f.endpoint_version=? AND f.horizon_minutes=? "
        "AND a.status IN ('open','acknowledged') ORDER BY a.created_at,a.alert_id LIMIT 1",
        (event.patient_id, event.encounter_id, prediction["endpoint_version"], prediction["horizon_minutes"]),
    ).fetchone()
    if previous:
        repo.audit(
            c,
            agent.name,
            "forecast_alert_suppressed",
            "Active forecast review retained: " + previous["alert_id"],
            event=event,
        )
        return
    alert_id = identity(event.event_id, "forecast_alert")
    c.execute(
        "INSERT INTO alerts (alert_id,event_id,alert_key,indicator,urgency,status,required_action,"
        "created_at,kind,evidence,signature,forecast_prediction_id) VALUES (?,?,?,?,NULL,'open',?,?,?,?,?,?)",
        (
            alert_id,
            event.event_id,
            alert_id,
            alert["indicator"],
            alert["required_action"],
            published_at,
            alert["kind"],
            json.dumps(evidence, allow_nan=False),
            alert["signature"],
            prediction["forecast_prediction_id"],
        ),
    )
