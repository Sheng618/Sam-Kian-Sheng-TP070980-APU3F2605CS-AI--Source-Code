"""Evidence for the existing agents, derived from a saved laboratory transition."""

import json

from core.events import AgentError
from core.lab_workflow import classify_measurement

LAB_TRIGGER_STATUS = {"lab.specimen_rejected": "rejected", "lab.released": "released"}
LAB_EVALUATED = "lab.evaluated"
LAB_ROUTING_EVENTS = (*LAB_TRIGGER_STATUS, LAB_EVALUATED)


def evaluate_lab_transition(event, record):
    request, transition = record["request"], record["transition"]
    try:
        specimen = json.loads(transition["specimen"])
        matches = (
            request["result_id"] == event.correlation_id == event.payload["result_id"]
            and request["patient_id"] == event.patient_id
            and request["encounter_id"] == event.encounter_id
            and request["panel_code"]
            and transition["event_id"] == event.event_id
            and transition["result_id"] == request["result_id"]
            and transition["revision"] == event.payload["revision"]
            and transition["status"] == LAB_TRIGGER_STATUS[event.event_type]
            and transition["actor"] == event.source_agent
            and specimen["specimen_id"] == event.payload["specimen_id"]
            and event.payload["synthetic"] is True
        )
        if not matches:
            raise AgentError("Laboratory event does not match its saved transition")
        evidence = {
            "result_id": request["result_id"],
            "panel_code": request["panel_code"],
            "panel": request["test_name"],
            "requester": request["requested_by"],
            "specimen_id": specimen["specimen_id"],
            "specimen": specimen,
            "trigger": "rejection",
            "measurements": None,
            "classification": None,
        }
        if event.event_type == "lab.specimen_rejected":
            if not specimen["rejection_reason"]:
                raise AgentError("A specimen rejection requires a saved reason")
            return evidence
        if (
            request["status"] != "released"
            or request["release_event_id"] != event.event_id
            or request["verified_by"] != event.source_agent
            or request["measurements"] != transition["measurements"]
        ):
            raise AgentError("Laboratory release has no matching verified results")
        measurements = json.loads(transition["measurements"])
        readings = measurements["readings"]
        derived = [classify_measurement(reading["value"], reading) for reading in readings]
        if not readings or derived != [reading["classification"] for reading in readings]:
            raise AgentError("Laboratory classifications do not match the saved demonstration rules")
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise AgentError("Invalid saved laboratory evidence") from error
    overall = "normal"
    classifications = set(derived)
    if classifications & {"critical_low", "critical_high"}:
        overall = "critical"
    elif classifications & {"low", "high"}:
        overall = "abnormal"
    return {**evidence, "trigger": "release", "measurements": measurements, "classification": overall}
