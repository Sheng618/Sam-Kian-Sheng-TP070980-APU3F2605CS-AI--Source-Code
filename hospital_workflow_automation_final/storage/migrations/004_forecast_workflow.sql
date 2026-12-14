CREATE TABLE forecast_predictions (
 forecast_prediction_id TEXT PRIMARY KEY,
 event_id TEXT NOT NULL UNIQUE REFERENCES workflow_events(event_id),
 source_event_id TEXT NOT NULL REFERENCES observation_batches(event_id),
 prediction_status TEXT NOT NULL CHECK(prediction_status IN
 ('ready','insufficient_history','insufficient_data','invalid_input','out_of_scope','not_at_risk','error')),
 probability REAL CHECK(probability IS NULL OR (probability>=0 AND probability<=1)),
 threshold REAL NOT NULL CHECK(threshold>0 AND threshold<1),
 horizon_minutes INTEGER NOT NULL CHECK(horizon_minutes=30),
 lookback_minutes INTEGER NOT NULL CHECK(lookback_minutes=30),
 prediction_as_of TEXT NOT NULL, evaluated_at TEXT NOT NULL,
 model_version TEXT, feature_version TEXT NOT NULL, endpoint_version TEXT NOT NULL,
 evidence TEXT NOT NULL CHECK(json_valid(evidence)), created_at TEXT NOT NULL,
 CHECK((prediction_status='ready' AND probability IS NOT NULL AND model_version IS NOT NULL)
   OR (prediction_status!='ready' AND probability IS NULL))
);
ALTER TABLE alerts ADD COLUMN forecast_prediction_id TEXT REFERENCES forecast_predictions(forecast_prediction_id);
CREATE INDEX forecast_source ON forecast_predictions(source_event_id);
PRAGMA user_version = 4;
