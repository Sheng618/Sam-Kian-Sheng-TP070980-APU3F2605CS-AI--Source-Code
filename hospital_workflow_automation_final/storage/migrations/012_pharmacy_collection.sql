-- Staff-owned synthetic collection tracking; no inventory or HTTP mutations.
CREATE TABLE pharmacy_collections (
 collection_id TEXT PRIMARY KEY,
 patient_id TEXT NOT NULL REFERENCES patients(patient_id), encounter_id TEXT NOT NULL,
 medication_code TEXT NOT NULL CHECK(medication_code IN ('MED-DEMO-A','MED-DEMO-B','MED-DEMO-C')),
 quantity INTEGER NOT NULL CHECK(typeof(quantity)='integer' AND quantity BETWEEN 1 AND 1000),
 authorisation_reference TEXT NOT NULL COLLATE NOCASE CHECK(length(trim(authorisation_reference)) BETWEEN 1 AND 120),
 authorised INTEGER NOT NULL CHECK(authorised=1),
 requested_by TEXT NOT NULL REFERENCES users(username), requested_at TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('requested','preparing','ready','collected','cancelled')),
 revision INTEGER NOT NULL DEFAULT 1 CHECK(revision>=1), updated_at TEXT NOT NULL,
 prepared_by TEXT REFERENCES users(username), prepared_at TEXT,
 ready_by TEXT REFERENCES users(username), ready_at TEXT,
 collected_by TEXT REFERENCES users(username), collected_at TEXT, collector_reference TEXT,
 cancelled_by TEXT REFERENCES users(username), cancelled_at TEXT,
 FOREIGN KEY(encounter_id,patient_id) REFERENCES encounters(encounter_id,patient_id),
 UNIQUE(encounter_id,authorisation_reference),
 CHECK((prepared_by IS NULL)=(prepared_at IS NULL)),
 CHECK((ready_by IS NULL)=(ready_at IS NULL)),
 CHECK((collected_by IS NULL)=(collected_at IS NULL)),
 CHECK((cancelled_by IS NULL)=(cancelled_at IS NULL)),
 CHECK((status='cancelled')=(cancelled_at IS NOT NULL)),
 CHECK((status='collected' AND collector_reference IS NOT NULL AND length(trim(collector_reference)) BETWEEN 1 AND 120)
    OR (status!='collected' AND collector_reference IS NULL AND collected_at IS NULL)),
 CHECK((status='requested' AND prepared_at IS NULL AND ready_at IS NULL)
    OR (status='preparing' AND prepared_at IS NOT NULL AND ready_at IS NULL)
    OR (status IN ('ready','collected') AND prepared_at IS NOT NULL AND ready_at IS NOT NULL)
    OR status='cancelled')
);
CREATE INDEX pharmacy_collection_encounter ON pharmacy_collections(encounter_id,status,requested_at);
CREATE TABLE pharmacy_collection_history (
 sequence INTEGER PRIMARY KEY AUTOINCREMENT,
 command_id TEXT NOT NULL UNIQUE,
 collection_id TEXT NOT NULL REFERENCES pharmacy_collections(collection_id),
 actor TEXT NOT NULL REFERENCES users(username),
 action TEXT NOT NULL CHECK(action IN ('requested','prepare','ready','collect','cancel')),
 reason TEXT NOT NULL, recorded_at TEXT NOT NULL,
 previous_state TEXT, new_state TEXT NOT NULL, command_payload TEXT NOT NULL
);
PRAGMA user_version = 12;
