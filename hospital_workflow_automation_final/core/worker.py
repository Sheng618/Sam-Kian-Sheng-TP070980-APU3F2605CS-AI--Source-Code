"""Persistent FIFO dispatcher. Run separately from Streamlit."""

import argparse
import os
import signal
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from agents.coordinator import CoordinatorAgent
from agents.insurance import InsuranceAgent
from agents.lab_results import LabResultsAgent
from agents.patient_risk import PatientRiskAgent
from agents.pharmacy import PharmacyAgent
from agents.scheduler import SchedulerAgent
from agents.vitals_monitoring import VitalsMonitoringAgent
from core.events import AgentError, utcnow
from core.forecast_measurement import Measurement, pending_lanes, stamp
from core.forecast_profiles import (
    DEFAULT_FORECAST_PROFILE,
    FORECAST_PROFILES,
    ForecastProfileError,
    load_forecast_predictor,
)
from core.http_client import InsuranceClient, PharmacyClient
from core.lab_coordination import LAB_EVALUATED, LAB_TRIGGER_STATUS
from core.risk_workflow import identity
from core.scheduling import schedule_context
from core.simulation_context import simulation_context
from storage.effects import apply_records
from storage.forecast_effects import validate_forecast_output
from storage.forecast_tasks import validate_forecast_request
from storage.insurance_effects import validate_saved_request as validate_insurance_request
from storage.lab_effects import read_lab_transition, validate_lab_evaluation
from storage.pharmacy_effects import validate_saved_request
from storage.repository import Repository
from storage.worker_runtime import record_heartbeat, record_stop


