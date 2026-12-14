import { useId, useMemo, useRef, useState } from 'react';
import { Activity, BrainCircuit } from 'lucide-react';
import { ForecastWorkerStatus } from './ForecastWorkerStatus';
import { ForecastRequestNotice, latestForecastRequests } from './ForecastRequestNotice';
import { ModelEvaluation } from './ModelEvaluation';
import { ModelInputs } from './ModelInputs';
import { ForecastResult, PredictionPicker, UrgencyResult } from './ModelPrediction';
import { ModelPredictionHistory } from './ModelPredictionHistory';
import { forecastOption, sameVisit, savedTime, urgencyOption, urgencySourceBatch, urgencyTime } from './modelRecords';
import { Panel } from './UI';
import type { Row, WorkerStatusSnapshot } from './types';
import './models.css';

const TABS = [
  { id: 'inference', label: 'Patient Inference' },
  { id: 'history', label: 'Prediction History' },
  { id: 'evaluation', label: 'Model Evaluation' },
] as const;
type Tab = typeof TABS[number]['id'];
type SavedState = Record<string, Row[]>;

function WorkflowExplanation() {
  return <Panel className="models-disclosure-panel"><details>
    <summary>How the ML process works</summary>
    <ol className="models-workflow">
      <li><strong>Save and validate observations</strong><p>Submission records the readings and queues work. The worker validates scope, completeness and freshness.</p></li>
      <li><strong>Classify current urgency</strong><p>Random Forest applies saved preprocessing to the current input. The reference rule scores readings separately. The Coordinator uses the higher priority when both results are available.</p></li>
      <li><strong>Forecast separately</strong><p>The forecast runs as a separate worker task when the workflow requests it. Spline V6 uses readings available at the prediction time to form temporal features. Current urgency can be saved while the forecast is pending or unavailable.</p></li>
      <li><strong>Route for staff review</strong><p>The Coordinator applies routing rules to saved results. A forecast score that reaches its threshold can be routed for review. Staff record their own decision.</p></li>
    </ol>
    <p className="small muted">This sequence explains the workflow. The page reads saved results and worker status.</p>
  </details></Panel>;
}

function PatientModels({ state, encounterId, tab, tabId }: {
  state: SavedState; encounterId: string; tab: Tab; tabId: string;
}) {
  const [predictionId, setPredictionId] = useState('');
  const [forecastId, setForecastId] = useState('');
  const [historyKind, setHistoryKind] = useState<'forecast' | 'urgency' | null>(null);
  const encounters = state.encounters ?? [];
  const patientId = encounters.find(row => row.encounter_id === encounterId)?.patient_id;
  const inVisit = (row: Row) => row.encounter_id === encounterId && (!patientId || row.patient_id === patientId);
  const predictions = useMemo(() => (state.predictions ?? []).filter(inVisit)
    .sort((a, b) => savedTime(urgencyTime(b)) - savedTime(urgencyTime(a))), [state.predictions, encounterId, patientId]);
  const forecasts = useMemo(() => (state.forecasts ?? []).filter(inVisit)
    .sort((a, b) => savedTime(b.prediction_as_of) - savedTime(a.prediction_as_of)), [state.forecasts, encounterId, patientId]);
  const observations = useMemo(() => (state.observations ?? []).filter(inVisit), [state.observations, encounterId, patientId]);
  const predictionOptions = useMemo(() => predictions.map(urgencyOption), [predictions]);
  const forecastOptions = useMemo(() => forecasts.map(forecastOption), [forecasts]);
  const prediction = predictions.find(row => row.prediction_id === predictionId) ?? predictions[0];
  const forecast = forecasts.find(row => row.forecast_prediction_id === forecastId) ?? forecasts[0];
  const alerts = state.alerts ?? [];
  const events = state.events ?? [];
  const urgencySource = prediction && urgencySourceBatch(prediction, events);
  const linkedUrgency = prediction && alerts.find(alert => alert.prediction_id === prediction.prediction_id && sameVisit(alert, prediction));
  const routedEvent = prediction?.event_id && !linkedUrgency && events.find(event => event.event_type === 'risk.assessed' &&
    event.causation_id === prediction.event_id && sameVisit(event, prediction));
  const advisory = linkedUrgency || (prediction && routedEvent ? alerts.find(alert => alert.event_id === routedEvent.event_id && sameVisit(alert, prediction)) : undefined);
  const review = forecast && alerts.find(alert => alert.forecast_prediction_id === forecast.forecast_prediction_id && sameVisit(alert, forecast));
  const requests = latestForecastRequests((state.forecast_requests ?? []).filter(inVisit), forecasts);

  function selectPrediction(id: string) { setPredictionId(id); setHistoryKind('urgency'); }
  function selectForecast(id: string) { setForecastId(id); setHistoryKind('forecast'); }

  return <>
    <div id={`${tabId}-panel-inference`} role="tabpanel" aria-labelledby={`${tabId}-inference`} hidden={tab !== 'inference'}>
      <div className="grid-2 models-card-grid">
        <Panel title="Current urgency" className="models-prediction-card">
          <PredictionPicker label="Current urgency record" options={predictionOptions} selected={prediction?.prediction_id ?? ''} onSelect={selectPrediction} />
          {prediction ? <UrgencyResult prediction={prediction} advisory={advisory} />
            : <p className="empty">No urgency assessment has been saved for this visit.</p>}
        </Panel>
        <Panel title="Future deterioration forecast" className="models-prediction-card">
          {requests.map(request => <ForecastRequestNotice key={request.event_id} request={request} showEncounter={false} />)}
          <PredictionPicker label="Future forecast record" options={forecastOptions} selected={forecast?.forecast_prediction_id ?? ''} onSelect={selectForecast} />
          {forecast ? <ForecastResult forecast={forecast} encounters={encounters} review={review} />
            : <p className="empty">No forecast has been saved for this visit. Forecasting requires eligible observation history.</p>}
        </Panel>
      </div>
      <ModelInputs observations={observations} prediction={prediction} forecast={forecast} urgencySource={urgencySource} />
      <WorkflowExplanation />
    </div>
    <div id={`${tabId}-panel-history`} role="tabpanel" aria-labelledby={`${tabId}-history`} hidden={tab !== 'history'}>
      {tab === 'history' && <ModelPredictionHistory predictions={predictions} forecasts={forecasts} predictionOptions={predictionOptions}
        forecastOptions={forecastOptions} prediction={prediction} forecast={forecast} observations={observations} encounters={encounters}
        advisory={advisory} review={review} urgencySource={urgencySource} onPrediction={selectPrediction} onForecast={selectForecast}
        kind={historyKind ?? (forecast || !prediction ? 'forecast' : 'urgency')} setKind={setHistoryKind} />}
    </div>
  </>;
}

