"""Authenticated, atomic submission of read-only synthetic eligibility checks."""

import json

from core.events import Event
from core.insurance_workflow import validate_request


class InsuranceServices:
    def submit_insurance_request(self, token, patient_id, encounter_id, policy_id, scenario, event_id):
        payload = {
            "request_id": event_id,
            "policy_id": policy_id,
            "scenario": scenario,
            "synthetic": True,
        }
        validate_request(payload)
        with self.authorised(token, "request_insurance") as (c, actor):
            event = Event.new(
                patient_id, encounter_id, "insurance.requested", actor["username"], payload, event_id
            )
            if c.execute("SELECT 1 FROM workflow_events WHERE event_id=?", (event_id,)).fetchone():
                self.repo.enqueue(c, event)
                return event_id
            encounter = c.execute(
                "SELECT e.status,p.status patient_status,p.synthetic FROM encounters e JOIN patients p "
                "ON p.patient_id=e.patient_id WHERE e.encounter_id=? AND e.patient_id=?",
                (encounter_id, patient_id),
            ).fetchone()
            if (
                not encounter
                or encounter["status"] != "open"
                or encounter["patient_status"] != "active"
                or encounter["synthetic"] != 1
            ):
                raise ValueError("Select an active synthetic patient with an open matching encounter")
            self.repo.enqueue(c, event)
            c.execute(
                "INSERT INTO api_requests(request_id,event_id,service,payload,status,created_at) "
                "VALUES (?,?,'insurance',?,'pending',?)",
                (event_id, event_id, json.dumps(payload), event.received_at),
            )
            c.execute(
                "INSERT INTO insurance_checks(request_id,event_id,patient_id,encounter_id,policy_id,"
                "scenario,requested_by,requested_at,status) VALUES (?,?,?,?,?,?,?,?,'pending')",
                (
                    event_id,
                    event_id,
                    patient_id,
                    encounter_id,
                    policy_id,
                    scenario,
                    actor["username"],
                    event.received_at,
                ),
            )
            c.execute(
                "INSERT INTO insurance_history(request_id,status,recorded_at,actor,reason) VALUES (?,'pending',?,?,?)",
                (
                    event_id,
                    event.received_at,
                    actor["username"],
                    "Eligibility check submitted; awaiting the separate worker",
                ),
            )
            self.repo.audit(
                c,
                actor["username"],
                "submit_insurance_request",
                "Synthetic eligibility check saved as pending",
                event=event,
            )
        return event_id
