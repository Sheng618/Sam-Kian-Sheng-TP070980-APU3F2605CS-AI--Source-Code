import { useRef, useState, type KeyboardEvent } from 'react';
import { forecastThreshold } from './forecastPresentation';
import { ForecastInputs, PageControls, UrgencyInputs } from './ModelInputs';
import { ForecastResult, PredictionPicker, UrgencyResult } from './ModelPrediction';
import { forecastValue, modelTime, savedThreshold, SPLINE_VERSION, type PredictionOption } from './modelRecords';
import { Panel } from './UI';
import type { Row } from './types';

const FORECAST_PAGE = 24;
const URGENCY_PAGE = 6;
const SCORE_TICKS = [1, 0.75, 0.5, 0.25, 0];
const PLOT_TOP = 5;
const PLOT_HEIGHT = 77;
const UNAVAILABLE_Y = 94;

function movePoint(event: KeyboardEvent<HTMLDivElement>) {
  if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
  const buttons = [...event.currentTarget.querySelectorAll('button')];
  const current = buttons.findIndex(button => button === event.target);
  if (current < 0) return;
  event.preventDefault();
  buttons[current + (event.key === 'ArrowLeft' ? -1 : 1)]?.focus();
}

function ForecastChart({ rows, options, selected, onSelect }: {
  rows: Row[]; options: PredictionOption[]; selected: string; onSelect: (id: string) => void;
}) {
  const points = [...rows].reverse().map((row, index) => {
    const spline = row.model_version === SPLINE_VERSION;
    const saved = forecastValue(row);
    const option = options[rows.length - 1 - index];
    return {
      ...option,
      x: rows.length === 1 ? 50 : 2 + index * 96 / (rows.length - 1),
      score: spline ? saved : null,
      threshold: spline && saved !== null ? savedThreshold(row) : null,
      status: !spline && saved !== null ? `${option.status} · other model` : option.status,
    };
  });
  if (!points.length) return <p className="empty">No saved forecast records for this visit.</p>;

  const y = (score: number) => PLOT_TOP + (1 - score) * PLOT_HEIGHT;
  const path = points.map(({ score, x }, index) => {
    if (score === null) return '';
    const connected = index > 0 && points[index - 1].score !== null;
    return `${connected ? 'L' : 'M'} ${x} ${y(score)}`;
  }).join(' ');
  const thresholdPath = points.map(({ threshold, x }, index) => {
    if (threshold === null) return '';
    const start = index > 0 && points[index - 1].threshold === threshold ? points[index - 1].x : x - 0.8;
    return `M ${start} ${y(threshold)} H ${x + 0.8}`;
  }).join(' ');
  const focusId = points.some(point => point.id === selected) ? selected : points.at(-1)?.id;
  return <>
    <div className="models-chart-legend"><span><i />Spline V6 score</span><span><i />Saved threshold</span><span><i />Unavailable or other model</span></div>
    <div className="models-chart-scroll"><div className="models-chart" style={{ minWidth: 52 + points.length * 23 }}>
      <div className="models-chart-axis" aria-hidden="true">
        {SCORE_TICKS.map(score => <span key={score} style={{ top: `${y(score)}%` }}>{score * 100}%</span>)}
      </div>
      <div className="models-chart-plot" role="group" aria-label="Spline V6 chart points. Use arrow keys to browse and Enter to inspect."
        onKeyDown={movePoint}>
        <svg aria-hidden="true" viewBox="0 0 100 100" preserveAspectRatio="none">
          {SCORE_TICKS.map(score => <line className="models-chart-grid" key={score} x1="0" x2="100" y1={y(score)} y2={y(score)} />)}
          <line className="models-chart-grid" x1="0" x2="100" y1={UNAVAILABLE_Y} y2={UNAVAILABLE_Y} />
          <path className="models-chart-score" d={path} />
          <path className="models-chart-threshold" d={thresholdPath} />
        </svg>
        {points.map(point => {
          const label = `${point.result} · ${point.time} · ${point.status}${point.threshold === null ? '' : ` · ${forecastThreshold(point.threshold)} saved threshold`}`;
          return <button key={point.id} type="button" className="models-chart-point" data-score={point.score !== null}
            style={{ left: `${point.x}%`, top: `${point.score === null ? UNAVAILABLE_Y : y(point.score)}%` }}
            aria-label={label} title={label} aria-pressed={selected === point.id} tabIndex={point.id === focusId ? 0 : -1}
            onClick={() => onSelect(point.id)} />;
        })}
      </div>
    </div></div>
    <p className="models-chart-dates small muted"><span>{modelTime(rows.at(-1)?.prediction_as_of)}</span>
      {rows.length > 1 && <span>{modelTime(rows[0].prediction_as_of)}</span>}</p>
    <p className="small muted">Records are spaced evenly in time order. A score line breaks wherever a Spline V6 score is unavailable.</p>
  </>;
}