export function Models({ state, encounterId, sessionKey, workerStatus }: {
  state: SavedState; encounterId: string; sessionKey?: string; workerStatus?: WorkerStatusSnapshot;
}) {
  const [tab, setTab] = useState<Tab>('inference');
  const tabId = useId();
  const buttons = useRef<(HTMLButtonElement | null)[]>([]);
  const splineActive = workerStatus?.state === 'running' && workerStatus.profile === 'spline-v6';

  return <div className="models-page">
    <div className="page-intro"><h1>ML process</h1><p>Synthetic data · Advisory results</p></div>
    <div className="grid-2 models-active-models" aria-label="Runtime models">
      <div><BrainCircuit aria-hidden="true" size={20} /><p><strong>Random Forest</strong><span>Current urgency classifier</span></p></div>
      <div><Activity aria-hidden="true" size={20} /><p><strong>Spline V6</strong><span>{splineActive ? 'Active' : 'Default'} deterioration forecast</span></p></div>
    </div>
    {workerStatus && <ForecastWorkerStatus status={workerStatus} />}
    <div className="tabs models-tabs" role="tablist" aria-label="ML process views">
      {TABS.map(({ id, label }, index) => <button type="button" role="tab" key={id} id={`${tabId}-${id}`}
        aria-selected={tab === id} tabIndex={tab === id ? 0 : -1} aria-controls={`${tabId}-panel-${id}`}
        ref={element => { buttons.current[index] = element; }} className={tab === id ? 'active' : ''} onClick={() => setTab(id)}
        onKeyDown={event => {
          const next = event.key === 'ArrowRight' ? (index + 1) % TABS.length
            : event.key === 'ArrowLeft' ? (index + TABS.length - 1) % TABS.length
              : event.key === 'Home' ? 0 : event.key === 'End' ? TABS.length - 1 : -1;
          if (next < 0) return;
          event.preventDefault();
          setTab(TABS[next].id);
          buttons.current[next]?.focus();
        }}>{label}</button>)}
    </div>
    {encounterId ? <PatientModels key={JSON.stringify([sessionKey, encounterId])} state={state} encounterId={encounterId} tab={tab} tabId={tabId} />
      : TABS.filter(view => view.id !== 'evaluation').map(view => <div key={view.id} id={`${tabId}-panel-${view.id}`} role="tabpanel"
        aria-labelledby={`${tabId}-${view.id}`} hidden={tab !== view.id}>
        {tab === view.id && <Panel><p className="empty">Select a patient visit above to view its saved predictions and observations.</p></Panel>}
        {tab === 'inference' && view.id === 'inference' && <WorkflowExplanation />}
      </div>)}
    <div id={`${tabId}-panel-evaluation`} role="tabpanel" aria-labelledby={`${tabId}-evaluation`} hidden={tab !== 'evaluation'}>
      {tab === 'evaluation' && <ModelEvaluation sessionKey={sessionKey} />}
    </div>
  </div>;
}
