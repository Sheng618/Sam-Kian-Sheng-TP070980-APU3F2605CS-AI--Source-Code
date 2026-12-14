import { localTime } from './api';
import type { Row } from './types';

export function latestForecastRequests(requests: Row[], forecasts: Row[]): Row[] {
  const seen = new Set<string>();
  return requests.filter(request => {
    const key = JSON.stringify([request.patient_id, request.encounter_id]);
    if (seen.has(key)) return false;
    seen.add(key);
    if (!['pending', 'processing', 'failed'].includes(request.processing_status)) return false;
    return !forecasts.some(forecast => {
      if (forecast.patient_id !== request.patient_id || forecast.encounter_id !== request.encounter_id) return false;
      const newerSource = typeof forecast.source_sequence === 'number' && typeof request.source_sequence === 'number'
        ? forecast.source_sequence > request.source_sequence
        : Date.parse(forecast.prediction_as_of) > Date.parse(request.prediction_as_of);
      return forecast.event_id === request.event_id || newerSource;
    });
  });
}

export function ForecastRequestNotice({ request, onInspect, showEncounter = true }: {
  request: Row; onInspect?: () => void; showEncounter?: boolean;
}) {
  const failed = request.processing_status === 'failed';
  return <section className="notice forecast-request-status" role="status" aria-label="Forecast processing">
    <strong>{failed ? 'Forecast processing failed.' : 'Forecast awaiting processing.'}</strong>
    <p>{showEncounter && `${request.encounter_id} · `}Observations as of {localTime(request.prediction_as_of)} MYT. Current urgency assessment saved.</p>
    <p>Earlier forecast scores apply to their recorded observation batches.</p>
    {failed && (onInspect
      ? <button type="button" className="button secondary" onClick={onInspect}>Inspect failed forecast task</button>
      : <p>An administrator can inspect the failed forecast task.</p>)}
  </section>;
}
