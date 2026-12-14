import { useState, type ReactNode } from 'react';
import { decode, localTime } from './api';
import { DateFilter } from './DateFilter';
import { Evidence, Field, Panel, Status, useDraft, visitChoices } from './UI';
import { fieldLabel, formattedReading, ISSUE_TEXT, READING_ORDER, readingIssue, readingValue, URGENCIES } from './observationReadings';
import { News2Breakdown } from './News2Breakdown';
import './observation-history.css';

type Row = Record<string, any>;

const REFERENCE_WARNINGS = new Map([
  ['aggregate_at_least_7', 'The readings reached the highest combined score range.'],
  ['aggregate_5_to_6', 'The readings reached the high combined score range.'],
  ['single_parameter_3', 'One reading received the highest individual score.'],
]);
function objectValue(value: unknown): Row {
  const parsed = decode(value);
  return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {};
}

function sortTime(value: unknown) {
  const time = typeof value === 'string' ? Date.parse(value) : NaN;
  return Number.isFinite(time) ? time : -Infinity;
}

function historyTime(value: string) {
  return Number.isFinite(sortTime(value)) ? localTime(value) + ' MYT' : 'Time unavailable';
}

type ReadingSet = { id: string; patient_id: string; encounter_id: string; observed_at: string; readings: Row[] };

function readingSets(rows: Row[]) {
  const sets = new Map<string, ReadingSet>();
  for (const row of rows) {
    const id = JSON.stringify([row.patient_id, row.encounter_id,
      row.batch_event_id ? ['batch', row.batch_event_id] : ['reading', row.observation_id]]);
    let set = sets.get(id);
    if (!set) {
      set = { id, patient_id: row.patient_id, encounter_id: row.encounter_id, observed_at: row.observed_at, readings: [] };
      sets.set(id, set);
    }
    if (sortTime(row.observed_at) > sortTime(set.observed_at)) set.observed_at = row.observed_at;
    set.readings.push(row);
  }
  return [...sets.values()].sort((a, b) => sortTime(b.observed_at) - sortTime(a.observed_at));
}

function readingOrder(row: Row) {
  const position = READING_ORDER.indexOf(row.kind);
  return position < 0 ? READING_ORDER.length : position;
}

function readingCount(value: number, singular: string) {
  return `${value} ${singular}${value === 1 ? '' : 's'}`;
}

