"""Validate durable forecasting requests after current advisory routing."""

from core.events import AgentError
from core.risk_workflow import alert_policy, identity


def validate_forecast_request(c, repo, event, agent, output, records):
    current = repo.risk_prediction(c, event)
    expected_record = {
        "kind": "alert",
        "prediction_id": current["prediction_id"],
        "alert": alert_policy(event.payload["result"]),
    }
    if (
        agent.name != "coordinator"
        or output.source_agent != "coordinator"
        or output.event_id != identity(event.event_id, "forecast.requested")
        or output.payload != {"prediction_id": current["prediction_id"]}
        or expected_record not in records
    ):
        raise AgentError("Forecast task requires its current advisory routing effect")
    if c.execute(
        "SELECT 1 FROM forecast_predictions WHERE forecast_prediction_id=?",
        (identity(current["event_id"], "forecast_prediction"),),
    ).fetchone():
        raise AgentError("Forecast already saved for this observation submission")
