ALTER TABLE alerts ADD COLUMN current_observation_id TEXT REFERENCES observation_batches(event_id);
ALTER TABLE appointment_review_links ADD COLUMN acknowledged_observation_id TEXT REFERENCES observation_batches(event_id);

UPDATE alerts SET current_observation_id=(
 SELECT b.event_id FROM risk_predictions p
 JOIN workflow_events v ON v.event_id=p.event_id
 JOIN observation_batches b ON b.event_id=v.causation_id
 WHERE p.prediction_id=alerts.prediction_id
) WHERE forecast_prediction_id IS NULL AND prediction_id IS NOT NULL;

CREATE INDEX observation_batch_sequence ON workflow_events(encounter_id,patient_id,sequence)
 WHERE event_type='observations.submitted';
CREATE INDEX alert_current_observation ON alerts(current_observation_id) WHERE current_observation_id IS NOT NULL;

PRAGMA user_version=18;
