CREATE TABLE handover_drafts (
 draft_id TEXT PRIMARY KEY, patient_id TEXT NOT NULL REFERENCES patients(patient_id),
 encounter_id TEXT NOT NULL, prepared_by TEXT NOT NULL REFERENCES users(username),
 captured_at TEXT NOT NULL, generator_version TEXT NOT NULL,
 generated_summary TEXT NOT NULL CHECK(length(trim(generated_summary)) BETWEEN 1 AND 2000),
 generated_tasks TEXT NOT NULL CHECK(json_valid(generated_tasks) AND json_type(generated_tasks)='array'
  AND json_array_length(generated_tasks) BETWEEN 1 AND 20),
 source_snapshot TEXT NOT NULL CHECK(json_valid(source_snapshot)),
 outstanding_work TEXT NOT NULL CHECK(json_valid(outstanding_work) AND json_type(outstanding_work)='array'),
 FOREIGN KEY(encounter_id,patient_id) REFERENCES encounters(encounter_id,patient_id)
);
ALTER TABLE handovers ADD COLUMN source_draft_id TEXT REFERENCES handover_drafts(draft_id);
CREATE UNIQUE INDEX submitted_handover_draft ON handovers(source_draft_id) WHERE source_draft_id IS NOT NULL;
CREATE INDEX encounter_handover_drafts ON handover_drafts(encounter_id,captured_at);
PRAGMA user_version = 9;
