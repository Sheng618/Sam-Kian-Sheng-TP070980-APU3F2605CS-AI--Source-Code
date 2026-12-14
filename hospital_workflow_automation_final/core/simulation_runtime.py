"""Isolated, persistent synthetic telemetry; ordinary workflow remains authoritative."""

import argparse
import json
import secrets
import signal
import time
from datetime import datetime, timedelta
from uuid import uuid4

from core.access import Access, require_workspace
from core.events import Event, utcnow
from core.risk_workflow import identity
from core.simulation_physiology import GENERATOR_VERSION, generate_trajectory, load_current_predictor
from core.urgency_reference import FEATURES, LABELS, score_snapshot
from core.workflow_services import persist_observations
from storage.repository import Repository

TERMINAL = ("completed", "stopped")
SIMULATION_AGE_YEARS = 50
RUN_WITH_AGE = (
    "SELECT r.*,e.age_years FROM simulation_runs r JOIN encounters e ON e.encounter_id=r.encounter_id"
)


def clinical_time(run, tick):
    return (datetime.fromisoformat(run["anchor_at"]) + timedelta(seconds=tick)).isoformat()


def snapshot_for(run, row):
    tick = row["tick"]
    now = clinical_time(run, tick)
    assessment_tick = row.get("assessment_tick", tick - tick % 60)
    return {
        "patient_id": run["patient_id"],
        "encounter_id": run["encounter_id"],
        "synthetic": True,
        "age_years": run["age_years"],
        "pregnancy_status": "not_pregnant",
        "spo2_scale": "scale_1",
        "prediction_time": now,
        **row["values"],
        "observation_meta": {
            name: {
                "status": "valid",
                "observed_at": clinical_time(run, assessment_tick) if name in FEATURES[5:] else now,
                "available_at": clinical_time(run, assessment_tick) if name in FEATURES[5:] else now,
            }
            for name in FEATURES
        },
    }


def processing(c, run_id):
    rows = c.execute(
        "SELECT e.processing_status,COUNT(*) n FROM workflow_events e "
        "JOIN simulation_runs r ON r.encounter_id=e.encounter_id WHERE r.run_id=? "
        "AND e.processing_status!='completed' GROUP BY e.processing_status",
        (run_id,),
    ).fetchall()
    counts = {row["processing_status"]: row["n"] for row in rows}
    return {
        "pending": counts.get("pending", 0) + counts.get("processing", 0),
        "failed": counts.get("failed", 0),
    }


