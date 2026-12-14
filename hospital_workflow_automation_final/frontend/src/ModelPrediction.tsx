import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react';
import { ChevronDown } from 'lucide-react';
import { decode } from './api';
import { forecastScore, forecastSimulationTime, forecastThreshold, forecastWindowEnd, useForecastWindowEnded } from './forecastPresentation';
import { forecastModel, forecastValue, modelTime, savedForecastStatus, savedObject, savedThreshold, urgencyOption, type PredictionOption } from './modelRecords';
import { URGENCIES } from './observationReadings';
import { Evidence, Status } from './UI';
import type { Row } from './types';

const OPTION_LIMIT = 20;

export function PredictionPicker({ label, options, selected, onSelect }: {
  label: string; options: PredictionOption[]; selected: string; onSelect: (id: string) => void;
}) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [limit, setLimit] = useState(OPTION_LIMIT);
  const [active, setActive] = useState('');
  const latest = options[0]?.id;
  const option = options.find(record => record.id === selected);
  const terms = query.trim().toLowerCase().split(/\s+/);
  const matches = open ? options.filter(record => {
    const text = `${record.result} ${record.time} ${record.status} ${record.id === latest ? 'latest' : ''}`.toLowerCase();
    return terms.every(term => text.includes(term));
  }) : [];
  const visible = matches.slice(0, limit);
  const activeIndex = visible.findIndex(record => record.id === active);
  const activeOption = activeIndex < 0 ? undefined : `${id}-option-${activeIndex}`;

  useEffect(() => { if (open) search.current?.focus(); }, [open]);
  useEffect(() => {
    if (activeOption) document.getElementById(activeOption)?.scrollIntoView?.({ block: 'nearest' });
  }, [activeOption]);

  function close() {
    setOpen(false);
    trigger.current?.focus();
  }

  function choose(record: PredictionOption) {
    onSelect(record.id);
    close();
  }

  function move(event: KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing) return;
    if (event.key === 'Enter' && activeIndex >= 0) {
      event.preventDefault();
      choose(visible[activeIndex]);
    }
    if (!visible.length || (event.key !== 'ArrowDown' && event.key !== 'ArrowUp')) return;
    event.preventDefault();
    const next = event.key === 'ArrowDown' ? Math.min(activeIndex + 1, visible.length - 1)
      : activeIndex < 0 ? visible.length - 1 : Math.max(0, activeIndex - 1);
    setActive(visible[next].id);
  }

  return <div className="models-picker" onBlur={event => {
    if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
  }} onKeyDown={event => {
    if (open && event.key === 'Escape' && !event.nativeEvent.isComposing) {
      event.preventDefault();
      close();
    }
  }}>
    <span className="models-picker-label" id={`${id}-label`}>{label}</span>
    <button ref={trigger} type="button" className="visit-picker-trigger models-picker-trigger" disabled={!option}
      aria-labelledby={`${id}-label ${id}-value`} aria-expanded={open} aria-controls={open ? `${id}-panel` : undefined}
      onClick={() => {
        if (open) { close(); return; }
        setQuery(''); setLimit(OPTION_LIMIT); setActive(''); setOpen(true);
      }}>
      <span id={`${id}-value`}>{option ? `${option.result} · ${option.time}` : 'No saved records'}{option &&
        <small>{option.id === latest && 'Latest · '}{option.status}</small>}</span>
      <ChevronDown size={16} aria-hidden="true" />
    </button>
    {open && <div id={`${id}-panel`} className="visit-picker-panel">
      <input ref={search} role="combobox" type="text" aria-label={`Search ${label.toLowerCase()}s`}
        aria-expanded="true" aria-autocomplete="list" aria-controls={`${id}-results`} aria-activedescendant={activeOption}
        autoComplete="off" placeholder="Search result, date or status" value={query} onKeyDown={move}
        onChange={event => { setQuery(event.target.value); setLimit(OPTION_LIMIT); setActive(''); }} />
      <div className="visit-picker-results" role="listbox" id={`${id}-results`} aria-label={`${label}s`}>
        {visible.map((record, index) => <div className="models-picker-option" role="option" key={record.id}
          id={`${id}-option-${index}`} aria-selected={record.id === selected} data-active={record.id === active}
          onMouseDown={event => event.preventDefault()} onClick={() => choose(record)}>
          <span><strong>{record.result}</strong><small>{record.time}</small></span>
          <span>{record.id === latest && <strong>Latest</strong>}<small>{record.status}</small></span>
        </div>)}
      </div>
      {!matches.length && <p className="visit-picker-message" role="status">No matching records.</p>}
      {matches.length > limit && <button type="button" className="text-button" onClick={() => {
        setActive(matches[limit].id); setLimit(limit + OPTION_LIMIT); search.current?.focus();
      }}>Show more records</button>}
    </div>}
  </div>;
}

