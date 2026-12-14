"""Two killable computation lanes; the owning dispatcher alone writes SQLite."""

import ctypes
import multiprocessing as mp
import os
import signal
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from core.events import AgentError
from core.forecast_measurement import Measurement, pending_lanes, stamp
from core.lab_coordination import LAB_ROUTING_EVENTS
from storage.worker_runtime import HEARTBEAT_INTERVAL_SECONDS, record_heartbeat, record_lanes

BACKGROUND_EVENTS = (
    "forecast.requested",
    "lab.requested",
    *LAB_ROUTING_EVENTS,
    "schedule.requested",
    "pharmacy.requested",
    "insurance.requested",
)
TASK_SECONDS = {"current": 5.0, "background": 10.0}
STARTUP_SECONDS = 15.0


def default_routes(profile, package, *, current_lane=False):
    # Import inside the child. In particular, do not pickle model closures or DB connections.
    from agents.coordinator import CoordinatorAgent
    from agents.insurance import InsuranceAgent
    from agents.lab_results import LabResultsAgent
    from agents.patient_risk import PatientRiskAgent
    from agents.pharmacy import PharmacyAgent
    from agents.scheduler import SchedulerAgent
    from agents.vitals_monitoring import VitalsMonitoringAgent
    from core.forecast_profiles import load_forecast_predictor

    predictor = load_forecast_predictor(profile, package)
    current_predictor = None
    if current_lane:
        from core.simulation_physiology import load_current_predictor

        try:
            current_predictor = load_current_predictor()
        except Exception as error:  # noqa: BLE001 -- the agent can still save model-unavailable evidence.
            print(f"Current model preparation failed ({type(error).__name__})", file=sys.stderr, flush=True)
    agents = [
        CoordinatorAgent(),
        VitalsMonitoringAgent(),
        PatientRiskAgent(current_predictor, forecast_predictor=predictor),
        LabResultsAgent(),
        SchedulerAgent(),
        PharmacyAgent(),
        InsuranceAgent(),
    ]
    return {kind: agent for agent in agents for kind in agent.accepted_events}


def _watch_parent(parent_pid):
    """Cover the brief startup interval before Windows job assignment as well."""
    if os.name == "nt":
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x00100000, False, parent_pid)
        if not handle:
            os._exit(2)

        def watch():
            kernel.WaitForSingleObject(handle, 0xFFFFFFFF)
            kernel.CloseHandle(handle)
            os._exit(2)
    else:

        def watch():
            while os.getppid() == parent_pid:
                time.sleep(0.2)
            os._exit(2)

    threading.Thread(target=watch, daemon=True).start()


def _child(connection, parent_pid, profile, package, route_factory, lane_name=None, trace_directory=None):
    _watch_parent(parent_pid)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    if os.name == "nt":
        signal.signal(signal.SIGBREAK, signal.SIG_IGN)
    trace = Measurement(Path(trace_directory)) if trace_directory else None
    try:
        routes = (
            default_routes(profile, package, current_lane=lane_name == "current")
            if route_factory is default_routes
            else route_factory(profile, package)
        )
        simulation_forecast = None
        connection.send(("ready",))
        while True:
            token, event, context = connection.recv()
            started = stamp() if trace else None
            if trace:
                trace.record("compute_started", at=started, event=event, attempt_id=token, lane=lane_name)
            try:
                if event.event_type == "pharmacy.requested":
                    from core.http_client import PharmacyClient

                    context["pharmacy_attempts"] = PharmacyClient().check(event.payload)
                if event.event_type == "insurance.requested":
                    from core.http_client import InsuranceClient

                    context["insurance_attempts"] = InsuranceClient().check(event.payload)
                agent = routes[event.event_type]
                if (
                    route_factory is default_routes
                    and event.event_type == "forecast.requested"
                    and context.get("simulation")
                    and (profile != "spline-v6" or package is not None)
                ):
                    if simulation_forecast is None:
                        simulation_forecast = default_routes("spline-v6", None)["forecast.requested"]
                    agent = simulation_forecast
                result = agent.handle(event, context)
                if trace:
                    trace.record("compute_finished", event=event, attempt_id=token, outcome="result")
                connection.send(("result", token, result))
            except Exception as error:  # noqa: BLE001 -- isolate handlers and return only safe error details.
                detail = str(error) if isinstance(error, AgentError) else type(error).__name__
                if trace:
                    trace.record("compute_finished", event=event, attempt_id=token, outcome="error")
                connection.send(("error", token, detail))
    except EOFError, BrokenPipeError:
        pass
    finally:
        connection.close()


