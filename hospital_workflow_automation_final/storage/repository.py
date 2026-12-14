import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from core.events import AgentError, Event, EventStatus, utcnow
from core.risk_workflow import identity

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_VERSION = 24


class Repository:
    def __init__(self, path=None):
        self.path = Path(path or os.environ.get("HWA_DB", ROOT / "data/runtime/workflow.sqlite3")).resolve()

    def connect(self):
        connection = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.read() as c:
            c.execute("PRAGMA journal_mode=WAL")
        # All version reads and DDL share a lock; executescript would implicitly commit.
        with self.transaction() as c:
            version = c.execute("PRAGMA user_version").fetchone()[0]
            if version not in range(SCHEMA_VERSION + 1):
                raise RuntimeError("Unsupported schema version; migrate explicitly")
            scripts = []
            if version == 0:
                scripts.append(Path(__file__).with_name("schema.sql"))
            if version < 2:
                scripts.append(Path(__file__).parent / "migrations/002_risk_workflow.sql")
            if version < 3:
                scripts.append(Path(__file__).parent / "migrations/003_lab_workflow.sql")
            if version < 4:
                scripts.append(Path(__file__).parent / "migrations/004_forecast_workflow.sql")
            if version < 5:
                scripts.append(Path(__file__).parent / "migrations/005_scheduling.sql")
            if version < 6:
                scripts.append(Path(__file__).parent / "migrations/006_handovers.sql")
            if version < 7:
                scripts.append(Path(__file__).parent / "migrations/007_pharmacy.sql")
            if version < 8:
                scripts.append(Path(__file__).parent / "migrations/008_review_appointments.sql")
            if version < 9:
                scripts.append(Path(__file__).parent / "migrations/009_handover_drafts.sql")
            if version < 10:
                scripts.append(Path(__file__).parent / "migrations/010_insurance.sql")
            if version < 11:
                scripts.append(Path(__file__).parent / "migrations/011_live_monitor.sql")
            if version < 12:
                scripts.append(Path(__file__).parent / "migrations/012_pharmacy_collection.sql")
            if version < 13:
                scripts.append(Path(__file__).parent / "migrations/013_insurance_claims.sql")
            if version < 14:
                scripts.append(Path(__file__).parent / "migrations/014_worker_runtime.sql")
            if version < 15:
                scripts.append(Path(__file__).parent / "migrations/015_worker_lanes.sql")
            if version < 16:
                scripts.append(Path(__file__).parent / "migrations/016_simulation.sql")
            if version < 17:
                scripts.append(Path(__file__).parent / "migrations/017_encounter_age.sql")
            if version < 18:
                scripts.append(Path(__file__).parent / "migrations/018_review_freshness.sql")
            if version < 19:
                scripts.append(Path(__file__).parent / "migrations/019_unified_visits.sql")
            if version < 20:
                scripts.append(Path(__file__).parent / "migrations/020_handover_alert_refs.sql")
            if version < 21:
                scripts.append(Path(__file__).parent / "migrations/021_review_commands.sql")
            if version < 22:
                scripts.append(Path(__file__).parent / "migrations/022_insurance_cases.sql")
            if version < 23:
                scripts.append(Path(__file__).parent / "migrations/023_insurance_officer.sql")
            if version < 24:
                scripts.append(Path(__file__).parent / "migrations/024_laboratory_panels.sql")
            for path in scripts:
                script = path.read_text()
                statement = ""
                for line in script.splitlines(keepends=True):
                    statement += line
                    if sqlite3.complete_statement(statement):
                        c.execute(statement)
                        statement = ""
                if statement.strip():
                    raise RuntimeError("Incomplete migration statement")
            if scripts and c.execute("PRAGMA foreign_key_check").fetchall():
                raise RuntimeError("Migration foreign-key validation failed")

    @contextmanager
    def read(self):
        c = self.connect()
        try:
            yield c
        finally:
            c.close()

    @contextmanager
    def transaction(self):
        with self.read() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                yield c
                c.commit()
            except BaseException:
                c.rollback()
                raise

    @staticmethod
    def audit(c, actor, action, reason, outcome="completed", event=None):
        c.execute(
            "INSERT INTO decision_logs VALUES (?,?,?,?,?,?,?,?)",
            (
                str(uuid4()),
                event.event_id if event else None,
                event.correlation_id if event else None,
                actor,
                action,
                reason,
                outcome,
                utcnow(),
            ),
        )

    @staticmethod
    def enqueue(c, event):
        existing = c.execute("SELECT * FROM workflow_events WHERE event_id=?", (event.event_id,)).fetchone()
        if existing:
            stable = ("patient_id", "encounter_id", "event_type", "source_agent", "correlation_id")
            if (
                any(existing[key] != getattr(event, key) for key in stable)
                or json.loads(existing["payload"]) != event.payload
            ):
                raise ValueError("Event ID reused with different content")
            return False
        if event.processing_status != EventStatus.PENDING or event.retry_count != 0:
            raise ValueError("New events must start pending with zero retries")
        c.execute(
            """INSERT INTO workflow_events
            (event_id,patient_id,encounter_id,event_type,source_agent,occurred_at,
             received_at,correlation_id,payload,processing_status,retry_count,causation_id)
             VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                event.event_id,
                event.patient_id,
                event.encounter_id,
                event.event_type,
                event.source_agent,
                event.occurred_at,
                event.received_at,
                event.correlation_id,
                json.dumps(event.payload, allow_nan=False),
                str(event.processing_status),
                event.retry_count,
                event.causation_id,
            ),
        )
        return True

    @staticmethod
    def risk_prediction(c, event):
        """Authenticate current routing against the committed assessment."""
        prediction = c.execute(
            "SELECT r.prediction_id,r.explanation,e.* FROM risk_predictions r "
            "JOIN workflow_events e ON e.event_id=r.event_id WHERE r.prediction_id=?",
            (event.payload.get("prediction_id"),),
        ).fetchone()
        if (
            prediction is None
            or event.event_type != "risk.assessed"
            or event.source_agent != "patient_risk"
            or prediction["event_type"] != "vitals.assessed"
            or prediction["source_agent"] != "vitals_monitoring"
            or prediction["processing_status"] != "completed"
            or event.causation_id != prediction["event_id"]
            or event.event_id != identity(prediction["event_id"], "risk.assessed")
            or event.patient_id != prediction["patient_id"]
            or event.encounter_id != prediction["encounter_id"]
            or event.correlation_id != prediction["correlation_id"]
            or event.payload
            != {"prediction_id": prediction["prediction_id"], "result": json.loads(prediction["explanation"])}
        ):
            raise AgentError("Current advisory must match its saved assessment")
        return prediction

    @staticmethod
    def forecast_origin(c, event):
        """Resolve new tasks and legacy combined effects to their observation batch."""
        if event.event_type == "forecast.requested":
            parent_row = c.execute(
                "SELECT * FROM workflow_events WHERE event_id=?", (event.causation_id,)
            ).fetchone()
            if parent_row is None:
                raise AgentError("Forecast request needs its completed current advisory")
            parent = Repository.event(parent_row)
            vitals = Repository.risk_prediction(c, parent)
            if (
                parent.processing_status != EventStatus.COMPLETED
                or event.source_agent != "coordinator"
                or event.event_id != identity(parent.event_id, "forecast.requested")
                or event.patient_id != parent.patient_id
                or event.encounter_id != parent.encounter_id
                or event.correlation_id != parent.correlation_id
                or event.payload != {"prediction_id": vitals["prediction_id"]}
            ):
                raise AgentError("Forecast request must match its completed current advisory")
        elif event.event_type == "vitals.assessed" and event.source_agent == "vitals_monitoring":
            # Saved pre-isolation forecasts still belong to this original event.
            vitals = {"event_id": event.event_id, "causation_id": event.causation_id}
        else:
            raise AgentError("Unsupported forecast source event")
        source = c.execute(
            "SELECT e.* FROM workflow_events e JOIN observation_batches b ON b.event_id=e.event_id "
            "WHERE e.event_id=? AND e.event_type='observations.submitted' "
            "AND e.patient_id=? AND e.encounter_id=? AND e.correlation_id=?",
            (vitals["causation_id"], event.patient_id, event.encounter_id, event.correlation_id),
        ).fetchone()
        if source is None or vitals["event_id"] != identity(source["event_id"], "vitals.assessed"):
            raise AgentError("Forecast source must be this patient's observation submission")
        return source, vitals["event_id"]

    @staticmethod
    def forecast_context(c, event):
        """Freeze history at the originating submission, including its queue position.

        A subsequently submitted backdated observation is not information that was
        available to this forecast. Metadata cutoffs are checked again by the gate.
        """
        source, vitals_event_id = Repository.forecast_origin(c, event)
        return Repository.forecast_source_context(c, source, vitals_event_id)

    @staticmethod
    def forecast_source_context(c, source, vitals_event_id):
        """Reconstruct the source-time history even if a worker has yet to enqueue its request."""
        from core.simulation_context import simulation_context

        simulation = simulation_context(c, Repository.event(source))
        if simulation and simulation["purpose"] != "canonical":
            raise AgentError("Only canonical simulation batches have forecast histories")
        rows = c.execute(
            "SELECT b.snapshot,e.* FROM observation_batches b "
            "JOIN workflow_events e ON e.event_id=b.event_id "
            "WHERE e.patient_id=? AND e.encounter_id=? AND e.sequence<=? "
            "AND julianday(e.received_at)<=julianday(?) "
            "ORDER BY e.sequence",
            (
                source["patient_id"],
                source["encounter_id"],
                source["sequence"],
                source["received_at"],
            ),
        ).fetchall()
        snapshots = []
        for row in rows:
            adapted = None
            if simulation:
                adapted = simulation_context(c, Repository.event(row))
                if (
                    adapted is None
                    or adapted["run_id"] != simulation["run_id"]
                    or adapted["purpose"] not in {"warmup", "canonical"}
                    or adapted["tick"] > simulation["tick"]
                ):
                    continue
            snapshots.append(
                {
                    **(adapted["snapshot"] if adapted else json.loads(row["snapshot"])),
                    "batch_event_id": row["event_id"],
                    "submission_received_at": (adapted["clinical_as_of"] if adapted else row["received_at"]),
                }
            )
        result = {
            "prediction_as_of": simulation["clinical_as_of"] if simulation else source["received_at"],
            "source_event_id": source["event_id"],
            "vitals_event_id": vitals_event_id,
            "snapshots": snapshots,
        }
        if simulation:
            result.update(simulation=simulation, wall_source_received_at=source["received_at"])
        return result

    @staticmethod
    def event(row):
        names = Event.__dataclass_fields__
        values = {name: row[name] for name in names}
        values["payload"] = json.loads(values["payload"])
        values["processing_status"] = EventStatus(values["processing_status"])
        return Event(**values)