function HistoryReport({ summary, children }: { summary: ReactNode; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return <details className="history-report" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>{summary}</summary>
    {open && <div className="history-report-body">{children}</div>}
  </details>;
}

export function ReadingValues({ readings }: { readings: Row[] }) {
  const ordered = [...readings].sort((a, b) => readingOrder(a) - readingOrder(b));
  return <dl className="history-readings">
    {ordered.map(row => <div key={row.observation_id}>
      <dt>{fieldLabel(row.kind)}</dt>
      <dd>{formattedReading(row)}{readingIssue(row) && <span className="history-report-warning">{readingIssue(row)}</span>}</dd>
    </div>)}
  </dl>;
}

function ReadingSetReport({ set, visit }: { set: ReadingSet; visit: string }) {
  const issueCount = set.readings.filter(readingIssue).length;
  const ordered = [...set.readings].sort((a, b) => readingOrder(a) - readingOrder(b));
  return <HistoryReport summary={<>
    <span className="history-report-identity"><strong>{historyTime(set.observed_at)}</strong><span>{visit}</span></span>
    <span className="history-report-result">
      <strong>{readingCount(set.readings.length, 'reading')}</strong>
      {issueCount > 0 && <span className="history-report-warning">{issueCount} missing or invalid</span>}
    </span>
  </>}>
    <ReadingValues readings={set.readings} />
    <Evidence title="Record details" value={{
      patient_id: set.patient_id, encounter_id: set.encounter_id,
      batch_event_id: ordered[0].batch_event_id ?? null,
      readings: ordered.map(row => ({
        observation_id: row.observation_id, kind: row.kind, observed_at: row.observed_at,
        available_at: row.available_at, status: row.status, unit: row.unit, value: readingValue(row),
      })),
    }} />
  </HistoryReport>;
}

function suggestedUrgency(row: Row) {
  return row.status === 'available' && URGENCIES.has(row.urgency) ? row.urgency : 'unavailable';
}

function predictionIssues(reference: Row, status: string): string[] {
  const issues: Row[] = Array.isArray(reference.issues) ? reference.issues.filter(issue => issue?.field) : [];
  const preferred = issues.filter(issue => issue.status === status);
  const sorted = [...preferred, ...issues.filter(issue => issue.status !== status)];
  const issueFields = new Set(issues.map(issue => issue.field));
  const missing: string[] = Array.isArray(reference.missing_fields) ? reference.missing_fields : [];
  const messages = sorted.map(issue => `${fieldLabel(issue.field)} ${ISSUE_TEXT.get(issue.reason) ?? 'had invalid or incomplete data'}.`);
  return [...new Set([
    ...messages,
    ...missing.filter(field => !issueFields.has(field)).map(field => `${fieldLabel(field)} was missing.`),
  ])];
}

function PredictionReport({ row, visit, observations }: { row: Row; visit: string; observations: Row[] }) {
  const explanation = objectValue(row.explanation);
  const reference = objectValue(explanation.reference_rule_explanation);
  const issues = predictionIssues(reference, explanation.prediction_status ?? row.status);
  const reason = explanation.prediction_status === 'error'
    ? 'The model could not produce a result.'
    : issues[0] ?? (row.status === 'invalid_input' ? 'The submitted data could not be used.' : undefined);
  const urgency = suggestedUrgency(row);
  const referenceUrgency = URGENCIES.get(reference.urgency_label);
  const warning = REFERENCE_WARNINGS.get(reference.observed_trigger);
  return <HistoryReport summary={<>
    <span className="history-report-identity"><strong>{historyTime(row.created_at)}</strong><span>{visit}</span></span>
    <span className="history-report-result">
      {urgency === 'unavailable'
        ? <><strong>No prediction available</strong>{reason && <span>{reason}</span>}</>
        : <strong>Model suggestion <Status value={urgency} /></strong>}
    </span>
  </>}>
    <p className="history-reference">Reference rule result <strong>{referenceUrgency ?? 'Unavailable'}</strong>
      {referenceUrgency && typeof reference.reference_total === 'number' && <> · Score {reference.reference_total}</>}
    </p>
    {warning && <p>{warning}{!referenceUrgency && ' Some inputs were unavailable for scoring.'}</p>}
    {issues.length > 0 && <ul>{issues.map(issue => <li key={issue}>{issue}</li>)}</ul>}
    <News2Breakdown reference={reference} observations={observations} assessment={row} batchId={row.source_batch_id} />
    <Evidence title="Technical details" value={{
      ...row,
      explanation: decode(row.explanation),
      probabilities: decode(row.probabilities),
    }} />
  </HistoryReport>;
}

export function ObservationHistory({ observations, predictions, encounters, showAll, dateKeys, urgencyKey }: {
  observations: Row[]; predictions: Row[]; encounters: Row[]; showAll: boolean;
  dateKeys: { predictions: string; readings: string }; urgencyKey: string;
}) {
  const [urgency, setUrgency] = useDraft(urgencyKey, 'all');
  const visits = new Map(showAll ? visitChoices(encounters).map(({ id, label }) => [id, label]) : []);
  function visitLabel(row: Row) {
    if (!showAll) return row.patient_id;
    return visits.get(row.encounter_id) ?? [row.patient_id, row.encounter_id].filter(Boolean).join(' · ');
  }
  const selected = predictions.filter(row => urgency === 'all' || suggestedUrgency(row) === urgency)
    .sort((a, b) => sortTime(b.created_at) - sortTime(a.created_at));
  const sets = readingSets(observations);
  return <>
    <Panel title="Saved urgency predictions" className="observation-history">
      <p className="muted">Predictions are advisory. Staff decisions are recorded separately.</p>
      <div className="history-urgency-filter">
        <Field label="Urgency"><select value={urgency} onChange={event => setUrgency(event.target.value)}>
          <option value="all">All</option>
          {[...URGENCIES].map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          <option value="unavailable">Unavailable</option>
        </select></Field>
      </div>
      <DateFilter storageKey={dateKeys.predictions} rows={selected} fields={['created_at']}
        formatCount={(visible, total) => `Showing ${visible.length} of ${readingCount(total, 'prediction')}`}>
        {visible => visible.length > 0
          ? <div className="history-reports">{visible.map(row => <PredictionReport key={row.prediction_id} row={row} visit={visitLabel(row)} observations={observations} />)}</div>
          : <p className="empty">{urgency === 'all' ? 'No saved predictions yet.' : 'No predictions match the selected urgency.'}</p>}
      </DateFilter>
    </Panel>
    <Panel title="Recorded readings" className="observation-history">
      <DateFilter storageKey={dateKeys.readings} rows={sets} fields={['observed_at']}
        formatCount={(visible, total) => {
          const count = visible.reduce((sum, set) => sum + set.readings.length, 0);
          return `Showing ${visible.length} of ${readingCount(total, 'reading set')} · ${readingCount(count, 'reading')}`;
        }}>
        {visible => visible.length > 0
          ? <div className="history-reports">{visible.map(set => <ReadingSetReport key={set.id} set={set} visit={visitLabel(set)} />)}</div>
          : <p className="empty">No recorded readings yet.</p>}
      </DateFilter>
    </Panel>
  </>;
}
