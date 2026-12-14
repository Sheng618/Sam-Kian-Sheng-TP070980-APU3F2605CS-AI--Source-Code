import { decode, localTime } from './api';
import { forecastScore, forecastStatus } from './forecastPresentation';
import { URGENCIES } from './observationReadings';
import type { Row } from './types';

export const SPLINE_VERSION = 'forecast_spline_validation_v6:f0_spline_lr';

export function savedObject(value: unknown): Row {
  const parsed = decode(value);
  return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {};
}

export function savedTime(value: unknown) {
  const time = typeof value === 'string' ? Date.parse(value) : NaN;
  return Number.isFinite(time) ? time : -Infinity;
}

export function modelTime(value: unknown) {
  return savedTime(value) === -Infinity ? 'Time unavailable' : `${localTime(value)} MYT`;
}

export function urgencyTime(row: Row): string {
  const evaluated = savedObject(row.explanation).evaluated_at;
  return savedTime(evaluated) === -Infinity ? row.created_at : evaluated;
}

export function forecastValue(row: Row): number | null {
  return row.prediction_status === 'ready' && typeof row.probability === 'number' &&
    row.probability >= 0 && row.probability <= 1 ? row.probability : null;
}

export function savedThreshold(row: Row): number | null {
  return typeof row.threshold === 'number' && row.threshold > 0 && row.threshold < 1 ? row.threshold : null;
}

export function urgencyStatus(row: Row) {
  const status = savedObject(row.explanation).prediction_status ?? row.status;
  switch (status) {
    case 'available':
    case 'ready': return 'Assessment available';
    case 'insufficient_data': return 'Incomplete readings';
    case 'invalid_input': return 'Invalid readings';
    case 'out_of_scope': return 'Outside simulation scope';
    case 'error': return 'Model unavailable';
    default: return status && status !== 'unavailable' ? String(status).replaceAll('_', ' ') : 'Assessment unavailable';
  }
}

export function savedForecastStatus(row: Row) {
  const score = forecastValue(row);
  const threshold = savedThreshold(row);
  if (score === null) return row.prediction_status && row.prediction_status !== 'ready'
    ? forecastStatus(row.prediction_status) : 'Forecast unavailable';
  if (threshold === null) return 'Eligible · threshold unavailable';
  return score >= threshold ? 'Reached review threshold' : 'Below review threshold';
}

export function forecastModel(row: Row) {
  if (row.model_version === SPLINE_VERSION) return 'Spline V6';
  if (row.model_version?.startsWith('forecast_v1:')) return 'Legacy logistic regression';
  return row.model_version || 'Model version unavailable';
}

export function sameVisit(a: Row, b: Row) {
  return a.encounter_id === b.encounter_id && a.patient_id === b.patient_id;
}

export function urgencySourceBatch(prediction: Row, events: Row[]) {
  if (prediction.source_batch_id !== undefined) return prediction.source_batch_id;
  // Older snapshots have the saved event lineage but no explicit batch projection.
  if (!prediction.event_id || !prediction.correlation_id) return undefined;
  const assessed = events.find(event => event.event_id === prediction.event_id && event.event_type === 'vitals.assessed' &&
    event.correlation_id === prediction.correlation_id && sameVisit(event, prediction));
  if (!assessed?.causation_id) return undefined;
  return events.find(event => event.event_id === assessed.causation_id && event.event_type === 'observations.submitted' &&
    event.correlation_id === assessed.correlation_id && sameVisit(event, prediction))?.event_id;
}

export type PredictionOption = { id: string; result: string; time: string; status: string; tone: string };

export function urgencyOption(row: Row): PredictionOption {
  return {
    id: row.prediction_id,
    result: URGENCIES.get(row.urgency) ?? 'Unavailable',
    time: modelTime(urgencyTime(row)),
    status: urgencyStatus(row),
    tone: URGENCIES.has(row.urgency) ? row.urgency : 'unavailable',
  };
}

export function forecastOption(row: Row): PredictionOption {
  const score = forecastValue(row);
  const threshold = savedThreshold(row);
  return {
    id: row.forecast_prediction_id,
    result: forecastScore(score),
    time: modelTime(row.prediction_as_of),
    status: savedForecastStatus(row),
    tone: score === null ? row.prediction_status : threshold !== null && score >= threshold ? 'threshold' : 'ready',
  };
}
