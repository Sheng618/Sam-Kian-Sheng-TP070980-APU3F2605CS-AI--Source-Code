-- Release the inbound draft foreign keys during the table rebuild. The migration
-- transaction restores every link before any other connection can see the change.
CREATE TEMP TABLE saved_draft_links AS
 SELECT handover_id,source_draft_id FROM handovers WHERE source_draft_id IS NOT NULL;
UPDATE handovers SET source_draft_id=NULL WHERE source_draft_id IS NOT NULL;
CREATE TABLE handover_drafts_v20 (
 draft_id TEXT PRIMARY KEY, patient_id TEXT NOT NULL REFERENCES patients(patient_id),
 encounter_id TEXT NOT NULL, prepared_by TEXT NOT NULL REFERENCES users(username),
 captured_at TEXT NOT NULL, generator_version TEXT NOT NULL,
 generated_summary TEXT NOT NULL CHECK(length(trim(generated_summary)) BETWEEN 1 AND 2000),
 generated_tasks TEXT NOT NULL CHECK(json_valid(generated_tasks) AND json_type(generated_tasks)='array'
  AND json_array_length(generated_tasks) BETWEEN 0 AND 20),
 source_snapshot TEXT NOT NULL CHECK(json_valid(source_snapshot)),
 outstanding_work TEXT NOT NULL CHECK(json_valid(outstanding_work) AND json_type(outstanding_work)='array'),
 FOREIGN KEY(encounter_id,patient_id) REFERENCES encounters(encounter_id,patient_id)
);
INSERT INTO handover_drafts_v20 SELECT * FROM handover_drafts;
DROP TABLE handover_drafts;
ALTER TABLE handover_drafts_v20 RENAME TO handover_drafts;
CREATE INDEX encounter_handover_drafts ON handover_drafts(encounter_id,captured_at);
UPDATE handovers SET source_draft_id=l.source_draft_id
 FROM saved_draft_links l WHERE handovers.handover_id=l.handover_id;
DROP TABLE saved_draft_links;
CREATE TABLE handover_alert_refs (
 handover_id TEXT NOT NULL REFERENCES handovers(handover_id),
 alert_id TEXT NOT NULL REFERENCES alerts(alert_id),
 captured_revision INTEGER NOT NULL CHECK(captured_revision>=0),
 purpose TEXT NOT NULL CHECK(purpose IN ('context','requires_review')),
 legacy_task_id TEXT UNIQUE REFERENCES handover_tasks(task_id),
 PRIMARY KEY(handover_id,alert_id)
);
CREATE INDEX handover_alert_refs_by_alert ON handover_alert_refs(alert_id);
CREATE TRIGGER validate_handover_alert_ref BEFORE INSERT ON handover_alert_refs
 WHEN NOT EXISTS (
  SELECT 1 FROM handovers h JOIN alerts a ON a.alert_id=NEW.alert_id
  JOIN workflow_events e ON e.event_id=a.event_id AND e.patient_id=h.patient_id AND e.encounter_id=h.encounter_id
  WHERE h.handover_id=NEW.handover_id AND (NEW.legacy_task_id IS NULL OR EXISTS (
   SELECT 1 FROM handover_tasks t WHERE t.task_id=NEW.legacy_task_id AND t.handover_id=h.handover_id
  ))
 )
 BEGIN SELECT RAISE(ABORT,'Handover reference must match the captured visit and task'); END;
PRAGMA user_version=20;