export function UrgencyResult({ prediction, advisory }: { prediction: Row; advisory?: Row }) {
  const explanation = savedObject(prediction.explanation);
  const reference = savedObject(explanation.reference_rule_explanation);
  const result = urgencyOption(prediction);
  const scoreRows = Object.entries(savedObject(prediction.probabilities ?? explanation.probabilities));
  return <>
    <div className="models-result-heading">
      <span className={`models-result-value models-urgency-${result.tone}`}>
        {result.tone === 'unavailable' ? 'Assessment unavailable' : result.result}
      </span>
      {result.status !== 'Assessment unavailable' && <span className="small muted">{result.status}</span>}
    </div>
    <dl className="models-metrics">
      <div><dt>Reference-rule urgency</dt><dd>{URGENCIES.get(reference.urgency_label) ?? 'Unavailable'}
        {typeof reference.reference_total === 'number' && <small>Score {reference.reference_total}</small>}</dd></div>
      <div><dt>Coordinator advisory priority</dt><dd>{advisory
        ? URGENCIES.get(advisory.urgency) ?? (advisory.kind === 'review' ? 'Assessment review' : 'Unavailable')
        : 'No linked advisory'}</dd></div>
    </dl>
    {reference.observed_trigger && !reference.urgency_label && <p className="small muted">The reference rule recorded a warning despite incomplete evidence.</p>}
    {result.tone === 'unavailable' && explanation.reason && <p>{explanation.reason}</p>}
    <details className="evidence"><summary>Urgency evidence and model scores</summary>
      <p className="small muted">Model version {prediction.model_version || 'unavailable'}</p>
      {scoreRows.length > 0 && <dl className="models-metrics">{scoreRows.map(([name, value]) => <div key={name}>
        <dt>{URGENCIES.get(name) ?? name}</dt><dd>{typeof value === 'number' ? forecastScore(value) : 'Unavailable'}</dd>
      </div>)}</dl>}
      <Evidence value={reference} title="Reference-rule and validation details" />
      <Evidence value={{ ...prediction, explanation, probabilities: decode(prediction.probabilities) }} title="Full saved prediction record" />
    </details>
  </>;
}

const FORECAST_REASONS: Record<string, string> = {
  no_as_of_observations: 'No readings were available at the prediction time.',
  need_four_timepoints_spanning_15_minutes: 'Four distinct time points spanning at least 15 minutes are required for each reading type.',
  history_gap_exceeds_10_minutes: 'The available history contains a gap longer than ten minutes.',
  current_snapshot_not_ready: 'The latest readings were incomplete, invalid, stale or outside simulation scope.',
  current_snapshot_older_than_5_minutes: 'The latest reading set was more than five minutes old.',
  current_measurement_older_than_5_minutes: 'At least one current reading was more than five minutes old.',
  already_high_or_critical: 'Reference-rule urgency was already High or Critical at prediction time.',
  prior_high_or_critical_in_supplied_history: 'An earlier High or Critical reference state had already been recorded.',
  prior_high_or_critical_in_simulation: 'The simulation had already observed its first High or Critical reference state.',
  conflicting_latest_snapshots: 'The latest recorded reading sets conflict.',
  conflicting_measurements_at_same_time: 'Conflicting readings share the same measurement time.',
};

function noForecastReason(forecast: Row, evidence: Row) {
  if (FORECAST_REASONS[evidence.reason]) return FORECAST_REASONS[evidence.reason];
  switch (forecast.prediction_status) {
    case 'insufficient_history': return 'There were too few usable readings in the saved history.';
    case 'not_at_risk': return 'The forecast applies to a first High or Critical reference state.';
    case 'out_of_scope': return 'The saved readings were outside the supported simulation population or settings.';
    case 'invalid_input': return 'The saved readings or their timestamps could not be used.';
    case 'insufficient_data': return 'There were not enough usable current readings within the processing window.';
    default: return 'The saved record contains no usable forecast score.';
  }
}

export function ForecastResult({ forecast, encounters, review }: { forecast: Row; encounters: Row[]; review?: Row }) {
  const score = forecastValue(forecast);
  const threshold = savedThreshold(forecast);
  const reached = score !== null && threshold !== null && score >= threshold;
  const evidence = savedObject(forecast.evidence);
  const end = forecastWindowEnd(forecast.prediction_as_of, forecast.horizon_minutes);
  const ended = useForecastWindowEnded(end, forecastSimulationTime(encounters, forecast));
  return <>
    <div className="models-result-heading">
      <span className="models-result-value">{forecastScore(score)}</span>
      <span className="small muted">{score === null
        ? savedForecastStatus(forecast) : 'Eligible at prediction time'}</span>
    </div>
    <dl className="models-metrics">
      <div><dt>{score === null ? 'Saved record threshold' : 'Saved review threshold'}</dt><dd>{threshold === null ? 'Unavailable' : forecastThreshold(threshold)}</dd></div>
      <div><dt>Prediction horizon</dt><dd>{forecast.horizon_minutes > 0 ? `${forecast.horizon_minutes} minutes` : 'Unavailable'}</dd></div>
    </dl>
    {score !== null && <>
      {threshold !== null && <div className="models-threshold" data-reached={reached}>
        <div className="models-threshold-track" aria-hidden="true">
          <span className="models-threshold-fill" style={{ width: `${score * 100}%` }} />
          <span className="models-threshold-mark" style={{ left: `${threshold * 100}%` }} />
        </div>
        <div className="models-threshold-caption"><strong>{reached ? 'Reached review threshold' : 'Below review threshold'}</strong>
          <span><i aria-hidden="true" />Saved threshold</span></div>
      </div>}
      <p className="models-review-result">
        {review ? <>Staff review created <Status value={review.status} /></> : 'No staff review linked to this forecast.'}
        {reached && !review && <small>Coordinator routing can retain an existing review or suppress a result when its evidence is no longer current.</small>}
      </p>
      {end && <p className="small muted">Prediction window {modelTime(forecast.prediction_as_of)} to {modelTime(end.toISOString())}</p>}
      {ended === null && <p className="notice">Simulation clock unavailable. Forecast expiry is unknown.</p>}
      {ended && <p className="notice">Expired. This prediction window has ended.</p>}
    </>}
    {score === null && <p>{noForecastReason(forecast, evidence)}</p>}
    <p className="small muted">{forecastModel(forecast)} · Synthetic forecast score</p>
    <Evidence value={{ ...forecast, evidence }} title="Forecast eligibility and provenance" />
  </>;
}