class _WindowsJob:
    """Kill all assigned children if the parent's last job handle closes or it dies."""

    def __init__(self):
        self.handle = None
        if os.name != "nt":
            return
        from ctypes import wintypes

        class Basic(ctypes.Structure):
            _fields_ = [
                ("process_time", ctypes.c_int64),
                ("job_time", ctypes.c_int64),
                ("flags", wintypes.DWORD),
                ("min_ws", ctypes.c_size_t),
                ("max_ws", ctypes.c_size_t),
                ("active", wintypes.DWORD),
                ("affinity", ctypes.c_size_t),
                ("priority", wintypes.DWORD),
                ("scheduling", wintypes.DWORD),
            ]

        class Io(ctypes.Structure):
            _fields_ = [
                (name, ctypes.c_uint64)
                for name in ("read_ops", "write_ops", "other_ops", "read_bytes", "write_bytes", "other_bytes")
            ]

        class Extended(ctypes.Structure):
            _fields_ = [
                ("basic", Basic),
                ("io", Io),
                ("process_limit", ctypes.c_size_t),
                ("job_limit", ctypes.c_size_t),
                ("peak_process", ctypes.c_size_t),
                ("peak_job", ctypes.c_size_t),
            ]

        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        self.kernel.CreateJobObjectW.restype = wintypes.HANDLE
        self.kernel.SetInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        self.kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.handle = self.kernel.CreateJobObjectW(None, None)
        limits = Extended()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.handle or not self.kernel.SetInformationJobObject(
            self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)
        ):
            self.close()
            raise RuntimeError("Cannot establish child process cleanup")

    def add(self, process):
        if self.handle and not self.kernel.AssignProcessToJobObject(self.handle, int(process.sentinel)):
            raise RuntimeError("Cannot bind child lifetime to worker")

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


class Lane:
    def __init__(self, name, seconds):
        self.name, self.seconds = name, seconds
        self.process = self.connection = self.task = None
        self.ready = False
        self.start_deadline = self.deadline = None
        self.started_at = self.deadline_at = None

    def start(self, job, profile, package, route_factory, trace_directory=None):
        parent, child = mp.get_context("spawn").Pipe()
        self.process = mp.get_context("spawn").Process(
            target=_child,
            args=(child, os.getpid(), profile, package, route_factory, self.name, trace_directory),
            daemon=True,
            name="hwa-" + self.name,
        )
        self.connection = parent
        self.start_deadline = time.monotonic() + STARTUP_SECONDS
        try:
            self.process.start()
            job.add(self.process)
        except BaseException:
            self.close()
            raise
        finally:
            child.close()

    def close(self):
        if self.connection:
            self.connection.close()
        if self.process:
            if self.process.pid is not None:
                if self.process.is_alive():
                    self.process.terminate()
                self.process.join(timeout=0.5)
                if self.process.is_alive():
                    self.process.kill()
                    self.process.join(timeout=0.5)
            self.process.close()
        self.process = self.connection = None
        self.ready = False

    def snapshot(self):
        return {
            "state": "running" if self.task and self.ready else "starting" if self.task else "idle",
            "event_id": self.task[1].event_id if self.task else None,
            "event_type": self.task[1].event_type if self.task else None,
            "started_at": self.started_at if self.task and self.ready else None,
            "deadline_at": self.deadline_at if self.task and self.ready else None,
        }


