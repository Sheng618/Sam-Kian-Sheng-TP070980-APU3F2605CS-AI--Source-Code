ALTER TABLE handovers RENAME TO handovers_v5;
CREATE TABLE handovers (
 handover_id TEXT PRIMARY KEY, patient_id TEXT NOT NULL REFERENCES patients(patient_id),
 outgoing_owner TEXT NOT NULL REFERENCES users(username),
 receiving_owner TEXT NOT NULL REFERENCES users(username), pending_work TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('pending','acknowledged','completed','cancelled')),
 created_at TEXT NOT NULL, acknowledged_at TEXT, completed_at TEXT,
 encounter_id TEXT, summary TEXT, context_snapshot TEXT CHECK(context_snapshot IS NULL OR json_valid(context_snapshot)),
 updated_at TEXT, cancelled_at TEXT, revision INTEGER NOT NULL DEFAULT 0 CHECK(revision>=0),
 workflow_version INTEGER NOT NULL CHECK(workflow_version IN (0,1)),
 FOREIGN KEY(encounter_id,patient_id) REFERENCES encounters(encounter_id,patient_id),
 CHECK(workflow_version=0 OR (
  encounter_id IS NOT NULL AND summary IS NOT NULL AND length(trim(summary)) BETWEEN 1 AND 2000
  AND context_snapshot IS NOT NULL AND updated_at IS NOT NULL AND outgoing_owner<>receiving_owner
  AND (status<>'pending' OR (acknowledged_at IS NULL AND completed_at IS NULL AND cancelled_at IS NULL))
  AND (status<>'acknowledged' OR (acknowledged_at IS NOT NULL AND completed_at IS NULL AND cancelled_at IS NULL))
  AND (status<>'completed' OR (acknowledged_at IS NOT NULL AND completed_at IS NOT NULL AND cancelled_at IS NULL))
  AND (status<>'cancelled' OR (cancelled_at IS NOT NULL AND completed_at IS NULL))
 ))
);
INSERT INTO handovers (handover_id,patient_id,outgoing_owner,receiving_owner,pending_work,status,
 created_at,acknowledged_at,completed_at,workflow_version)
 SELECT handover_id,patient_id,outgoing_owner,receiving_owner,pending_work,status,
 created_at,acknowledged_at,completed_at,0 FROM handovers_v5;
DROP TABLE handovers_v5;
CREATE UNIQUE INDEX active_handover_encounter ON handovers(encounter_id)
 WHERE workflow_version=1 AND status IN ('pending','acknowledged');
CREATE TABLE handover_tasks (
 task_id TEXT PRIMARY KEY, handover_id TEXT NOT NULL REFERENCES handovers(handover_id),
 position INTEGER NOT NULL CHECK(position>=0), description TEXT NOT NULL CHECK(length(trim(description)) BETWEEN 1 AND 500),
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','completed')),
 completed_by TEXT REFERENCES users(username), completed_at TEXT, completion_note TEXT,
 UNIQUE(handover_id,position),
 CHECK((status='pending' AND completed_by IS NULL AND completed_at IS NULL AND completion_note IS NULL)
 OR (status='completed' AND completed_by IS NOT NULL AND completed_at IS NOT NULL
 AND completion_note IS NOT NULL AND length(trim(completion_note)) BETWEEN 1 AND 500))
);
CREATE TABLE handover_history (
 sequence INTEGER PRIMARY KEY AUTOINCREMENT, command_id TEXT NOT NULL UNIQUE,
 handover_id TEXT NOT NULL REFERENCES handovers(handover_id), actor TEXT NOT NULL,
 action TEXT NOT NULL, reason TEXT NOT NULL, recorded_at TEXT NOT NULL,
 previous_state TEXT CHECK(previous_state IS NULL OR json_valid(previous_state)),
 new_state TEXT NOT NULL CHECK(json_valid(new_state)),
 command_payload TEXT CHECK(command_payload IS NULL OR json_valid(command_payload))
);
INSERT INTO handover_history (command_id,handover_id,actor,action,reason,recorded_at,new_state)
 SELECT 'import:' || handover_id,handover_id,'migration','imported',
 'Imported legacy handover; encounter and earlier history are unavailable',
 strftime('%Y-%m-%dT%H:%M:%f+00:00','now'),
 json_object('status',status,'outgoing_owner',outgoing_owner,'receiving_owner',receiving_owner)
 FROM handovers;
PRAGMA user_version = 6;