class SimulationServices:
    def __init__(self, repo):
        self.repo = repo

    @staticmethod
    def _actor(c, token, permission="read"):
        actor = Access.identity(c, token, permission)
        require_workspace(actor, "observations")
        return actor

    def runs(self, token, selected_run_id=None):
        with self.repo.read() as c:
            self._actor(c, token)
            rows = [
                dict(r)
                for r in c.execute(
                    RUN_WITH_AGE + " ORDER BY (r.status NOT IN ('completed','stopped')) DESC, "
                    "COALESCE(r.run_id=?,0) DESC,r.created_at DESC LIMIT 50",
                    (selected_run_id,),
                )
            ]
        return {
            "runs": rows,
            "active_run_id": next((r["run_id"] for r in rows if r["status"] not in TERMINAL), None),
        }

    def start(self, token, destination="high", pattern="gradual", speed=10, replay_run_id=None):
        if replay_run_id is not None and not isinstance(replay_run_id, str):
            raise ValueError("Replay run ID must be a string")
        if destination not in LABELS or pattern not in ("gradual", "sudden") or type(speed) is not int:
            raise ValueError("Choose a supported destination, progression and speed")
        if speed not in (1, 10):
            raise ValueError("Playback speed must be 1 or 10")
        with self.repo.transaction() as c:
            actor = self._actor(c, token, "observe")
            if c.execute(
                "SELECT 1 FROM simulation_runs WHERE status NOT IN ('completed','stopped')"
            ).fetchone():
                raise ValueError("A run is already active; stop it before starting another")
            seed = secrets.token_hex(16)
            age_years = SIMULATION_AGE_YEARS
            if replay_run_id is not None:
                old = c.execute(RUN_WITH_AGE + " WHERE r.run_id=?", (replay_run_id,)).fetchone()
                if old is None or old["generator_version"] != GENERATOR_VERSION:
                    raise ValueError("Replay requires an existing run with the current generator version")
                seed, destination, pattern = old["seed"], old["destination"], old["pattern"]
                age_years = old["age_years"]
            if destination in ("low", "medium"):
                pattern = "gradual"
            run_id = str(uuid4())
            patient_id, encounter_id = "SIM-" + run_id[:8], "SIM-ENC-" + run_id
            now = utcnow()
            display_name = f"Synthetic {destination.title()} simulation"
            c.execute(
                "INSERT INTO patients(patient_id,display_name,created_at) VALUES (?,?,?)",
                (patient_id, display_name, now),
            )
            c.execute(
                "INSERT INTO encounters(encounter_id,patient_id,status,started_at,age_years) VALUES (?,?,?,?,?)",
                (encounter_id, patient_id, "open", now, age_years),
            )
            event = Event.new(
                patient_id,
                encounter_id,
                "patient.registered",
                actor["username"],
                {"display_name": display_name, "age_years": age_years},
                identity(run_id, "registration"),
            )
            self.repo.enqueue(c, event)
            c.execute(
                "INSERT INTO simulation_runs(run_id,patient_id,encounter_id,destination,pattern,speed,"
                "seed,generator_version,anchor_at,status,created_at,updated_at,created_by) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    patient_id,
                    encounter_id,
                    destination,
                    pattern,
                    speed,
                    seed,
                    GENERATOR_VERSION,
                    now,
                    "starting",
                    now,
                    now,
                    actor["username"],
                ),
            )
            self.repo.audit(c, actor["username"], "simulation_started", run_id, event=event)
        return {"run_id": run_id, "encounter_id": encounter_id}

    def control(self, token, run_id, action):
        if action not in ("pause", "resume", "stop"):
            raise ValueError("Choose pause, resume or stop")
        with self.repo.transaction() as c:
            actor = self._actor(c, token, "observe")
            run = c.execute("SELECT * FROM simulation_runs WHERE run_id=?", (run_id,)).fetchone()
            if run is None:
                raise ValueError("Simulation run not found")
            if run["status"] in TERMINAL:
                if action == "stop":
                    return {"run_id": run_id}
                raise ValueError("This run is already finished; replay it as a new run")
            counts = processing(c, run_id)
            if action == "resume" and counts["failed"]:
                raise ValueError("Retry the failed workflow events in Activity log before resuming")
            status = {"pause": "paused", "resume": "running", "stop": "stopped"}[action]
            c.execute(
                "UPDATE simulation_runs SET status=?,error=NULL,updated_at=? WHERE run_id=?",
                (status, utcnow(), run_id),
            )
            self.repo.audit(c, actor["username"], "simulation_" + action, run_id)
        return {"run_id": run_id}

    def detail(self, token, run_id, after=None, limit=600):
        if type(limit) is not int or not 1 <= limit <= 600:
            raise ValueError("Sample limit must be between 1 and 600")
        if after is not None and (type(after) is not int or not -1801 <= after <= 3600):
            raise ValueError("Sample cursor must be between -1801 and 3600")
        with self.repo.read() as c:
            c.execute("BEGIN")
            self._actor(c, token)
            row = c.execute(RUN_WITH_AGE + " WHERE r.run_id=?", (run_id,)).fetchone()
            if row is None:
                raise ValueError("Simulation run not found")
            run = dict(row)
            cursor = max(-1801, run["current_tick"] - limit) if after is None else after
            samples = [
                dict(r)
                for r in c.execute(
                    "SELECT * FROM simulation_samples WHERE run_id=? AND tick>? ORDER BY tick LIMIT ?",
                    (run_id, cursor, limit),
                )
            ]
            for sample in samples:
                sample["snapshot"] = json.loads(sample.pop("snapshot_json"))
                sample["result"] = json.loads(sample.pop("result_json"))
            forecasts = [
                dict(r)
                for r in c.execute(
                    "SELECT f.*,b.tick FROM forecast_predictions f JOIN simulation_batches b "
                    "ON b.event_id=f.source_event_id WHERE b.run_id=? ORDER BY b.tick DESC",
                    (run_id,),
                )
            ]
            for forecast in forecasts:
                evidence = json.loads(forecast["evidence"])
                forecast.update(
                    clinical_as_of=evidence["prediction_as_of"],
                    age_seconds=max(0, run["current_tick"] - forecast["tick"]),
                )
            warnings = []
            published = c.execute(
                "SELECT w.*,b.tick source_tick,f.probability,f.threshold FROM simulation_warnings w "
                "JOIN forecast_predictions f ON f.forecast_prediction_id=w.forecast_prediction_id "
                "JOIN simulation_batches b ON b.event_id=f.source_event_id WHERE w.run_id=? "
                "AND f.prediction_status='ready' AND f.probability>=f.threshold ORDER BY w.tick",
                (run_id,),
            ).fetchall()
            for f in published:
                endpoint = run["first_endpoint_tick"]
                outcome = "pending"
                if endpoint is not None and f["tick"] < endpoint <= f["source_tick"] + 1800:
                    outcome = "detected"
                elif endpoint is not None and endpoint <= f["tick"]:
                    outcome = "after_endpoint"
                elif run["current_tick"] >= f["source_tick"] + 1800:
                    outcome = "false_warning"
                warnings.append(
                    {
                        "tick": f["tick"],
                        "source_tick": f["source_tick"],
                        "forecast_prediction_id": f["forecast_prediction_id"],
                        "clinical_at": f["clinical_at"],
                        "probability": f["probability"],
                        "threshold": f["threshold"],
                        "outcome": outcome,
                    }
                )
            endpoint = (
                None
                if run["first_endpoint_tick"] is None
                else {
                    "tick": run["first_endpoint_tick"],
                    "clinical_at": run["first_endpoint_at"],
                    "detected": any(w["outcome"] == "detected" for w in warnings),
                    "lead_seconds": max(
                        (
                            run["first_endpoint_tick"] - w["tick"]
                            for w in warnings
                            if w["outcome"] == "detected"
                        ),
                        default=None,
                    ),
                }
            )
            return {
                "run": run,
                "samples": samples,
                "next_cursor": samples[-1]["tick"] if samples else cursor,
                "forecast": forecasts[0] if forecasts else None,
                "warnings": warnings,
                "processing": processing(c, run_id),
                "endpoint": endpoint,
            }


