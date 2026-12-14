"""Observation lineage and review freshness within a SQLite snapshot or write transaction."""

from core.events import AgentError


def forecast_requests_query(*, scoped=False):
    scope = " AND f.patient_id=? AND f.encounter_id=?" if scoped else ""
    return (
        "SELECT f.event_id,f.patient_id,f.encounter_id,f.received_at,"
        "f.processing_status,f.last_error processing_error,f.retry_count,"
        "s.event_id source_event_id,s.received_at prediction_as_of,s.sequence source_sequence "
        "FROM workflow_events f LEFT JOIN workflow_events r ON r.event_id=f.causation_id "
        "AND r.event_type='risk.assessed' AND r.patient_id=f.patient_id "
        "AND r.encounter_id=f.encounter_id AND r.correlation_id=f.correlation_id "
        "LEFT JOIN workflow_events v ON v.event_id=r.causation_id AND v.event_type='vitals.assessed' "
        "AND v.patient_id=f.patient_id AND v.encounter_id=f.encounter_id "
        "AND v.correlation_id=f.correlation_id "
        "LEFT JOIN workflow_events s ON s.event_id=v.causation_id AND s.event_type='observations.submitted' "
        "AND s.patient_id=f.patient_id AND s.encounter_id=f.encounter_id "
        "AND s.correlation_id=f.correlation_id WHERE f.event_type='forecast.requested'"
        + scope
        + " ORDER BY s.sequence DESC,f.sequence DESC"
    )


def displayed_review_context(c, patient_id, encounter_id):
    """Read the same newest evidence and task order the inbox displayed."""
    visit = (patient_id, encounter_id)
    prediction = c.execute(
        "SELECT r.prediction_id FROM risk_predictions r JOIN workflow_events e ON e.event_id=r.event_id "
        "WHERE e.patient_id=? AND e.encounter_id=? ORDER BY e.sequence DESC LIMIT 1",
        visit,
    ).fetchone()
    forecast = c.execute(
        "SELECT f.forecast_prediction_id FROM forecast_predictions f "
        "JOIN workflow_events e ON e.event_id=f.event_id JOIN workflow_events s ON s.event_id=f.source_event_id "
        "WHERE e.patient_id=? AND e.encounter_id=? ORDER BY s.sequence DESC LIMIT 1",
        visit,
    ).fetchone()
    request = c.execute(forecast_requests_query(scoped=True) + " LIMIT 1", visit).fetchone()
    return {
        "prediction_id": prediction["prediction_id"] if prediction else None,
        "forecast_id": forecast["forecast_prediction_id"] if forecast else None,
        "request_id": request["event_id"] if request else None,
        "request_status": request["processing_status"] if request else None,
    }


def latest_observation(c, patient_id, encounter_id):
    return c.execute(
        "SELECT e.event_id,e.sequence,e.received_at FROM workflow_events e "
        "JOIN observation_batches b ON b.event_id=e.event_id "
        "WHERE e.patient_id=? AND e.encounter_id=? AND e.event_type='observations.submitted' "
        "ORDER BY e.sequence DESC LIMIT 1",
        (patient_id, encounter_id),
    ).fetchone()


def review_observations(c, patient_id, encounter_id, observation_id):
    latest = latest_observation(c, patient_id, encounter_id)
    state = {
        "latest_observation_id": latest["event_id"] if latest else None,
        "latest_observation_at": latest["received_at"] if latest else None,
        "next_observation_at": None,
        "review_freshness": "current" if latest is None else None,
    }
    if latest is None:
        return state
    if latest["event_id"] == observation_id:
        return {**state, "review_freshness": "current"}
    if observation_id:
        following = c.execute(
            "SELECT e.received_at FROM workflow_events e "
            "JOIN observation_batches b ON b.event_id=e.event_id "
            "WHERE e.patient_id=? AND e.encounter_id=? AND e.event_type='observations.submitted' "
            "AND e.sequence>(SELECT sequence FROM workflow_events WHERE event_id=?) "
            "ORDER BY e.sequence LIMIT 1",
            (patient_id, encounter_id, observation_id),
        ).fetchone()
        if following:
            state["next_observation_at"] = following["received_at"]
    if c.execute("SELECT 1 FROM alerts WHERE current_observation_id=?", (latest["event_id"],)).fetchone():
        state["review_freshness"] = "superseded"
    elif c.execute(
        "SELECT 1 FROM workflow_events WHERE patient_id=? AND encounter_id=? AND correlation_id=? "
        "AND event_type IN ('observations.submitted','vitals.assessed','risk.assessed') "
        "AND processing_status='failed'",
        (patient_id, encounter_id, latest["event_id"]),
    ).fetchone():
        state["review_freshness"] = "failed"
    else:
        state["review_freshness"] = "pending"
    return state


def alert_review_state(c, alert):
    event = c.execute(
        "SELECT patient_id,encounter_id FROM workflow_events WHERE event_id=?", (alert["event_id"],)
    ).fetchone()
    return review_observations(c, event["patient_id"], event["encounter_id"], alert["current_observation_id"])


def require_current_review(state):
    message = {
        "pending": "New observations are awaiting assessment",
        "failed": "Assessment of the latest observations failed",
        "superseded": "New observations superseded this assessment",
    }.get(state["review_freshness"])
    if message:
        raise ValueError(message + "; refresh and review the latest assessment")


def assessment_observation(c, event, prediction):
    """Resolve the submitted batch from the authenticated vitals assessment."""
    source_id = prediction["causation_id"]
    row = c.execute(
        "SELECT 1 FROM observation_batches b JOIN workflow_events e ON e.event_id=b.event_id "
        "WHERE e.event_id=? AND e.patient_id=? AND e.encounter_id=? "
        "AND e.event_type='observations.submitted' AND e.correlation_id=?",
        (source_id, event.patient_id, event.encounter_id, event.correlation_id),
    ).fetchone()
    if row is None:
        raise AgentError("Current assessment requires its saved observation submission")
    return source_id
