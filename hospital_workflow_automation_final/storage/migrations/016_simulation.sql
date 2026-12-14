CREATE TABLE simulation_instance (
 singleton INTEGER PRIMARY KEY CHECK(singleton=1)
);
CREATE TABLE simulation_runs (
 run_id TEXT PRIMARY KEY, patient_id TEXT NOT NULL REFERENCES patients(patient_id),
 encounter_id TEXT NOT NULL UNIQUE REFERENCES encounters(encounter_id),
 destination TEXT NOT NULL CHECK(destination IN ('low','medium','high','critical')),
 pattern TEXT NOT NULL CHECK(pattern IN ('gradual','sudden')),
 speed INTEGER NOT NULL CHECK(speed IN (1,10)), seed TEXT NOT NULL,
 generator_version TEXT NOT NULL, anchor_at TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('starting','running','processing','paused','completed','stopped','failed')),
 current_tick INTEGER NOT NULL DEFAULT -1801, duration_seconds INTEGER NOT NULL DEFAULT 3600,
 first_endpoint_tick INTEGER, first_endpoint_at TEXT,
 routing_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(routing_json)),
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL, error TEXT,
 created_by TEXT REFERENCES users(username),
 FOREIGN KEY(encounter_id,patient_id) REFERENCES encounters(encounter_id,patient_id)
);
CREATE UNIQUE INDEX simulation_one_active ON simulation_runs((1))
 WHERE status NOT IN ('completed','stopped');
CREATE TABLE simulation_samples (
 run_id TEXT NOT NULL REFERENCES simulation_runs(run_id), tick INTEGER NOT NULL,
 clinical_at TEXT NOT NULL, snapshot_json TEXT NOT NULL CHECK(json_valid(snapshot_json)),
 result_json TEXT NOT NULL CHECK(json_valid(result_json)), reference_label TEXT,
 batch_event_id TEXT UNIQUE REFERENCES observation_batches(event_id), recorded_at TEXT NOT NULL,
 PRIMARY KEY(run_id,tick)
);
CREATE TABLE simulation_batches (
 event_id TEXT PRIMARY KEY REFERENCES observation_batches(event_id),
 run_id TEXT NOT NULL, tick INTEGER NOT NULL,
 purpose TEXT NOT NULL CHECK(purpose IN ('warmup','canonical','transition')),
 clinical_at TEXT NOT NULL,
 UNIQUE(run_id,tick),
 FOREIGN KEY(run_id,tick) REFERENCES simulation_samples(run_id,tick)
);
CREATE TABLE simulation_warnings (
 forecast_prediction_id TEXT PRIMARY KEY REFERENCES forecast_predictions(forecast_prediction_id),
 run_id TEXT NOT NULL REFERENCES simulation_runs(run_id), tick INTEGER NOT NULL,
 clinical_at TEXT NOT NULL, published_at TEXT NOT NULL
);
PRAGMA user_version=16;
