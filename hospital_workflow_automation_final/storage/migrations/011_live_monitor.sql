-- Retained for schema compatibility and historical data only.
-- Live monitoring was withdrawn on 20 October 2026; runtime code does not use these tables.
CREATE TABLE monitor_runs (
 monitor_id TEXT PRIMARY KEY,
 patient_id TEXT NOT NULL REFERENCES patients(patient_id),
 encounter_id TEXT NOT NULL REFERENCES encounters(encounter_id),
 scenario TEXT NOT NULL CHECK(scenario='deterioration_recovery_v1'),
 status TEXT NOT NULL CHECK(status IN ('ready','running','paused','stopped','completed','failed')),
 interval_seconds INTEGER NOT NULL CHECK(interval_seconds BETWEEN 2 AND 30),
 sample_count INTEGER NOT NULL DEFAULT 0 CHECK(sample_count BETWEEN 0 AND 12),
 revision INTEGER NOT NULL DEFAULT 0 CHECK(revision>=0),
 is_current INTEGER NOT NULL DEFAULT 1 CHECK(is_current IN (0,1)),
 created_by TEXT NOT NULL REFERENCES users(username),
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL, next_due_at TEXT,
 last_signature TEXT, failure_reason TEXT
);
CREATE UNIQUE INDEX one_current_monitor ON monitor_runs(encounter_id) WHERE is_current=1;
CREATE TABLE monitor_commands (
 command_id TEXT PRIMARY KEY, actor TEXT NOT NULL REFERENCES users(username),
 payload TEXT NOT NULL CHECK(json_valid(payload)),
 monitor_id TEXT NOT NULL REFERENCES monitor_runs(monitor_id), created_at TEXT NOT NULL
);
CREATE TABLE monitor_samples (
 event_id TEXT PRIMARY KEY REFERENCES observation_batches(event_id),
 monitor_id TEXT NOT NULL REFERENCES monitor_runs(monitor_id),
 sample_index INTEGER NOT NULL CHECK(sample_index BETWEEN 0 AND 11),
 phase TEXT NOT NULL,
 UNIQUE(monitor_id,sample_index)
);
PRAGMA user_version = 11;
