"""Authenticated, revision-checked transitions for synthetic laboratory requests."""

import json
from dataclasses import replace
from uuid import UUID

from core.events import Event
from core.lab_workflow import (
    LAB_PANELS,
    LAB_PRIORITIES,
    LAB_REJECTION_REASONS,
    LAB_SAMPLE_SCENARIOS,
    LAB_TESTS,
    validate_measurements,
    validate_request,
)
from core.risk_workflow import identity
from core.scheduling import require_active, validate_reason

MANAGE = "manage_lab"
COLLECT = "collect_lab_specimen"
TRANSITIONS = {
    "collect": ("requested", "specimen_collected", COLLECT, "lab.specimen_collected", "Specimen collected"),
    "accept": (
        "specimen_collected",
        "specimen_received",
        MANAGE,
        "lab.specimen_received",
        "Specimen accepted",
    ),
    "reject": ("specimen_collected", "rejected", MANAGE, "lab.specimen_rejected", "Specimen rejected"),
    "start_processing": (
        "specimen_received",
        "processing",
        MANAGE,
        "lab.processing_started",
        "Processing started",
    ),
    "submit_results": (
        "processing",
        "pending_verification",
        MANAGE,
        "lab.results_submitted",
        "Results submitted for verification",
    ),
    "return_for_correction": (
        "pending_verification",
        "processing",
        MANAGE,
        "lab.results_returned",
        "Results returned for correction",
    ),
    "verify_release": (
        "pending_verification",
        "released",
        MANAGE,
        "lab.released",
        "Results verified and released",
    ),
    "recollect": (
        "rejected",
        "specimen_collected",
        COLLECT,
        "lab.specimen_recollected",
        "Specimen recollected",
    ),
    "cancel": (None, "cancelled", "request_lab", "lab.cancelled", "Request cancelled"),
}
CANCELLABLE = {"requested", "specimen_collected", "specimen_received", "rejected"}
WORKER_TRANSITIONS = {"reject", "verify_release"}


def _details(action, details, panel_code):
    if not isinstance(details, dict):
        raise TypeError("Send the details for this laboratory action")
    if action == "reject" and details.keys() <= {"rejection_reason", "rejection_note"}:
        reason = details.get("rejection_reason")
        note = details.get("rejection_note", "")
        if not isinstance(reason, str) or reason not in LAB_REJECTION_REASONS:
            raise ValueError("Select a specimen rejection reason")
        if not isinstance(note, str) or len(note.strip()) > 500 or (reason == "other" and not note.strip()):
            raise ValueError("Enter a rejection note of 1 to 500 characters for Other")
        return {"rejection_reason": reason, "rejection_note": note.strip()}
    if action in {"cancel", "return_for_correction"} and details.keys() == {"reason"}:
        return {"reason": validate_reason(details["reason"])}
    if action == "submit_results" and details.keys() <= {"readings", "sample_scenario"}:
        scenario = details.get("sample_scenario")
        if scenario is not None and scenario not in LAB_SAMPLE_SCENARIOS:
            raise ValueError("Select a supported synthetic result scenario")
        return {
            "measurements": validate_measurements(panel_code, details.get("readings")),
            "sample_scenario": scenario,
        }
    if action not in {"reject", "cancel", "return_for_correction", "submit_results"} and not details:
        return {}
    raise ValueError("Send only the details required for this laboratory action")


def _history(c, event, action, previous, row, reason):
    c.execute(
        "INSERT INTO lab_history (history_id,result_id,event_id,previous_status,status,recorded_at,actor,reason,"
        "action,revision,specimen,measurements,sample_scenario) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            identity(event.event_id, "lab:transition"),
            row["result_id"],
            event.event_id,
            previous,
            row["status"],
            event.received_at,
            event.source_agent,
            reason,
            action,
            row["revision"],
            row["specimen"],
            row["measurements"],
            row["sample_scenario"],
        ),
    )


def _complete_staff_event(c, event):
    c.execute(
        "UPDATE workflow_events SET processing_status='completed',completed_at=? WHERE event_id=?",
        (event.received_at, event.event_id),
    )


