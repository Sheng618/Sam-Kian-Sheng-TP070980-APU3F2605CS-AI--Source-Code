"""Opt-in synthetic evaluation sidecars. No payloads, credentials or workflow writes."""

import json
import os
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path


def stamp():
    return {"wall_utc_ns": time.time_ns(), "monotonic_ns": time.monotonic_ns()}


class Measurement:
    def __init__(self, directory):
        self.directory = directory
        self.pid = os.getpid()
        self.path = directory / f"host-{self.pid}-{time.time_ns()}.jsonl"
        self.lock = threading.Lock()
        self.sequence = 0
        self.dropped = 0

    @classmethod
    def for_database(cls, database):
        directory = os.environ.get("HWA_FSV_TRACE_DIR")
        selected = os.environ.get("HWA_FSV_DISPOSABLE_DB")
        if directory and selected and Path(selected).resolve() == database and Path(directory).is_dir():
            return cls(Path(directory).resolve())
        return None

    def record(self, stage, *, at=None, event=None, **fields):
        at = at or stamp()
        if event is not None:
            fields.update(
                event_id=event.event_id,
                event_type=event.event_type,
                patient_id=event.patient_id,
                encounter_id=event.encounter_id,
                correlation_id=event.correlation_id,
                causation_id=event.causation_id,
                retry_count=event.retry_count,
            )
        with self.lock:
            self.sequence += 1
            row = dict(schema=1, stage=stage, pid=self.pid, sequence=self.sequence, **at, **fields)
            try:
                with self.path.open("a", encoding="utf-8", newline="\n") as stream:
                    stream.write(json.dumps(row, allow_nan=False) + "\n")
            except OSError, ValueError, TypeError:
                self.dropped += 1
                if self.dropped == 1:
                    print(f"FSV measurement write failed ({self.path.name})", file=sys.stderr)


def pending_lanes(connection, background_events):
    """Sample pending depth (includes in-flight tasks until their commit) and oldest age."""
    rows = connection.execute(
        "SELECT event_type,received_at FROM workflow_events WHERE processing_status='pending'"
    )
    counts = {"current": 0, "background": 0}
    oldest = {"current": None, "background": None}
    for event_type, received_at in rows:
        lane = "background" if event_type in background_events else "current"
        received = datetime.fromisoformat(received_at)
        counts[lane] += 1
        if oldest[lane] is None or received < oldest[lane]:
            oldest[lane] = received
    now = datetime.now(UTC)
    return {
        lane: {
            "pending_depth": counts[lane],
            "oldest_original_receipt_age_seconds": (
                (now - oldest[lane]).total_seconds() if oldest[lane] is not None else None
            ),
        }
        for lane in counts
    }
