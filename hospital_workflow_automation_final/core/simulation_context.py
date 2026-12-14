"""Trusted simulation provenance and clock adapters outside frozen model sources."""

import json
from datetime import datetime, timedelta

from core.events import AgentError
from core.risk_workflow import identity


def _time(value):
    try:
        result = datetime.fromisoformat(value)
        if result.utcoffset() is None:
            raise ValueError("Timezone required")
        return result
    except (TypeError, ValueError) as error:
        raise AgentError("Invalid simulation timestamp") from error


def simulation_context(c, event):
    """Resolve only database-owned batch/sample links, never client metadata."""
    if not c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='simulation_batches'"
    ).fetchone():
        return None
    row = c.execute(
        "SELECT b.*,r.patient_id,r.encounter_id,r.anchor_at,r.current_tick,"
        "s.snapshot_json,s.result_json,s.clinical_at sample_clinical_at,s.batch_event_id,"
        "e.received_at,e.payload,e.patient_id source_patient_id,e.encounter_id source_encounter_id,"
        "e.correlation_id source_correlation_id,o.snapshot saved_snapshot "
        "FROM simulation_batches b JOIN simulation_runs r ON r.run_id=b.run_id "
        "JOIN simulation_samples s ON s.run_id=b.run_id AND s.tick=b.tick "
        "JOIN workflow_events e ON e.event_id=b.event_id "
        "JOIN observation_batches o ON o.event_id=b.event_id WHERE b.event_id=?",
        (event.correlation_id,),
    ).fetchone()
    if row is None:
        if c.execute("SELECT 1 FROM simulation_batches WHERE event_id=?", (event.correlation_id,)).fetchone():
            raise AgentError("Incomplete simulation sample provenance")
        if (
            event.event_type
            in {
                "observations.submitted",
                "vitals.assessed",
                "risk.assessed",
                "forecast.requested",
                "forecast.assessed",
            }
            and c.execute(
                "SELECT 1 FROM simulation_runs WHERE encounter_id=?", (event.encounter_id,)
            ).fetchone()
        ):
            raise AgentError("Simulation encounter requires trusted sample provenance")
        return None
    source_id = row["event_id"]
    vitals_id = identity(source_id, "vitals.assessed")
    risk_id = identity(vitals_id, "risk.assessed")
    request_id = identity(risk_id, "forecast.requested")
    lineage = {
        "observations.submitted": (source_id, None, None),
        "vitals.assessed": (vitals_id, source_id, "vitals_monitoring"),
        "risk.assessed": (risk_id, vitals_id, "patient_risk"),
        "forecast.requested": (request_id, risk_id, "coordinator"),
        "forecast.assessed": (identity(request_id, "forecast.assessed"), request_id, "patient_risk"),
    }
    expected = lineage.get(event.event_type)
    if (
        expected is None
        or event.event_id != expected[0]
        or event.causation_id != expected[1]
        or (expected[2] is not None and event.source_agent != expected[2])
        or event.patient_id != row["patient_id"]
        or event.encounter_id != row["encounter_id"]
        or row["source_patient_id"] != row["patient_id"]
        or row["source_encounter_id"] != row["encounter_id"]
        or row["source_correlation_id"] != source_id
        or row["batch_event_id"] != source_id
    ):
        raise AgentError("Simulation batch lineage mismatch")
    tick = row["tick"]
    purpose = row["purpose"]
    clinical = _time(row["anchor_at"]) + timedelta(seconds=tick)
    if (
        purpose not in {"warmup", "canonical", "transition"}
        or (purpose == "warmup" and tick > 0)
        or (purpose == "canonical" and (tick < 0 or tick % 300))
        or (purpose == "transition" and tick < 0)
        or row["current_tick"] < tick
        or _time(row["clinical_at"]) != clinical
        or _time(row["sample_clinical_at"]) != clinical
    ):
        raise AgentError("Simulation sample clock or purpose mismatch")
    snapshot = json.loads(row["snapshot_json"])
    if (
        snapshot != json.loads(row["saved_snapshot"])
        or snapshot != json.loads(row["payload"]).get("snapshot")
        or snapshot.get("patient_id") != event.patient_id
        or snapshot.get("encounter_id") != event.encounter_id
        or snapshot.get("synthetic") is not True
        or _time(snapshot.get("prediction_time")) != clinical
    ):
        raise AgentError("Simulation batch differs from its authoritative sample")
    endpoint = c.execute(
        "SELECT tick,clinical_at FROM simulation_samples WHERE run_id=? "
        "AND reference_label IN ('high','critical') ORDER BY tick LIMIT 1",
        (row["run_id"],),
    ).fetchone()
    evaluated = (
        clinical
        if purpose == "warmup"
        else (_time(row["anchor_at"]) + timedelta(seconds=row["current_tick"]))
    )
    return {
        "run_id": row["run_id"],
        "tick": tick,
        "purpose": purpose,
        "clinical_as_of": clinical.isoformat(),
        "clinical_evaluated_at": evaluated.isoformat(),
        "wall_source_received_at": row["received_at"],
        "endpoint_at_source": endpoint is not None and endpoint["tick"] <= tick,
        "latest_endpoint_at": endpoint["clinical_at"] if endpoint else None,
        "snapshot": snapshot,
        "cached_result": json.loads(row["result_json"]),
    }


def forecast_window(history, *, patient_id, encounter_id):
    """Apply the unchanged feature contract and the observed first-event boundary."""
    from core.forecast_features import build_window

    window = build_window(
        history["snapshots"],
        as_of=history["prediction_as_of"],
        patient_id=patient_id,
        encounter_id=encounter_id,
    )
    if history.get("simulation", {}).get("endpoint_at_source"):
        return {
            **window,
            "prediction_status": "not_at_risk",
            "reason": "prior_high_or_critical_in_simulation",
            "features": None,
        }
    return window