def transition(routing, result, reference, tick):
    """Compare against routed labels; never debounce escalation or invalid evidence."""
    key = [result.get("urgency_label"), reference, result.get("prediction_status")]
    last = routing.get("last")
    if last is None:
        routing.update(last=key, lower_since=None)
        return True
    if key == last:
        routing["lower_since"] = None
        return False
    level = lambda label: LABELS.index(label) if label in LABELS else -1
    escalation = any(level(key[i]) > level(last[i]) for i in (0, 1))
    unavailable = key[2] != "ready" and key[2] != last[2]
    recovered = key[2] == "ready" and last[2] != "ready"
    if escalation or unavailable or recovered:
        routing.update(last=key, lower_since=None)
        return True
    if routing.get("lower_since") is None:
        routing["lower_since"] = tick
    if tick - routing["lower_since"] >= 30:
        routing.update(last=key, lower_since=None)
        return True
    return False


class SimulationRunner:
    def __init__(self, repo, predictor=None):
        self.repo, self.predictor = repo, predictor or load_current_predictor()
        self.paths = {}

    def recover(self):
        with self.repo.transaction() as c:
            c.execute(
                "UPDATE simulation_runs SET status='paused',updated_at=? "
                "WHERE status NOT IN ('completed','stopped')",
                (utcnow(),),
            )

    def _path(self, run):
        if run["run_id"] not in self.paths:
            if run["generator_version"] != GENERATOR_VERSION:
                raise ValueError("Generator version changed; start a new run")
            self.paths = {
                run["run_id"]: {
                    r["tick"]: r for r in generate_trajectory(run["seed"], run["destination"], run["pattern"])
                }
            }
        return self.paths[run["run_id"]]

    def _batch(self, c, run, tick, snapshot, purpose):
        event_id = identity(run["run_id"], f"sample:{tick}")
        persist_observations(self.repo, c, {"username": run["created_by"]}, snapshot, event_id)
        c.execute(
            "INSERT INTO simulation_batches VALUES (?,?,?,?,?)",
            (event_id, run["run_id"], tick, purpose, snapshot["prediction_time"]),
        )
        c.execute(
            "UPDATE simulation_samples SET batch_event_id=? WHERE run_id=? AND tick=?",
            (event_id, run["run_id"], tick),
        )

    def _sample(self, c, run, row, result, purpose=None):
        snapshot = snapshot_for(run, row)
        reference = score_snapshot(snapshot)["urgency_label"]
        c.execute(
            "INSERT INTO simulation_samples VALUES (?,?,?,?,?,?,NULL,?)",
            (
                run["run_id"],
                row["tick"],
                snapshot["prediction_time"],
                json.dumps(snapshot),
                json.dumps(result),
                reference,
                utcnow(),
            ),
        )
        if purpose:
            self._batch(c, run, row["tick"], snapshot, purpose)
        return reference

    def step(self, run_id):
        """Commit exactly one logical second; callable independently of playback speed."""
        with self.repo.read() as c:
            row = c.execute(RUN_WITH_AGE + " WHERE r.run_id=?", (run_id,)).fetchone()
            if row is None or row["status"] not in ("starting", "running", "processing"):
                return False
            run = dict(row)
        path = self._path(run)
        # Compute outside SQLite's write lock; recheck the frontier before committing.
        tick = 0 if run["current_tick"] < 0 else run["current_tick"] + 1
        snapshot = snapshot_for(run, path[min(tick, run["duration_seconds"])])
        result = self.predictor(snapshot)
        with self.repo.transaction() as c:
            latest = c.execute("SELECT * FROM simulation_runs WHERE run_id=?", (run_id,)).fetchone()
            if latest["current_tick"] != run["current_tick"] or latest["status"] not in (
                "starting",
                "running",
                "processing",
            ):
                return False
            counts = processing(c, run_id)
            if counts["failed"]:
                c.execute(
                    "UPDATE simulation_runs SET status='failed',error=? WHERE run_id=?",
                    ("Workflow task failed; inspect Activity log and retry before resuming", run_id),
                )
                return False
            patient = c.execute(
                "SELECT status FROM patients WHERE patient_id=?", (run["patient_id"],)
            ).fetchone()
            if patient["status"] != "active":
                return False
            if run["speed"] == 10 and counts["pending"]:
                c.execute("UPDATE simulation_runs SET status='processing' WHERE run_id=?", (run_id,))
                return False
            if run["current_tick"] >= run["duration_seconds"]:
                if not counts["pending"]:
                    c.execute(
                        "UPDATE simulation_runs SET status='completed',updated_at=? WHERE run_id=?",
                        (utcnow(), run_id),
                    )
                return False
            if run["current_tick"] < 0:
                for past in range(-1800, 0):
                    self._sample(c, run, path[past], {}, "warmup" if past % 300 == 0 else None)
            routing = json.loads(run["routing_json"])
            reference = score_snapshot(snapshot)["urgency_label"]
            changed = transition(routing, result, reference, tick)
            first = run["first_endpoint_tick"] is None and reference in ("high", "critical")
            canonical = tick % 300 == 0
            purpose = "canonical" if canonical else "transition" if changed or first else None
            self._sample(c, run, path[tick], result, purpose)
            if canonical:
                routing.update(
                    last=[result.get("urgency_label"), reference, result.get("prediction_status")],
                    lower_since=None,
                )
            if first:
                c.execute(
                    "UPDATE simulation_runs SET first_endpoint_tick=?,first_endpoint_at=? WHERE run_id=?",
                    (tick, snapshot["prediction_time"], run_id),
                )
            c.execute(
                "UPDATE simulation_runs SET current_tick=?,routing_json=?,status=?,updated_at=? WHERE run_id=?",
                (
                    tick,
                    json.dumps(routing),
                    "processing" if purpose and run["speed"] == 10 else "running",
                    utcnow(),
                    run_id,
                ),
            )
            return True

    def serve(self):
        due = time.monotonic()
        while True:
            with self.repo.read() as c:
                row = c.execute(
                    "SELECT run_id,speed FROM simulation_runs WHERE status IN "
                    "('starting','running','processing') LIMIT 1"
                ).fetchone()
            if row is None:
                due = time.monotonic()
                time.sleep(0.1)
                continue
            delay = due - time.monotonic()
            if delay > 0:
                time.sleep(min(delay, 0.1))
                continue
            try:
                advanced = self.step(row["run_id"])
            except Exception as error:  # noqa: BLE001 -- persist visible failure, never advance silently.
                with self.repo.transaction() as c:
                    c.execute(
                        "UPDATE simulation_runs SET status='failed',error=?,updated_at=? WHERE run_id=?",
                        (f"Simulation stopped: {type(error).__name__}: {error}", utcnow(), row["run_id"]),
                    )
                advanced = False
            # Inference time is part of the interval, not an extra delay. Discard
            # blocked playback budget so recovery never produces catch-up bursts.
            now = time.monotonic()
            due = max(now, due + 1 / row["speed"]) if advanced else now + 0.1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    args = parser.parse_args()
    repo = Repository(args.db)
    # Separate ownership lock: the simulation producer must not compete with itself.
    from core.worker import Worker

    owner = Repository(str(repo.path) + ".simulation-owner")
    with Worker(owner).ownership():
        runner = SimulationRunner(repo)
        runner.recover()
        print("Simulation runner ready:", repo.path, flush=True)
        runner.serve()


if __name__ == "__main__":
    signal.signal(getattr(signal, "SIGBREAK", signal.SIGTERM), signal.default_int_handler)
    try:
        main()
    except KeyboardInterrupt:
        pass
