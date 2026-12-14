CREATE TABLE worker_runtime (
 slot INTEGER PRIMARY KEY CHECK(slot = 1),
 forecast_profile TEXT NOT NULL CHECK(forecast_profile IN ('legacy','spline-v6')),
 heartbeat_at TEXT NOT NULL,
 running INTEGER NOT NULL CHECK(running IN (0,1))
);
CREATE INDEX completed_events_by_time ON workflow_events(completed_at DESC)
 WHERE processing_status = 'completed';
PRAGMA user_version = 14;
