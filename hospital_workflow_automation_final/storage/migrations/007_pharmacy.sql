-- Additive migration: preserve all legacy generic API records without inventing history.
ALTER TABLE api_responses ADD COLUMN attempt_number INTEGER CHECK(attempt_number IS NULL OR attempt_number BETWEEN 1 AND 2);
ALTER TABLE api_responses ADD COLUMN failure_code TEXT;
CREATE UNIQUE INDEX api_attempt_identity ON api_responses(request_id,attempt_number) WHERE attempt_number IS NOT NULL;
CREATE TABLE pharmacy_checks (
 request_id TEXT PRIMARY KEY REFERENCES api_requests(request_id),
 event_id TEXT NOT NULL UNIQUE REFERENCES workflow_events(event_id),
 patient_id TEXT NOT NULL REFERENCES patients(patient_id), encounter_id TEXT NOT NULL,
 medication_code TEXT NOT NULL, quantity INTEGER NOT NULL CHECK(quantity BETWEEN 1 AND 1000),
 scenario TEXT NOT NULL CHECK(scenario IN ('normal','timeout','server_error','malformed_response')),
 requested_by TEXT NOT NULL REFERENCES users(username), requested_at TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('pending','available','unavailable','unknown','failed')),
 available_quantity INTEGER CHECK(available_quantity IS NULL OR available_quantity>=0),
 failure_code TEXT, failure_reason TEXT, completed_at TEXT,
 CHECK(request_id=event_id),
 FOREIGN KEY(encounter_id,patient_id) REFERENCES encounters(encounter_id,patient_id),
 CHECK((status='pending' AND completed_at IS NULL AND available_quantity IS NULL AND failure_code IS NULL AND failure_reason IS NULL)
 OR (status='failed' AND completed_at IS NOT NULL AND available_quantity IS NULL AND failure_code IS NOT NULL AND failure_reason IS NOT NULL)
 OR (status='unknown' AND completed_at IS NOT NULL AND available_quantity IS NULL AND failure_code IS NULL AND failure_reason IS NULL)
 OR (status IN ('available','unavailable') AND completed_at IS NOT NULL AND available_quantity IS NOT NULL AND failure_code IS NULL AND failure_reason IS NULL)),
 CHECK(status!='available' OR available_quantity>=quantity),
 CHECK(status!='unavailable' OR available_quantity<quantity)
);
CREATE INDEX pharmacy_encounter ON pharmacy_checks(encounter_id,requested_at);
CREATE TABLE pharmacy_history (
 sequence INTEGER PRIMARY KEY AUTOINCREMENT,
 request_id TEXT NOT NULL REFERENCES pharmacy_checks(request_id),
 status TEXT NOT NULL CHECK(status IN ('pending','available','unavailable','unknown','failed')),
 recorded_at TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL,
 UNIQUE(request_id,status)
);
PRAGMA user_version = 7;
