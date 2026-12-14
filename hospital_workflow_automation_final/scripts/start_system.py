"""Run the local application, live simulation and mock services until Ctrl+C."""

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener
from uuid import uuid4

from core.forecast_profiles import (
    DEFAULT_FORECAST_PROFILE,
    FORECAST_PROFILES,
    ForecastProfileError,
    load_forecast_predictor,
)
from core.worker import Worker
from storage.repository import Repository

ROOT = Path(__file__).resolve().parents[1]
HTTP = build_opener(ProxyHandler({}))


def worker_running(repo):
    if not Path(f"{repo.path}.worker.lock").exists():
        return False
    try:
        with Worker(repo).ownership():
            return False
    except RuntimeError as error:
        if str(error) != "Another worker owns this database":
            raise
        return True


def producer_running(repo):
    """Probe the simulator's separate OS ownership lock without advancing it."""
    return worker_running(Repository(str(repo.path) + ".simulation-owner"))


def http_ready(port, service=None):
    try:
        path = "/health" if service else "/"
        with HTTP.open(f"http://127.0.0.1:{port}{path}", timeout=1) as response:
            body = response.read(65536).decode("utf-8")
        if service:
            data = json.loads(body)
            return data.get("service") == service and data.get("synthetic") is True
        return "<title>Hospital Workflow" in body
    except OSError, URLError, ValueError:
        return False


def port_in_use(port):
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def start(
    started,
    name,
    module,
    ready,
    log_directory,
    port=None,
    *,
    module_args=(),
    require_new=False,
    startup_marker=None,
    environment=None,
):
    if ready():
        if require_new:
            raise RuntimeError(f"{name} is already running. Stop it before selecting a forecast profile")
        print(f"{name}: already running", flush=True)
        return
    if port and port_in_use(port):
        raise RuntimeError(f"Port {port} is occupied by an unrecognised service")
    # For explicit profile launches, confirm that our child became ready even if another
    # process races to take the worker lock or application port.
    suffix = f"-{uuid4().hex[:8]}" if startup_marker else ""
    log_path = log_directory / f"{module.replace('.', '-')}{suffix}.log"
    options = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
        if os.name == "nt"
        else {"start_new_session": True}
    )
    with log_path.open("ab") as log:
        process = subprocess.Popen(
            [sys.executable, "-u", "-m", module, *module_args],
            cwd=ROOT,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            **options,
        )
        started[name] = (process, log_path)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"{name} exited with code {process.returncode}; inspect {log_path}")
        if ready() and (startup_marker is None or startup_marker.encode("utf-8") in log_path.read_bytes()):
            print(f"{name}: started (PID {process.pid})", flush=True)
            return
        time.sleep(0.2)
    raise RuntimeError(f"{name} did not become ready within 15 seconds; inspect {log_path}")


def supervise(started):
    if started:
        print("Press Ctrl+C to stop services started by this launcher.", flush=True)
    while started:
        for name, (process, log_path) in started.items():
            if process.poll() is not None:
                raise RuntimeError(f"{name} exited with code {process.returncode}; inspect {log_path}")
        time.sleep(0.2)


def stop_started(started):
    failures = []
    for name, (process, _) in reversed(started.items()):
        if process.poll() is not None:
            continue
        try:
            if os.name == "nt":
                # Signal the whole group, including the Windows venv interpreter child.
                try:
                    process.send_signal(signal.CTRL_BREAK_EVENT)
                    process.wait(timeout=5)
                except OSError, subprocess.TimeoutExpired:
                    result = subprocess.run(
                        ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                        capture_output=True,
                        text=True,
                        timeout=5,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        check=False,
                    )
                    if result.returncode and process.poll() is None:
                        raise RuntimeError(
                            result.stderr.strip() or f"taskkill exited with code {result.returncode}"
                        )
                    process.wait(timeout=5)
            else:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            print(f"{name}: stopped", flush=True)
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            failures.append(f"{name} (PID {process.pid}): {error}")
    if failures:
        raise RuntimeError("Could not stop " + "; ".join(failures))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--forecast-profile",
        choices=FORECAST_PROFILES,
        default=DEFAULT_FORECAST_PROFILE,
        help="Forecast profile (default: spline-v6; explicit rollback: legacy)",
    )
    parser.add_argument("--forecast-package", help="Directory containing the approved spline-v6 files")
    args = parser.parse_args(argv)
    package = str(Path(args.forecast_package).resolve()) if args.forecast_package is not None else None
    try:
        load_forecast_predictor(args.forecast_profile, package)
        if args.forecast_profile != "spline-v6" or package is not None:
            load_forecast_predictor("spline-v6")
    except ForecastProfileError as error:
        parser.error(str(error))
    if not (ROOT / "frontend/dist/index.html").is_file():
        raise RuntimeError("Build the frontend first: npm run build --prefix frontend")
    repo = Repository()
    if worker_running(repo) or producer_running(repo):
        raise RuntimeError("A worker already owns this database. Stop it before starting the system")
    if port_in_use(5000):
        raise RuntimeError("Application port 5000 is in use. Stop the running app before starting the system")
    repo.initialize()
    environment = {
        **os.environ,
        "HWA_DB": str(repo.path),
    }
    log_directory = repo.path.parent / "service-logs"
    log_directory.mkdir(parents=True, exist_ok=True)
    started = {}
    try:
        start(
            started,
            "Pharmacy",
            "mock_services.pharmacy_api",
            lambda: http_ready(5001, "mock_pharmacy"),
            log_directory,
            5001,
        )
        start(
            started,
            "Insurance",
            "mock_services.insurance_api",
            lambda: http_ready(5002, "mock_insurance"),
            log_directory,
            5002,
        )
        worker_args = ("--forecast-profile", args.forecast_profile)
        if package is not None:
            worker_args += ("--forecast-package", package)
        start(
            started,
            "Worker",
            "core.worker",
            lambda: worker_running(repo),
            log_directory,
            module_args=worker_args,
            require_new=True,
            startup_marker="Worker owns database:",
            environment=environment,
        )
        start(
            started,
            "Live monitor",
            "core.simulation_runtime",
            lambda: producer_running(repo),
            log_directory,
            module_args=("--db", str(repo.path)),
            require_new=True,
            startup_marker="Simulation runner ready:",
            environment=environment,
        )
        start(
            started,
            "Application",
            "api.server",
            lambda: http_ready(5000),
            log_directory,
            5000,
            require_new=True,
            startup_marker="Running on http://127.0.0.1:5000",
            environment=environment,
        )
        print(f"Forecast profile: {args.forecast_profile}")
        print(
            f"\nOpen http://127.0.0.1:5000\nDatabase: {repo.path}\nService logs: {log_directory}",
            flush=True,
        )
        supervise(started)
    except KeyboardInterrupt:
        print("\nStopping services...", flush=True)
    finally:
        stop_started(started)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Startup failed: {error}", file=sys.stderr)
        raise SystemExit(1) from None
