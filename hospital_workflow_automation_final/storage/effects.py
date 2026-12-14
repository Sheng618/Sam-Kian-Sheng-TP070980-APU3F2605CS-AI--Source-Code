"""Route allowlisted worker effects to their independent storage handlers."""

from storage.forecast_effects import apply_forecast_record
from storage.insurance_effects import apply_insurance_result
from storage.lab_effects import apply_lab_result, apply_lab_routing
from storage.pharmacy_effects import apply_pharmacy_result
from storage.risk_effects import apply_records as apply_risk_records
from storage.schedule_effects import apply_schedule_proposal


def apply_records(c, repo, event, agent, records):
    for record in records:
        if record["kind"] == "lab_result":
            apply_lab_result(c, event, agent, record)
        elif record["kind"] == "lab_routing":
            apply_lab_routing(c, repo, event, agent)
        elif record["kind"] == "pharmacy_result":
            apply_pharmacy_result(c, event, agent, record)
        elif record["kind"] == "insurance_result":
            apply_insurance_result(c, event, agent, record)
        elif record["kind"] == "schedule_proposal":
            apply_schedule_proposal(c, event, agent, record)
        elif record["kind"] in {"forecast_prediction", "forecast_alert"}:
            apply_forecast_record(c, repo, event, agent, record)
        else:
            apply_risk_records(c, repo, event, agent, (record,))