class SupervisedDispatcher:
    def __init__(self, worker, profile, package=None, *, route_factory=default_routes, task_seconds=None):
        self.worker, self.profile, self.package = worker, profile, package
        self.route_factory = route_factory
        seconds = TASK_SECONDS if task_seconds is None else task_seconds
        self.lanes = {name: Lane(name, seconds[name]) for name in TASK_SECONDS}
        self.job = None
        self.next_heartbeat = 0
        self.last_status = None

    def __enter__(self):
        if not self.worker._owned:
            raise RuntimeError("Acquire worker ownership before dispatch")
        self.job = _WindowsJob()
        return self

    def __exit__(self, *_args):
        for lane in self.lanes.values():
            lane.close()
            lane.task = None
        self.job.close()
        record_lanes(self.worker.repo, {name: lane.snapshot() for name, lane in self.lanes.items()})

    def _failed(self, lane, detail):
        try:
            if lane.task:
                self.worker.fail(lane.task[1], AgentError(detail), attempt_id=lane.task[0])
        finally:
            lane.close()
            lane.task = None

    def _send(self, lane):
        token, event, _agent, context = lane.task
        if self.worker.measurement:
            self.worker.measurement.record("dispatched", event=event, attempt_id=token, lane=lane.name)
        now = datetime.now(UTC)
        lane.started_at = now.isoformat()
        lane.deadline_at = (now + timedelta(seconds=lane.seconds)).isoformat()
        lane.deadline = time.monotonic() + lane.seconds
        lane.connection.send((token, event, context))

    def _poll(self, lane):
        if not lane.process:
            return
        if not lane.process.is_alive():
            self._failed(lane, "Assessment process exited; administrator retry required")
            return
        if (lane.task or not lane.ready) and time.monotonic() >= (
            lane.deadline if lane.ready and lane.task else lane.start_deadline
        ):
            self._failed(lane, "Assessment exceeded its execution deadline; administrator retry required")
            return
        try:
            if not lane.connection.poll():
                return
            message = lane.connection.recv()
            if message == ("ready",) and not lane.ready:
                lane.ready = True
                if lane.task:
                    self._send(lane)
            elif lane.task and message[0] in {"result", "error"} and message[1] == lane.task[0]:
                token, event, agent, _ = lane.task
                if self.worker.measurement:
                    self.worker.measurement.record(
                        "result_received", event=event, attempt_id=token, outcome=message[0]
                    )
                try:
                    if message[0] == "error":
                        raise AgentError(message[2])
                    self.worker.complete(event, agent, message[2], attempt_id=token)
                except Exception as error:  # noqa: BLE001 -- rollback effects and fail only this durable task.
                    self.worker.fail(event, error, attempt_id=token)
                lane.task = None
            else:
                self._failed(lane, "Assessment returned an unexpected task identity")
        except EOFError, BrokenPipeError, OSError:
            self._failed(lane, "Assessment connection closed; administrator retry required")

    def _dispatch(self, lane):
        if lane.task:
            return
        event = None
        token = None
        trace = self.worker.measurement
        try:
            with self.worker.repo.read() as c:
                operator = "IN" if lane.name == "background" else "NOT IN"
                row = c.execute(
                    "SELECT * FROM workflow_events WHERE processing_status='pending' AND event_type "
                    + operator
                    + " ("
                    + ",".join("?" for _ in BACKGROUND_EVENTS)
                    + ") ORDER BY sequence LIMIT 1",
                    BACKGROUND_EVENTS,
                ).fetchone()
                if row is None:
                    return
                event = self.worker.repo.event(row)
                token = str(uuid4())
                if trace:
                    selected_at = stamp()
                    queues = pending_lanes(c, BACKGROUND_EVENTS)
                    trace.record(
                        "dequeued", at=selected_at, event=event, attempt_id=token, lane=lane.name,
                        cold=lane.process is None, queues=queues,
                    )
                event, agent, context = self.worker.prepare(c, row)
            lane.task = (token, event, agent, context)
            if lane.process is None:
                # Current work never needs to load or wait for the forecast package.
                lane.start(
                    self.job,
                    self.profile if lane.name == "background" else "legacy",
                    self.package if lane.name == "background" else None,
                    self.route_factory,
                    trace.directory if trace else None,
                )
            if lane.ready:
                self._send(lane)
        except Exception as error:
            if event is None:
                raise
            self.worker.fail(event, error, attempt_id=token)
            lane.close()
            lane.task = None

    def tick(self):
        if not self.worker._owned:
            raise RuntimeError("Worker ownership lost")
        for lane in self.lanes.values():
            self._poll(lane)
        for lane in self.lanes.values():
            self._dispatch(lane)
        from core.insurance_case_worker import process_case_work

        case_work = process_case_work(self.worker.repo) if self.lanes["background"].task is None else False
        status = {name: lane.snapshot() for name, lane in self.lanes.items()}
        if time.monotonic() >= self.next_heartbeat:
            record_heartbeat(self.worker.repo, self.profile)
            self.next_heartbeat = time.monotonic() + HEARTBEAT_INTERVAL_SECONDS
        if status != self.last_status:
            record_lanes(self.worker.repo, status)
            self.last_status = status
        if case_work or any(lane.task for lane in self.lanes.values()):
            return True
        with self.worker.repo.read() as c:
            return (
                c.execute(
                    "SELECT 1 FROM workflow_events WHERE processing_status='pending' LIMIT 1"
                ).fetchone()
                is not None
            )
