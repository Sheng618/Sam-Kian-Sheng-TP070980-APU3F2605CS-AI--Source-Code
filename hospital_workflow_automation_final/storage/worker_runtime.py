"""Database-bound status for the owned worker's processing loop."""

import json
from datetime import UTC, datetime

from core.events import utcnow
from core.forecast_profiles import LEGACY_THRESHOLD, SPLINE_MODEL_VERSION, SPLINE_THRESHOLD

HEARTBEAT_INTERVAL_SECONDS = 5
HEARTBEAT_TIMEOUT_SECONDS = 15


def record_heartbeat(repository, profile):
    with repository.transaction() as c:
        c.execute(
            "INSERT INTO worker_runtime (slot,forecast_profile,heartbeat_at,running) VALUES (1,?,?,1) "
            "ON CONFLICT(slot) DO UPDATE SET forecast_profile=excluded.forecast_profile,"
            "heartbeat_at=excluded.heartbeat_at,running=1",
            (profile, utcnow()),
        )


def record_stop(repository):
    with repository.transaction() as c:
        c.execute("UPDATE worker_runtime SET running=0,lanes_json='{}' WHERE slot=1")


def record_lanes(repository, lanes):
    """Parent-owned execution status, never a second task or ownership authority."""
    with repository.transaction() as c:
        c.execute("UPDATE worker_runtime SET lanes_json=? WHERE slot=1", (json.dumps(lanes),))


def read_worker_status(repository):
    with repository.read() as c:
        c.execute("BEGIN")
        runtime = c.execute("SELECT * FROM worker_runtime WHERE slot=1").fetchone()
        completed = c.execute(
            "SELECT completed_at FROM workflow_events WHERE processing_status='completed' "
            "ORDER BY completed_at DESC LIMIT 1"
        ).fetchone()
        pending = c.execute(
            "SELECT received_at FROM workflow_events WHERE processing_status='pending' ORDER BY sequence LIMIT 1"
        ).fetchone()

    now = datetime.now(UTC)
    heartbeat = runtime["heartbeat_at"] if runtime else None
    if runtime is None:
        state = "unknown"
    elif not runtime["running"]:
        state = "stopped"
    elif 0 <= (now - datetime.fromisoformat(heartbeat)).total_seconds() < HEARTBEAT_TIMEOUT_SECONDS:
        state = "running"
    else:
        state = "stale"

    profile = runtime["forecast_profile"] if runtime else None
    pending_at = pending["received_at"] if pending else None
    pending_age = (
        max(0, int((now - datetime.fromisoformat(pending_at)).total_seconds())) if pending_at else None
    )
    return {
        "state": state,
        "profile": profile,
        "model_version": SPLINE_MODEL_VERSION if profile == "spline-v6" else None,
        "threshold": {"legacy": LEGACY_THRESHOLD, "spline-v6": SPLINE_THRESHOLD}.get(profile),
        "heartbeat_at": heartbeat,
        "last_completed_at": completed["completed_at"] if completed else None,
        "oldest_pending_at": pending_at,
        "oldest_pending_seconds": pending_age,
        "lanes": json.loads(runtime["lanes_json"]) if runtime and state == "running" else {},
    }