def _changes(row, event, action, data, status):
    changes = {"status": status, "revision": row["revision"] + 1, "updated_at": event.received_at}
    if action in {"collect", "recollect"}:
        specimen = {
            "specimen_id": event.payload["specimen_id"],
            "specimen_type": LAB_PANELS[row["panel_code"]]["specimen_type"],
            "collected_at": event.received_at,
            "collected_by": event.source_agent,
        }
        changes["specimen"] = json.dumps(specimen)
    elif action in {"accept", "reject"}:
        specimen = json.loads(row["specimen"])
        if action == "accept":
            specimen.update(received_at=event.received_at, received_by=event.source_agent)
        else:
            specimen.update(data, rejected_at=event.received_at, rejected_by=event.source_agent)
        changes["specimen"] = json.dumps(specimen)
    elif action == "submit_results":
        changes.update(measurements=json.dumps(data["measurements"]), sample_scenario=data["sample_scenario"])
    elif action == "verify_release":
        changes.update(
            completed_at=event.received_at, verified_by=event.source_agent, release_event_id=event.event_id
        )
    elif action == "cancel":
        changes["completed_at"] = event.received_at
    return changes


class LabServices:
    def request_lab_panel(self, token, patient_id, encounter_id, panel_code, lab_priority, event_id):
        event_id = str(UUID(event_id))
        if not isinstance(panel_code, str) or panel_code not in LAB_PANELS:
            raise ValueError("Select a supported laboratory panel")
        if lab_priority not in LAB_PRIORITIES:
            raise ValueError("Select Routine or Urgent priority")
        with self.authorised(token, "request_lab") as (c, actor):
            event = Event.new(
                patient_id,
                encounter_id,
                "lab.requested",
                actor["username"],
                {
                    "result_id": event_id,
                    "revision": 1,
                    "action": "request",
                    "synthetic": True,
                    "specimen_id": None,
                    "data": {"panel_code": panel_code, "lab_priority": lab_priority},
                },
                event_id,
            )
            if c.execute("SELECT 1 FROM workflow_events WHERE event_id=?", (event_id,)).fetchone():
                self.repo.enqueue(c, event)
                return event_id
            require_active(c, patient_id, encounter_id)
            self.repo.enqueue(c, event)
            c.execute(
                "INSERT INTO lab_results (result_id,patient_id,encounter_id,test_name,status,updated_at,"
                "request_event_id,requested_by,requested_at,panel_code,lab_priority,revision) "
                "VALUES (?,?,?,?,'requested',?,?,?,?,?,?,1)",
                (
                    event_id,
                    patient_id,
                    encounter_id,
                    LAB_PANELS[panel_code]["label"],
                    event.received_at,
                    event_id,
                    actor["username"],
                    event.received_at,
                    panel_code,
                    lab_priority,
                ),
            )
            row = c.execute("SELECT * FROM lab_results WHERE result_id=?", (event_id,)).fetchone()
            reason = "Synthetic laboratory panel requested"
            _history(c, event, "request", None, row, reason)
            _complete_staff_event(c, event)
            self.repo.audit(c, event.source_agent, "request_lab_panel", reason, event=event)
        return event_id

    def transition_lab_request(self, token, result_id, expected_revision, action, command_id, details=None):
        command_id = str(UUID(command_id))
        if not isinstance(action, str) or action not in TRANSITIONS:
            raise ValueError("Select a supported laboratory action")
        if type(expected_revision) is not int or expected_revision < 1:
            raise ValueError("Select the current laboratory request revision")
        previous, status, permission, event_type, reason = TRANSITIONS[action]
        with self.authorised(token, permission) as (c, actor):
            row = c.execute("SELECT * FROM lab_results WHERE result_id=?", (result_id,)).fetchone()
            if row is None or row["panel_code"] is None:
                raise ValueError("Select a saved laboratory panel request")
            username = actor["username"]
            if action == "cancel" and actor["role"] != "admin" and row["requested_by"] != username:
                raise PermissionError("Only the requester or an administrator can cancel this request")
            data = _details(action, {} if details is None else details, row["panel_code"])
            saved = c.execute("SELECT * FROM workflow_events WHERE event_id=?", (command_id,)).fetchone()
            if saved:
                payload = json.loads(saved["payload"])
                if (
                    saved["event_type"] != event_type
                    or saved["source_agent"] != username
                    or saved["correlation_id"] != result_id
                    or payload.get("result_id") != result_id
                    or payload.get("action") != action
                    or payload.get("revision") != expected_revision + 1
                    or payload.get("data") != data
                ):
                    raise ValueError("Command ID reused with different content")
                return result_id
            if row["revision"] != expected_revision:
                raise ValueError("Laboratory request changed; refresh before submitting again")
            allowed_stages = CANCELLABLE if action == "cancel" else {previous}
            if row["status"] not in allowed_stages:
                raise ValueError("This action is not available at the current laboratory stage")
            require_active(c, row["patient_id"], row["encounter_id"])
            milestone = c.execute(
                "SELECT event_id FROM lab_history WHERE result_id=? AND revision=?",
                (result_id, expected_revision),
            ).fetchone()
            specimen = json.loads(row["specimen"]) if row["specimen"] else {}
            specimen_id = (
                identity(command_id, "lab:specimen")
                if action in {"collect", "recollect"}
                else specimen.get("specimen_id")
            )
            event = replace(
                Event.new(
                    row["patient_id"],
                    row["encounter_id"],
                    event_type,
                    username,
                    {
                        "result_id": result_id,
                        "revision": expected_revision + 1,
                        "action": action,
                        "synthetic": True,
                        "specimen_id": specimen_id,
                        "data": data,
                    },
                    command_id,
                    result_id,
                ),
                causation_id=milestone["event_id"],
            )
            self.repo.enqueue(c, event)
            changes = _changes(row, event, action, data, status)
            fields = ",".join(f"{key}=?" for key in changes)
            updated = c.execute(
                f"UPDATE lab_results SET {fields} WHERE result_id=? AND revision=? AND status=?",
                (*changes.values(), result_id, expected_revision, row["status"]),
            )
            if updated.rowcount != 1:
                raise ValueError("Laboratory request changed; refresh before submitting again")
            if action == "reject":
                reason = LAB_REJECTION_REASONS[data["rejection_reason"]]
                if data["rejection_note"]:
                    reason += f". {data['rejection_note']}"
            if data.get("reason"):
                reason += f". {data['reason']}"
            _history(c, event, action, row["status"], {**dict(row), **changes}, reason)
            self.repo.audit(c, username, event_type, reason, event=event)
            if action not in WORKER_TRANSITIONS:
                _complete_staff_event(c, event)
            if action in {"recollect", "cancel"}:
                closed = c.execute(
                    "UPDATE alerts SET status='resolved',revision=revision+1 WHERE lab_result_id=? "
                    "AND lab_review_kind='recollection' AND status IN ('open','acknowledged')",
                    (result_id,),
                )
                if closed.rowcount:
                    self.repo.audit(c, username, "lab_recollection_closed", reason, event=event)
        return result_id

    def submit_lab_request(self, token, patient_id, encounter_id, test_name, simulation_outcome, event_id):
        """Persist an old-format fixture for internal replay and regression scripts."""
        UUID(event_id)
        validate_request(test_name, simulation_outcome)
        with self.authorised(token, "request_lab") as (c, actor):
            event = Event.new(
                patient_id,
                encounter_id,
                "lab.requested",
                actor["username"],
                {
                    "result_id": event_id,
                    "test_name": test_name,
                    "simulation_outcome": simulation_outcome,
                    "synthetic": True,
                },
                event_id,
            )
            if c.execute("SELECT 1 FROM workflow_events WHERE event_id=?", (event_id,)).fetchone():
                self.repo.enqueue(c, event)  # Includes producer/patient/encounter/payload replay checks.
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
            unit = LAB_TESTS[test_name]["unit"]
            c.execute(
                "INSERT INTO lab_results (result_id,patient_id,encounter_id,test_name,unit,status,"
                "updated_at,request_event_id,requested_by,requested_at,simulation_outcome) "
                "VALUES (?,?,?,?,?,'pending',?,?,?,?,?)",
                (
                    event_id,
                    patient_id,
                    encounter_id,
                    test_name,
                    unit,
                    event.received_at,
                    event_id,
                    actor["username"],
                    event.received_at,
                    simulation_outcome,
                ),
            )
            c.execute(
                "INSERT INTO lab_history (history_id,result_id,event_id,status,unit,recorded_at,actor,reason) "
                "VALUES (?,?,?,'pending',?,?,?,?)",
                (
                    identity(event_id, "lab:pending"),
                    event_id,
                    event_id,
                    unit,
                    event.received_at,
                    actor["username"],
                    "Simulated lab request submitted; awaiting the separate worker",
                ),
            )
            self.repo.audit(
                c,
                actor["username"],
                "submit_lab_request",
                "Simulated lab request persisted as pending",
                event=event,
            )
        return event_id