class Worker:
    def __init__(
        self, repository, agents=None, pharmacy_client=None, insurance_client=None, *, forecast_predictor=None
    ):
        self.repo = repository
        self.measurement = Measurement.for_database(repository.path)
        self.pharmacy_client = pharmacy_client
        self.insurance_client = insurance_client
        self.agents = (
            agents
            if agents is not None
            else [
                CoordinatorAgent(),
                VitalsMonitoringAgent(),
                PatientRiskAgent(forecast_predictor=forecast_predictor),
                LabResultsAgent(),
                SchedulerAgent(),
                PharmacyAgent(),
                InsuranceAgent(),
            ]
        )
        self.routes = {}
        for agent in self.agents:
            for event_type in agent.accepted_events:
                if event_type in self.routes:
                    raise ValueError("Each event type needs exactly one owner")
                self.routes[event_type] = agent
        self._owned = False

    @contextmanager
    def ownership(self):
        """OS lock released on normal exit or process termination. File is retained."""
        lock_path = Path(str(self.repo.path) + ".worker.lock")
        with lock_path.open("a+b") as lock:
            lock.seek(0, 2)
            if lock.tell() == 0:
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                raise RuntimeError("Another worker owns this database") from error
            self._owned = True
            try:
                yield self
            finally:
                self._owned = False
                lock.seek(0)
                if os.name == "nt":
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    def prepare(self, c, row):
        """Build a detached read-only context; children never receive the repository."""
        if not self._owned:
            raise RuntimeError("Acquire worker ownership before preparing work")
        event = self.repo.event(row)
        agent = self.routes.get(event.event_type)
        if not agent:
            raise AgentError(f"No handler for {event.event_type}")
        patient = c.execute("SELECT * FROM patients WHERE patient_id=?", (event.patient_id,)).fetchone()
        context = {"patient": dict(patient)}
        simulation = simulation_context(c, event)
        if simulation is not None:
            context["simulation"] = simulation
        if event.event_type == "forecast.requested":
            context["forecast"] = self.repo.forecast_context(c, event)
        if event.event_type == "risk.assessed":
            current = self.repo.risk_prediction(c, event)
            context["forecast_exists"] = bool(
                c.execute(
                    "SELECT 1 FROM forecast_predictions WHERE forecast_prediction_id=?",
                    (identity(current["event_id"], "forecast_prediction"),),
                ).fetchone()
            )
        if event.event_type == "schedule.requested":
            context["schedule"] = schedule_context(c, event)
        if event.event_type == "pharmacy.requested":
            validate_saved_request(c, event)
        if event.event_type == "insurance.requested":
            validate_insurance_request(c, event)
        if event.event_type in LAB_TRIGGER_STATUS:
            context["lab_transition"] = read_lab_transition(c, event)
        return event, agent, context

    def complete(self, event, agent, result, *, attempt_id=None):
        """Validate and commit all effects in the owning parent only."""
        if not self._owned:
            raise RuntimeError("Acquire worker ownership before committing work")
        trace = self.measurement
        queued = []
        with self.repo.transaction() as c:
            changed = c.execute(
                "UPDATE workflow_events SET processing_status='processing' "
                "WHERE event_id=? AND processing_status='pending'",
                (event.event_id,),
            )
            if changed.rowcount != 1:
                raise AgentError("Event state changed during processing")
            for change in result.state_changes:
                if (
                    change.entity != "patients"
                    or change.field != "status"
                    or change.entity_id != event.patient_id
                ):
                    raise AgentError("Unsupported state change")
                updated = c.execute(
                    "UPDATE patients SET status=? WHERE patient_id=? AND status=?",
                    (change.value, change.entity_id, change.previous),
                )
                if updated.rowcount != 1:
                    raise AgentError("Stale state change")
            apply_records(c, self.repo, event, agent, result.records)
            applied_at = stamp() if trace else None
            for output in result.output_events:
                if (
                    output.correlation_id != event.correlation_id
                    or output.causation_id != event.event_id
                    or output.patient_id != event.patient_id
                    or output.encounter_id != event.encounter_id
                ):
                    raise AgentError("Follow-up event must preserve correlation and causation")
                if output.event_type == "forecast.assessed":
                    validate_forecast_output(c, event, agent, output)
                if output.event_type == LAB_EVALUATED:
                    validate_lab_evaluation(c, event, agent, output)
                if output.event_type == "forecast.requested":
                    simulation = simulation_context(c, event)
                    if simulation and simulation["purpose"] != "canonical":
                        raise AgentError("Only canonical simulation batches can request forecasts")
                    validate_forecast_request(c, self.repo, event, agent, output, result.records)
                inserted = self.repo.enqueue(c, output)
                if trace and inserted:
                    from core.worker_execution import BACKGROUND_EVENTS

                    queued.append((output, stamp(), pending_lanes(c, BACKGROUND_EVENTS)))
            c.execute(
                "INSERT INTO agent_actions VALUES (?,?,?,?,?,?,?)",
                (
                    str(uuid4()),
                    event.event_id,
                    agent.name,
                    result.action,
                    result.reason,
                    "completed",
                    utcnow(),
                ),
            )
            self.repo.audit(
                c, agent.name, result.action, result.reason + " " + " ".join(result.logs), event=event
            )
            c.execute(
                "UPDATE workflow_events SET processing_status='completed',"
                "completed_at=?,last_error=NULL WHERE event_id=?",
                (utcnow(), event.event_id),
            )
        if trace:
            committed_at = stamp()
            trace.record("effects_applied_in_transaction", at=applied_at, event=event, attempt_id=attempt_id)
            trace.record("commit_returned", at=committed_at, event=event, attempt_id=attempt_id)
            for output, queued_at, lanes in queued:
                trace.record("enqueued_in_transaction", at=queued_at, event=output, queues=lanes)
                trace.record("enqueue_commit_returned", at=committed_at, event=output)

    def fail(self, event, error, *, attempt_id=None):
        if not self._owned:
            raise RuntimeError("Acquire worker ownership before recording failure")
        detail = str(error) if isinstance(error, AgentError) else type(error).__name__
        with self.repo.transaction() as c:
            c.execute(
                "UPDATE workflow_events SET processing_status='failed',last_error=? WHERE event_id=? "
                "AND processing_status='pending'",
                (detail, event.event_id),
            )
            self.repo.audit(c, "worker", "event_failed", detail, "failed", event)
        if self.measurement:
            self.measurement.record("failure_commit_returned", event=event, attempt_id=attempt_id, detail=detail)

    def process_one(self):
        """Synchronous adapter for embedded callers and deterministic engineering tests.

        The launched worker uses SupervisedDispatcher for process isolation.
        """
        if not self._owned:
            raise RuntimeError("Acquire worker ownership before processing")
        event = None
        try:
            with self.repo.read() as c:
                row = c.execute(
                    "SELECT * FROM workflow_events WHERE processing_status='pending' "
                    "ORDER BY sequence LIMIT 1"
                ).fetchone()
                if row is None:
                    from core.insurance_case_worker import process_case_work

                    return process_case_work(self.repo)
                event = self.repo.event(row)
                event, agent, context = self.prepare(c, row)
            if event.event_type == "pharmacy.requested":
                context["pharmacy_attempts"] = (self.pharmacy_client or PharmacyClient()).check(event.payload)
            if event.event_type == "insurance.requested":
                context["insurance_attempts"] = (self.insurance_client or InsuranceClient()).check(
                    event.payload
                )
            self.complete(event, agent, agent.handle(event, context))
        except Exception as error:
            if event is None:
                raise
            self.fail(event, error)
        return True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Drain pending events and exit")
    parser.add_argument("--db", help="SQLite file; defaults to HWA_DB or project runtime path")
    parser.add_argument("--forecast-profile", choices=FORECAST_PROFILES, default=DEFAULT_FORECAST_PROFILE)
    parser.add_argument("--forecast-package", help="Directory containing the approved spline-v6 files")
    args = parser.parse_args(argv)
    try:
        forecast_predictor = load_forecast_predictor(args.forecast_profile, args.forecast_package)
    except ForecastProfileError as error:
        parser.error(str(error))
    repo = Repository(args.db)
    repo.initialize()
    try:
        with Worker(repo, forecast_predictor=forecast_predictor).ownership() as worker:
            record_heartbeat(repo, args.forecast_profile)
            try:
                from core.worker_execution import SupervisedDispatcher

                print("Worker owns database:", repo.path, flush=True)
                if forecast_predictor is not None:
                    print(f"Future forecast profile: {args.forecast_profile}", flush=True)
                with SupervisedDispatcher(worker, args.forecast_profile, args.forecast_package) as dispatch:
                    while True:
                        busy = dispatch.tick()
                        if args.once and not busy:
                            break
                        time.sleep(0.02 if busy else 0.1)
            finally:
                record_stop(repo)
    except KeyboardInterrupt:
        print("Worker stopped")


if __name__ == "__main__":
    signal.signal(signal.SIGBREAK if os.name == "nt" else signal.SIGTERM, signal.default_int_handler)
    main()
