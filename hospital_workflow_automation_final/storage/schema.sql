PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS users (
 username TEXT PRIMARY KEY, password_hash TEXT NOT NULL,
 role TEXT NOT NULL CHECK(role IN ('admin','nurse','scheduler','pharmacy','insurance','viewer')),
 active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1))
);
CREATE TABLE IF NOT EXISTS sessions (
 token_hash TEXT PRIMARY KEY, username TEXT NOT NULL REFERENCES users(username),
 expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS patients (
 patient_id TEXT PRIMARY KEY, display_name TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'registered' CHECK(status IN ('registered','active','closed')),
 synthetic INTEGER NOT NULL DEFAULT 1 CHECK(synthetic=1), created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS encounters (
 encounter_id TEXT PRIMARY KEY, patient_id TEXT NOT NULL REFERENCES patients(patient_id),
 status TEXT NOT NULL CHECK(status IN ('open','closed')), started_at TEXT NOT NULL,
 UNIQUE(encounter_id, patient_id)
);
CREATE TABLE IF NOT EXISTS workflow_events (
 sequence INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE,
 patient_id TEXT NOT NULL REFERENCES patients(patient_id), encounter_id TEXT NOT NULL,
 event_type TEXT NOT NULL, source_agent TEXT NOT NULL, occurred_at TEXT NOT NULL,
 received_at TEXT NOT NULL, correlation_id TEXT NOT NULL,
 payload TEXT NOT NULL CHECK(json_valid(payload)),
 processing_status TEXT NOT NULL DEFAULT 'pending'
 CHECK(processing_status IN ('pending','processing','completed','failed')),
 retry_count INTEGER NOT NULL DEFAULT 0 CHECK(retry_count>=0),
 causation_id TEXT REFERENCES workflow_events(event_id), last_error TEXT,
 completed_at TEXT,
 FOREIGN KEY(encounter_id,patient_id) REFERENCES encounters(encounter_id,patient_id)
);
CREATE INDEX IF NOT EXISTS pending_events ON workflow_events(processing_status, sequence);
CREATE TABLE IF NOT EXISTS observations (
 observation_id TEXT PRIMARY KEY, patient_id TEXT NOT NULL REFERENCES patients(patient_id),
 encounter_id TEXT NOT NULL, kind TEXT NOT NULL, value REAL, unit TEXT NOT NULL,
 observed_at TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('valid','invalid','missing')),
 FOREIGN KEY(encounter_id,patient_id) REFERENCES encounters(encounter_id,patient_id)
);
CREATE TABLE IF NOT EXISTS lab_results (
 result_id TEXT PRIMARY KEY, patient_id TEXT NOT NULL REFERENCES patients(patient_id),
 encounter_id TEXT NOT NULL, test_name TEXT NOT NULL, value REAL, unit TEXT,
 status TEXT NOT NULL CHECK(status IN ('pending','released','failed')), updated_at TEXT NOT NULL,
 FOREIGN KEY(encounter_id,patient_id) REFERENCES encounters(encounter_id,patient_id)
);
CREATE TABLE IF NOT EXISTS risk_predictions (
 prediction_id TEXT PRIMARY KEY, event_id TEXT NOT NULL REFERENCES workflow_events(event_id),
 urgency TEXT CHECK(urgency IN ('low','medium','high','critical')),
 status TEXT NOT NULL CHECK(status IN ('available','unavailable','invalid_input')),
 probabilities TEXT CHECK(probabilities IS NULL OR json_valid(probabilities)),
 model_version TEXT, explanation TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS alerts (
 alert_id TEXT PRIMARY KEY, event_id TEXT NOT NULL REFERENCES workflow_events(event_id),
 alert_key TEXT NOT NULL UNIQUE, indicator TEXT NOT NULL,
 urgency TEXT NOT NULL CHECK(urgency IN ('low','medium','high','critical')),
 status TEXT NOT NULL CHECK(status IN ('open','acknowledged','resolved')),
 owner TEXT REFERENCES users(username), required_action TEXT NOT NULL,
 created_at TEXT NOT NULL, acknowledged_by TEXT REFERENCES users(username), acknowledged_at TEXT
);
CREATE TABLE IF NOT EXISTS appointments (
 appointment_id TEXT PRIMARY KEY, patient_id TEXT NOT NULL REFERENCES patients(patient_id),
 resource TEXT NOT NULL, slot TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('proposed','confirmed','cancelled','completed')),
 priority INTEGER NOT NULL CHECK(priority>=0), owner TEXT REFERENCES users(username)
);
CREATE UNIQUE INDEX IF NOT EXISTS confirmed_slot ON appointments(resource,slot)
 WHERE status='confirmed';
CREATE TABLE IF NOT EXISTS handovers (
 handover_id TEXT PRIMARY KEY, patient_id TEXT NOT NULL REFERENCES patients(patient_id),
 outgoing_owner TEXT NOT NULL REFERENCES users(username),
 receiving_owner TEXT NOT NULL REFERENCES users(username), pending_work TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('pending','acknowledged','completed')),
 created_at TEXT NOT NULL, acknowledged_at TEXT, completed_at TEXT
);
CREATE TABLE IF NOT EXISTS agent_actions (
 action_id TEXT PRIMARY KEY, event_id TEXT NOT NULL REFERENCES workflow_events(event_id),
 agent TEXT NOT NULL, action TEXT NOT NULL, reason TEXT NOT NULL,
 outcome TEXT NOT NULL CHECK(outcome IN ('completed','failed')), created_at TEXT NOT NULL,
 UNIQUE(event_id,agent,action)
);
CREATE TABLE IF NOT EXISTS api_requests (
 request_id TEXT PRIMARY KEY, event_id TEXT NOT NULL REFERENCES workflow_events(event_id),
 service TEXT NOT NULL CHECK(service IN ('pharmacy','insurance')),
 payload TEXT NOT NULL CHECK(json_valid(payload)),
 status TEXT NOT NULL CHECK(status IN ('pending','completed','failed')),
 retry_count INTEGER NOT NULL DEFAULT 0 CHECK(retry_count>=0), created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS api_responses (
 response_id TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES api_requests(request_id),
 status_code INTEGER, payload TEXT CHECK(payload IS NULL OR json_valid(payload)),
 outcome TEXT NOT NULL CHECK(outcome IN ('success','timeout','invalid','server_error')),
 received_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS staff_decisions (
 decision_id TEXT PRIMARY KEY, event_id TEXT NOT NULL REFERENCES workflow_events(event_id),
 actor TEXT NOT NULL REFERENCES users(username), reason TEXT NOT NULL,
 decision TEXT NOT NULL CHECK(decision IN ('confirmed','overridden','rejected')),
 previous_value TEXT, new_value TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decision_logs (
 log_id TEXT PRIMARY KEY, event_id TEXT REFERENCES workflow_events(event_id),
 correlation_id TEXT, actor TEXT NOT NULL, action TEXT NOT NULL, reason TEXT NOT NULL,
 outcome TEXT NOT NULL CHECK(outcome IN ('completed','failed','denied')), created_at TEXT NOT NULL
);
PRAGMA user_version = 1;
