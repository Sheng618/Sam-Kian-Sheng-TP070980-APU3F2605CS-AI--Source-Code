ALTER TABLE appointments RENAME TO appointments_v4;
DROP INDEX confirmed_slot;
CREATE TABLE appointments (
 appointment_id TEXT PRIMARY KEY, patient_id TEXT NOT NULL REFERENCES patients(patient_id),
 resource TEXT NOT NULL, slot TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('pending','proposed','unavailable','confirmed','cancelled','completed')),
 priority INTEGER NOT NULL CHECK(priority>=0), owner TEXT REFERENCES users(username),
 encounter_id TEXT, request_event_id TEXT UNIQUE REFERENCES workflow_events(event_id),
 requested_slot TEXT, requested_by TEXT REFERENCES users(username), requested_at TEXT,
 request_reason TEXT, proposal_reason TEXT, updated_at TEXT,
 revision INTEGER NOT NULL DEFAULT 0 CHECK(revision>=0),
 FOREIGN KEY(encounter_id,patient_id) REFERENCES encounters(encounter_id,patient_id),
 CHECK(request_event_id IS NULL OR (
  appointment_id=request_event_id AND encounter_id IS NOT NULL AND requested_slot IS NOT NULL
  AND requested_by IS NOT NULL AND requested_at IS NOT NULL AND updated_at IS NOT NULL
  AND request_reason IS NOT NULL AND length(trim(request_reason))>0 AND priority BETWEEN 0 AND 3
  AND resource IN ('review_room_a','review_room_b','assessment_station')
  AND length(slot)=25 AND substr(slot,20)='+00:00' AND substr(slot,15,2) IN ('00','30')
  AND substr(slot,18,2)='00'
  AND (status NOT IN ('confirmed','completed') OR owner IS NOT NULL)
 ))
);
INSERT INTO appointments (appointment_id,patient_id,resource,slot,status,priority,owner)
 SELECT appointment_id,patient_id,resource,slot,status,priority,owner FROM appointments_v4;
DROP TABLE appointments_v4;
CREATE UNIQUE INDEX confirmed_slot ON appointments(resource,slot) WHERE status='confirmed';
CREATE UNIQUE INDEX confirmed_patient_slot ON appointments(patient_id,slot)
 WHERE status='confirmed' AND request_event_id IS NOT NULL;
CREATE TABLE schedule_history (
 sequence INTEGER PRIMARY KEY AUTOINCREMENT, history_id TEXT NOT NULL UNIQUE,
 appointment_id TEXT NOT NULL REFERENCES appointments(appointment_id),
 event_id TEXT REFERENCES workflow_events(event_id), actor TEXT NOT NULL,
 action TEXT NOT NULL, reason TEXT NOT NULL CHECK(length(trim(reason))>0), recorded_at TEXT NOT NULL,
 previous_state TEXT CHECK(previous_state IS NULL OR json_valid(previous_state)),
 new_state TEXT NOT NULL CHECK(json_valid(new_state)),
 command_payload TEXT CHECK(command_payload IS NULL OR json_valid(command_payload))
);
INSERT INTO schedule_history (history_id,appointment_id,actor,action,reason,recorded_at,new_state)
 SELECT 'import:' || appointment_id,appointment_id,'migration','imported',
 'Imported legacy appointment; earlier history and encounter metadata are unavailable',
 strftime('%Y-%m-%dT%H:%M:%f+00:00','now'),
 json_object('status',status,'priority',priority,'slot',slot,'owner',owner,'revision',revision)
 FROM appointments;
CREATE TABLE schedule_priority_proposals (
 proposal_id TEXT PRIMARY KEY, appointment_id TEXT NOT NULL REFERENCES appointments(appointment_id),
 base_revision INTEGER NOT NULL CHECK(base_revision>=0),
 previous_priority INTEGER NOT NULL CHECK(previous_priority BETWEEN 0 AND 3),
 proposed_priority INTEGER NOT NULL CHECK(proposed_priority BETWEEN 0 AND 3),
 reason TEXT NOT NULL CHECK(length(trim(reason))>0), proposed_by TEXT NOT NULL REFERENCES users(username),
 source_alert_id TEXT REFERENCES alerts(alert_id), created_at TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','superseded')),
 decided_by TEXT REFERENCES users(username), decided_at TEXT,
 CHECK(previous_priority<>proposed_priority),
 CHECK((status='pending' AND decided_by IS NULL AND decided_at IS NULL)
 OR (status<>'pending' AND decided_by IS NOT NULL AND decided_at IS NOT NULL))
);
CREATE UNIQUE INDEX pending_schedule_priority ON schedule_priority_proposals(appointment_id)
 WHERE status='pending';
CREATE INDEX scheduling_queue ON appointments(status,priority,requested_at);
PRAGMA user_version = 5;
