from contextlib import contextmanager
from uuid import UUID

from werkzeug.security import generate_password_hash

from core.access import INSURANCE_STAFF_ROLES, Access
from core.events import Event, utcnow
from core.forecast_measurement import Measurement, pending_lanes, stamp
from core.handover_drafts import HandoverDraftServices
from core.handovers import HandoverServices
from core.insurance_case_reads import case_summaries, departmental_notices
from core.insurance_cases import InsuranceCaseServices
from core.insurance_claims import InsuranceClaimServices
from core.insurance_services import InsuranceServices
from core.lab_services import LabServices
from core.pharmacy_collection import PharmacyCollectionServices
from core.pharmacy_services import PharmacyServices
from core.read_scope import snapshot_rows
from core.review_freshness import forecast_requests_query, review_observations
from core.review_inbox import populate_inbox
from core.risk_workflow import identity
from core.schedule_services import ScheduleServices
from core.scheduling import valid_review_source, validate_reason
from core.workflow_services import WorkflowServices


def validate_age(age_years):
    # Keep exact integers through the browser, JSON and SQLite.
    if age_years is not None and (type(age_years) is not int or not 0 <= age_years <= 2**53 - 1):
        raise ValueError("Enter age as a non-negative whole number of years")


class Services(
    WorkflowServices,
    LabServices,
    ScheduleServices,
    HandoverServices,
    HandoverDraftServices,
    PharmacyServices,
    PharmacyCollectionServices,
    InsuranceServices,
    InsuranceClaimServices,
    InsuranceCaseServices,
):
    def __init__(self, repository):
        self.repo = repository
        self.measurement = Measurement.for_database(repository.path)

    @contextmanager
    def authorised(self, token, permission):
        try:
            with self.repo.transaction() as c:
                actor = Access.identity(c, token, permission)
                yield c, actor
        except PermissionError:
            with self.repo.transaction() as c:
                self.repo.audit(c, "unverified session", permission, "Permission denied", "denied")
            raise

    def register_patient(self, token, patient_id, display_name, encounter_id, event_id, age_years=None):
        if not patient_id.strip() or not encounter_id.strip() or not display_name.strip():
            raise ValueError("Patient ID, encounter ID and synthetic display name are required")
        UUID(event_id)
        validate_age(age_years)
        payload = {"display_name": display_name}
        if age_years is not None:
            payload["age_years"] = age_years
        with self.authorised(token, "register") as (c, actor):
            event = Event.new(
                patient_id,
                encounter_id,
                "patient.registered",
                actor["username"],
                payload,
                event_id,
            )
            if c.execute("SELECT 1 FROM workflow_events WHERE event_id=?", (event_id,)).fetchone():
                self.repo.enqueue(c, event)  # verifies identical replay
                return event_id
            c.execute(
                "INSERT INTO patients(patient_id,display_name,created_at) VALUES (?,?,?)",
                (patient_id, display_name, utcnow()),
            )
            c.execute(
                "INSERT INTO encounters(encounter_id,patient_id,status,started_at,age_years) VALUES (?,?,?,?,?)",
                (encounter_id, patient_id, "open", utcnow(), age_years),
            )
            self.repo.enqueue(c, event)
            self.repo.audit(
                c,
                actor["username"],
                "submit_registration",
                "Synthetic patient and event persisted",
                event=event,
            )
        return event_id

    def register_first_visit(self, token, patient_id, display_name, event_id, age_years=None):
        UUID(event_id)
        encounter_id = "ENC-" + identity(event_id, "first_visit")
        self.register_patient(token, patient_id, display_name, encounter_id, event_id, age_years)
        return {"patient_id": patient_id, "encounter_id": encounter_id, "event_id": event_id}

    def start_visit(self, token, patient_id, event_id, age_years=None):
        UUID(event_id)
        validate_age(age_years)
        encounter_id = "ENC-" + identity(event_id, "return_visit")
        with self.authorised(token, "register") as (c, actor):
            event = Event.new(
                patient_id,
                encounter_id,
                "visit.started",
                actor["username"],
                {"age_years": age_years},
                event_id,
            )
            if not c.execute("SELECT 1 FROM workflow_events WHERE event_id=?", (event_id,)).fetchone():
                patient = c.execute(
                    "SELECT p.status,p.synthetic,EXISTS(SELECT 1 FROM simulation_runs r "
                    "WHERE r.patient_id=p.patient_id) is_simulation FROM patients p WHERE p.patient_id=?",
                    (patient_id,),
                ).fetchone()
                if (
                    not patient
                    or patient["status"] != "active"
                    or not patient["synthetic"]
                    or patient["is_simulation"]
                ):
                    raise ValueError("Select an active patient from manual registration")
                c.execute(
                    "INSERT INTO encounters(encounter_id,patient_id,status,started_at,age_years) VALUES (?,?,?,?,?)",
                    (encounter_id, patient_id, "open", event.received_at, age_years),
                )
                self.repo.enqueue(c, event)
                self.repo.audit(c, actor["username"], "start_visit", "Return visit opened", event=event)
            else:
                self.repo.enqueue(c, event)
        return {"patient_id": patient_id, "encounter_id": encounter_id, "event_id": event_id}

    def set_encounter_age(self, token, encounter_id, age_years, expected_revision, reason, command_id):
        UUID(command_id)
        validate_age(age_years)
        reason = validate_reason(reason)
        if type(expected_revision) is not int or expected_revision < 0:
            raise ValueError("Enter a valid encounter age revision")
        with self.authorised(token, "register") as (c, actor):
            username = actor["username"]
            previous = c.execute(
                "SELECT encounter_id,actor,expected_revision,age_years,reason FROM encounter_age_changes "
                "WHERE command_id=?",
                (command_id,),
            ).fetchone()
            if previous:
                if tuple(previous) != (encounter_id, username, expected_revision, age_years, reason):
                    raise ValueError("Age change command ID reused with different content")
                return command_id
            encounter = c.execute(
                "SELECT age_years,age_revision,status FROM encounters WHERE encounter_id=?", (encounter_id,)
            ).fetchone()
            if not encounter or encounter["status"] != "open":
                raise ValueError("Select an open encounter")
            if c.execute("SELECT 1 FROM simulation_runs WHERE encounter_id=?", (encounter_id,)).fetchone():
                raise ValueError("Simulation encounter age is set when the run starts")
            if encounter["age_revision"] != expected_revision:
                raise ValueError("Encounter age changed; refresh and review before saving")
            old_age = encounter["age_years"]
            if old_age == age_years:
                raise ValueError("Enter a different age")
            c.execute(
                "UPDATE encounters SET age_years=?,age_revision=age_revision+1 WHERE encounter_id=?",
                (age_years, encounter_id),
            )
            c.execute(
                "INSERT INTO encounter_age_changes(command_id,encounter_id,actor,expected_revision,"
                "previous_age_years,age_years,reason,recorded_at) VALUES (?,?,?,?,?,?,?,?)",
                (command_id, encounter_id, username, expected_revision, old_age, age_years, reason, utcnow()),
            )
            old_label = "unknown" if old_age is None else f"{old_age} years"
            new_label = "unknown" if age_years is None else f"{age_years} years"
            self.repo.audit(
                c,
                username,
                "set_encounter_age",
                f"{encounter_id} age from {old_label} to {new_label}. {reason}",
            )
        return command_id

    def snapshot(self, token):
        # Fixed identifiers only; never interpolate a user-provided table name.
        with self.repo.read() as c:
            c.execute("BEGIN")
            actor = Access.identity(c, token, "read")
            queries = {
                "patients": "SELECT * FROM patients ORDER BY created_at DESC",
                "events": "SELECT * FROM workflow_events ORDER BY sequence DESC",
                "actions": "SELECT * FROM agent_actions ORDER BY created_at DESC",
                "logs": "SELECT * FROM decision_logs ORDER BY created_at DESC",
                "encounters": "SELECT e.*,p.display_name,p.status patient_status,"
                "r.run_id AS simulation_run_id,r.run_id IS NOT NULL AS is_simulation,"
                "strftime('%Y-%m-%dT%H:%M:%fZ', r.anchor_at, printf('%+d seconds', r.current_tick)) "
                "AS simulation_clinical_at "
                "FROM encounters e "
                "JOIN patients p ON p.patient_id=e.patient_id "
                "LEFT JOIN simulation_runs r ON r.encounter_id=e.encounter_id ORDER BY e.started_at DESC",
                "observations": "SELECT * FROM observations ORDER BY rowid DESC",
                "predictions": "SELECT r.*,e.patient_id,e.encounter_id,e.correlation_id,b.event_id AS source_batch_id "
                "FROM risk_predictions r JOIN workflow_events e ON e.event_id=r.event_id "
                "LEFT JOIN workflow_events s ON e.event_type='vitals.assessed' AND s.event_id=e.causation_id "
                "AND s.event_type='observations.submitted' AND s.patient_id=e.patient_id "
                "AND s.encounter_id=e.encounter_id AND s.correlation_id=e.correlation_id "
                "LEFT JOIN observation_batches b ON b.event_id=s.event_id ORDER BY e.sequence DESC",
                "forecasts": "SELECT f.*,e.patient_id,e.encounter_id,e.correlation_id,s.sequence source_sequence "
                "FROM forecast_predictions f JOIN workflow_events e ON e.event_id=f.event_id "
                "JOIN workflow_events s ON s.event_id=f.source_event_id ORDER BY s.sequence DESC",
                "forecast_requests": forecast_requests_query(),
                "alerts": "SELECT a.*,e.patient_id,e.encounter_id,e.correlation_id,d.created_at decision_at "
                "FROM alerts a LEFT JOIN staff_decisions d ON d.alert_id=a.alert_id "
                "JOIN workflow_events e ON e.event_id=a.event_id "
                "ORDER BY CASE WHEN a.status='resolved' THEN 1 ELSE 0 END, "
                "CASE WHEN a.urgency='critical' OR json_extract(a.evidence, "
                "'$.reference_rule_explanation.observed_trigger')='aggregate_at_least_7' THEN 0 "
                "WHEN a.urgency='high' OR json_extract(a.evidence, "
                "'$.reference_rule_explanation.observed_trigger')='aggregate_5_to_6' THEN 1 "
                "WHEN a.kind='review' THEN 2 WHEN a.urgency='medium' THEN 3 ELSE 4 END,e.sequence DESC",
                "decisions": "SELECT * FROM staff_decisions ORDER BY created_at DESC",
                "labs": "SELECT l.*,e.processing_status,e.last_error processing_error "
                "FROM lab_results l LEFT JOIN workflow_events e ON e.event_id=l.request_event_id "
                "ORDER BY CASE WHEN l.status='pending' THEN 0 ELSE 1 END,l.updated_at DESC,l.result_id",
                "lab_history": "SELECT h.*,l.patient_id,l.encounter_id,l.test_name FROM lab_history h "
                "JOIN lab_results l ON l.result_id=h.result_id ORDER BY h.sequence",
                "appointments": "SELECT a.*,e.processing_status,e.last_error processing_error,e.sequence request_sequence,"
                "l.source_alert_id,l.source_decision_id,l.source_alert_revision,l.reviewed_priority,"
                "d.actor reviewed_by,d.reason review_reason,d.created_at reviewed_at "
                "FROM appointments a LEFT JOIN workflow_events e ON e.event_id=a.request_event_id "
                "LEFT JOIN appointment_review_links l ON l.appointment_id=a.appointment_id "
                "LEFT JOIN staff_decisions d ON d.decision_id=l.source_decision_id "
                "ORDER BY CASE WHEN a.status IN ('pending','proposed') THEN 0 WHEN a.status='confirmed' THEN 1 "
                "ELSE 2 END,a.priority DESC,e.sequence,a.appointment_id",
                "schedule_history": "SELECT * FROM schedule_history ORDER BY sequence",
                "schedule_priority_proposals": "SELECT * FROM schedule_priority_proposals ORDER BY created_at,proposal_id",
                "handovers": "SELECT * FROM handovers ORDER BY CASE WHEN status IN ('pending','acknowledged') "
                "THEN 0 ELSE 1 END,created_at,handover_id",
                "handover_tasks": "SELECT * FROM handover_tasks ORDER BY handover_id,position",
                "handover_history": "SELECT * FROM handover_history ORDER BY sequence",
                "handover_drafts": "SELECT d.*,h.handover_id submitted_handover_id FROM handover_drafts d "
                "LEFT JOIN handovers h ON h.source_draft_id=d.draft_id ORDER BY d.captured_at DESC,d.draft_id",
                "handover_staff": "SELECT username,role FROM users WHERE active=1 AND role IN ('admin','nurse') ORDER BY username",
                "pharmacy_checks": "SELECT p.*,e.processing_status,e.last_error processing_error "
                "FROM pharmacy_checks p JOIN workflow_events e ON e.event_id=p.event_id "
                "ORDER BY e.sequence DESC",
                "pharmacy_history": "SELECT * FROM pharmacy_history ORDER BY sequence",
                "pharmacy_collections": "SELECT * FROM pharmacy_collections ORDER BY "
                "CASE WHEN status IN ('collected','cancelled') THEN 1 ELSE 0 END,requested_at,collection_id",
                "pharmacy_collection_history": "SELECT * FROM pharmacy_collection_history ORDER BY sequence",
                "pharmacy_attempts": "SELECT r.* FROM api_responses r JOIN pharmacy_checks p "
                "ON p.request_id=r.request_id ORDER BY r.received_at,r.request_id,r.attempt_number",
                "insurance_checks": "SELECT i.*,e.processing_status,e.last_error processing_error "
                "FROM insurance_checks i JOIN workflow_events e ON e.event_id=i.event_id ORDER BY e.sequence DESC",
                "insurance_history": "SELECT * FROM insurance_history ORDER BY sequence",
                "insurance_claims": "SELECT * FROM insurance_claims WHERE case_id IS NULL ORDER BY "
                "CASE WHEN status IN ('requested','submitted') THEN 0 ELSE 1 END,requested_at,claim_id",
                "insurance_claim_history": "SELECT * FROM insurance_claim_history ORDER BY sequence",
                "insurance_attempts": "SELECT r.* FROM api_responses r JOIN insurance_checks i "
                "ON i.request_id=r.request_id ORDER BY r.received_at,r.request_id,r.attempt_number",
            }
            state = snapshot_rows(c, actor["role"], queries)
            state["insurance_cases"] = case_summaries(c, actor)
            state["insurance_coverage_notices"] = departmental_notices(c, actor["role"])
            for alert in state["alerts"]:
                if not alert.get("forecast_prediction_id") and not alert.get("lab_review_kind"):
                    alert.update(
                        review_observations(
                            c, alert["patient_id"], alert["encounter_id"], alert.get("current_observation_id")
                        )
                    )
                    if alert.get("decision_at") and alert["review_freshness"] != "current":
                        alert["historical_followup_allowed"] = bool(
                            alert.get("current_observation_id")
                        ) and valid_review_source(alert["decision_at"], alert["next_observation_at"])
            state["alerts"].sort(
                key=lambda alert: (
                    alert["status"] == "resolved",
                    alert.get("review_freshness") == "superseded",
                )
            )
            if actor["role"] in {"nurse", "admin", "viewer"}:
                populate_inbox(c, actor, state)
            return actor, state

    def create_user(self, token, username, password, role):
        Access.validate_user(username, password, role)
        hashed = generate_password_hash(password)
        with self.authorised(token, "manage_users") as (c, actor):
            c.execute(
                "INSERT INTO users(username,password_hash,role) VALUES (?,?,?)",
                (username, hashed, "viewer" if role in INSURANCE_STAFF_ROLES else role),
            )
            if role in INSURANCE_STAFF_ROLES:
                c.execute("INSERT INTO insurance_staff_roles VALUES (?,?)", (username, role))
            self.repo.audit(c, actor["username"], "create_user", f"Created {username} as {role}")

    def retry_event(self, token, event_id):
        with self.authorised(token, "retry") as (c, actor):
            row = c.execute("SELECT * FROM workflow_events WHERE event_id=?", (event_id,)).fetchone()
            if not row or row["processing_status"] != "failed" or row["retry_count"] >= 3:
                raise ValueError("Only failed events with fewer than three retries can be retried")
            c.execute(
                "UPDATE workflow_events SET processing_status='pending',"
                "retry_count=retry_count+1 WHERE event_id=?",
                (event_id,),
            )
            self.repo.audit(
                c, actor["username"], "retry_event", "Explicit retry requested", event=self.repo.event(row)
            )
            if self.measurement:
                from core.worker_execution import BACKGROUND_EVENTS

                queued_at = stamp()
                queues = pending_lanes(c, BACKGROUND_EVENTS)
                retried = self.repo.event(c.execute("SELECT * FROM workflow_events WHERE event_id=?", (event_id,)).fetchone())
        if self.measurement:
            committed_at = stamp()
            self.measurement.record("retry_enqueued_in_transaction", at=queued_at, event=retried, queues=queues)
            self.measurement.record("retry_commit_returned", at=committed_at, event=retried)