export function ModelPredictionHistory({ predictions, forecasts, predictionOptions, forecastOptions, prediction, forecast,
  observations, encounters, advisory, review, urgencySource, onPrediction, onForecast, kind, setKind }: {
  predictions: Row[]; forecasts: Row[]; predictionOptions: PredictionOption[]; forecastOptions: PredictionOption[];
  prediction?: Row; forecast?: Row; observations: Row[]; encounters: Row[]; advisory?: Row; review?: Row; urgencySource?: string;
  onPrediction: (id: string) => void; onForecast: (id: string) => void;
  kind: 'urgency' | 'forecast'; setKind: (kind: 'urgency' | 'forecast') => void;
}) {
  const inspectorTitle = useRef<HTMLSpanElement>(null);
  const [forecastPage, setForecastPage] = useState(() => Math.floor(Math.max(0,
    forecastOptions.findIndex(option => option.id === forecast?.forecast_prediction_id)) / FORECAST_PAGE));
  const [urgencyPage, setUrgencyPage] = useState(() => Math.floor(Math.max(0,
    predictionOptions.findIndex(option => option.id === prediction?.prediction_id)) / URGENCY_PAGE));
  const currentForecastPage = Math.min(forecastPage, Math.max(0, Math.ceil(forecasts.length / FORECAST_PAGE) - 1));
  const currentUrgencyPage = Math.min(urgencyPage, Math.max(0, Math.ceil(predictions.length / URGENCY_PAGE) - 1));
  const forecastStart = currentForecastPage * FORECAST_PAGE;
  const urgencyStart = currentUrgencyPage * URGENCY_PAGE;
  const selectedForecast = forecastOptions.find(option => option.id === forecast?.forecast_prediction_id);
  const selectedUrgency = predictionOptions.find(option => option.id === prediction?.prediction_id);
  const inspecting = kind === 'forecast' ? selectedForecast : selectedUrgency;

  function inspect(onSelect: (id: string) => void, id: string) {
    onSelect(id);
    const title = inspectorTitle.current;
    if (!title) return;
    const { top } = title.getBoundingClientRect();
    if (top >= 0 && top < window.innerHeight - 200) return;
    title.focus({ preventScroll: true });
    title.scrollIntoView?.({ block: 'start' });
  }

  return <div className="models-history-layout">
    <div>
      <Panel title="Spline V6 forecast score history">
        <ForecastChart rows={forecasts.slice(forecastStart, forecastStart + FORECAST_PAGE)}
          options={forecastOptions.slice(forecastStart, forecastStart + FORECAST_PAGE)}
          selected={kind === 'forecast' ? forecast?.forecast_prediction_id ?? '' : ''} onSelect={id => inspect(onForecast, id)} />
        {forecasts.length > FORECAST_PAGE && <PageControls name="Forecast history pages" page={currentForecastPage} size={FORECAST_PAGE}
          count={forecasts.length} onPage={setForecastPage} labels={['Newer', 'Older']} />}
      </Panel>
      <Panel title="Urgency classification timeline">
        {predictionOptions.length ? <ol className="models-urgency-timeline">{predictionOptions.slice(urgencyStart, urgencyStart + URGENCY_PAGE).map(option =>
          <li key={option.id}><button type="button" aria-pressed={kind === 'urgency' && option.id === prediction?.prediction_id}
            onClick={() => inspect(onPrediction, option.id)}>
            <span className={`models-urgency-label models-urgency-${option.tone}`}>{option.result}</span>
            <span>{option.time}{option === predictionOptions[0] && ' · Latest'}<small>{option.status}</small></span>
          </button></li>)}</ol> : <p className="empty">No saved urgency assessments for this visit.</p>}
        {predictions.length > URGENCY_PAGE && <PageControls name="Urgency history pages" page={currentUrgencyPage} size={URGENCY_PAGE}
          count={predictions.length} onPage={setUrgencyPage} labels={['Newer', 'Older']} />}
      </Panel>
    </div>
    <Panel title={<span className="models-inspector-title" ref={inspectorTitle} tabIndex={-1}>Inspect prediction</span>} className="models-history-inspector">
      <div className="tabs models-input-modes" role="group" aria-label="Prediction to inspect">
        <button type="button" className={kind === 'forecast' ? 'active' : ''} aria-pressed={kind === 'forecast'} onClick={() => setKind('forecast')}>Future forecast</button>
        <button type="button" className={kind === 'urgency' ? 'active' : ''} aria-pressed={kind === 'urgency'} onClick={() => setKind('urgency')}>Current urgency</button>
      </div>
      {kind === 'forecast' ? <PredictionPicker key="forecast" label="Future forecast record" options={forecastOptions}
        selected={selectedForecast?.id ?? ''} onSelect={id => {
          onForecast(id);
          setForecastPage(Math.floor(forecastOptions.findIndex(option => option.id === id) / FORECAST_PAGE));
        }} /> : <PredictionPicker key="urgency" label="Current urgency record" options={predictionOptions}
          selected={selectedUrgency?.id ?? ''} onSelect={id => {
            onPrediction(id);
            setUrgencyPage(Math.floor(predictionOptions.findIndex(option => option.id === id) / URGENCY_PAGE));
          }} />}
      {inspecting && <p className="models-visually-hidden" role="status">Inspecting {inspecting.result}, {inspecting.time}, {inspecting.status}</p>}
      {kind === 'forecast' && forecast && <>
        <ForecastResult forecast={forecast} encounters={encounters} review={review} />
        <details className="evidence" key={forecast.forecast_prediction_id}><summary>Selected forecast inputs</summary>
          <ForecastInputs forecast={forecast} observations={observations} />
        </details>
      </>}
      {kind === 'urgency' && prediction && <>
        <UrgencyResult prediction={prediction} advisory={advisory} />
        <details className="evidence" key={prediction.prediction_id}><summary>Selected urgency inputs</summary>
          <UrgencyInputs prediction={prediction} observations={observations} sourceBatch={urgencySource} />
        </details>
      </>}
    </Panel>
  </div>;
}
