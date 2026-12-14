import { useMemo, useState } from 'react';
import { Evidence, Field, Panel, Status } from './UI';
import { fieldLabel, formattedReading, readingValue, READING_ORDER } from './observationReadings';
import { modelTime, sameVisit, savedObject, savedTime } from './modelRecords';
import type { Row } from './types';

const MODES = ['Selected prediction inputs', 'Latest observations', 'Observation history'] as const;
type Mode = typeof MODES[number];

const readingSource = (row: Row) => row.is_simulation ? 'Simulation' : 'Manual';
const readingType = (row: Row) => fieldLabel(row.kind);
const newest = (a: Row, b: Row) => savedTime(b.observed_at) - savedTime(a.observed_at);

function ReadingTable({ readings, label }: { readings: Row[]; label: string }) {
  if (!readings.length) return <p className="empty">No saved readings.</p>;
  return <div className="table-wrap models-readings"><table aria-label={label}>
    <thead><tr>{['Observation', 'Reading', 'Validation status', 'Observed (MYT)', 'Source'].map(column => <th key={column} scope="col">{column}</th>)}</tr></thead>
    <tbody>{readings.map((row, index) => <tr key={row.observation_id ?? index}>
      <th scope="row">{readingType(row)}</th><td>{formattedReading(row)}</td>
      <td><Status value={row.status} /></td><td>{modelTime(row.observed_at)}</td><td>{readingSource(row)}</td>
    </tr>)}</tbody>
  </table></div>;
}

function SourceReadingTable({ readings, label }: { readings: Row[]; label: string }) {
  return <>
    <ReadingTable readings={readings} label={label} />
    {readings.length > 0 && <Evidence title="Saved reading values and timestamps" value={readings.map(row => ({
      observation_id: row.observation_id, batch_event_id: row.batch_event_id, kind: row.kind,
      value: readingValue(row), unit: row.unit, status: row.status,
      observed_at: row.observed_at, available_at: row.available_at,
    }))} />}
  </>;
}

export function PageControls({ name, page, size, count, onPage, labels = ['Previous', 'Next'] }: {
  name: string; page: number; size: number; count: number; onPage: (page: number) => void;
  labels?: [string, string];
}) {
  return <div className="models-pagination" aria-label={name} role="group">
    <span className="small muted" aria-live="polite">{count ? `${page * size + 1}–${Math.min((page + 1) * size, count)} of ${count}` : '0 records'}</span>
    <button className="button secondary" type="button" onClick={() => onPage(page - 1)} disabled={page === 0}>{labels[0]}</button>
    <button className="button secondary" type="button" onClick={() => onPage(page + 1)} disabled={(page + 1) * size >= count}>{labels[1]}</button>
  </div>;
}

const DEFAULT_FILTERS = { query: '', kind: '', status: '', source: '', from: '', to: '', sort: 'newest' };

function ObservationTable({ observations }: { observations: Row[] }) {
  const [filters, setFilters] = useState(DEFAULT_FILTERS);
  const [pageSize, setPageSize] = useState(10);
  const [page, setPage] = useState(0);
  const kinds = [...new Set(observations.map(row => row.kind))].sort((a, b) => fieldLabel(a).localeCompare(fieldLabel(b)));
  const statuses = [...new Set(observations.map(row => row.status).filter(Boolean))].sort();
  const from = filters.from ? Date.parse(`${filters.from}+08:00`) : -Infinity;
  const to = filters.to ? Date.parse(`${filters.to}+08:00`) : Infinity;
  const invalidRange = from > to;
  const filtered = useMemo(() => {
    if (invalidRange) return [];
    const terms = filters.query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const rows = observations.filter(row => {
      if (filters.kind && row.kind !== filters.kind || filters.status && row.status !== filters.status ||
          filters.source && readingSource(row) !== filters.source) return false;
      const observed = savedTime(row.observed_at);
      if ((filters.from || filters.to) && (observed === -Infinity || observed < from || observed > to)) return false;
      if (!terms.length) return true;
      const text = `${readingType(row)} ${formattedReading(row)} ${modelTime(row.observed_at)} ${row.status} ${readingSource(row)}`.toLowerCase();
      return terms.every(term => text.includes(term));
    });
    if (filters.sort === 'type') return rows.sort((a, b) => readingType(a).localeCompare(readingType(b)) || newest(a, b));
    return rows.sort(filters.sort === 'oldest' ? (a, b) => newest(b, a) : newest);
  }, [observations, filters, from, to, invalidRange]);
  const currentPage = Math.min(page, Math.max(0, Math.ceil(filtered.length / pageSize) - 1));

  function update(field: keyof typeof DEFAULT_FILTERS, value: string) {
    setFilters(current => ({ ...current, [field]: value }));
    setPage(0);
  }

  return <>
    <div className="models-filters" role="group" aria-label="Observation history filters">
      <Field label="Search observations"><input type="search" value={filters.query} placeholder="Reading, value or time"
        onChange={e => update('query', e.target.value)} /></Field>
      <Field label="Observation type"><select value={filters.kind} onChange={e => update('kind', e.target.value)}>
        <option value="">All types</option>{kinds.map(kind => <option key={kind} value={kind}>{fieldLabel(kind)}</option>)}
      </select></Field>
      <Field label="Validation status"><select value={filters.status} onChange={e => update('status', e.target.value)}>
        <option value="">All statuses</option>{statuses.map(status => <option key={status} value={status}>{status[0].toUpperCase() + status.slice(1)}</option>)}
      </select></Field>
      <Field label="Source"><select value={filters.source} onChange={e => update('source', e.target.value)}>
        <option value="">All sources</option><option>Simulation</option><option>Manual</option>
      </select></Field>
      <Field label="From (MYT)"><input type="datetime-local" value={filters.from} onChange={e => update('from', e.target.value)} /></Field>
      <Field label="To (MYT)"><input type="datetime-local" value={filters.to} onChange={e => update('to', e.target.value)} /></Field>
      <Field label="Sort by"><select value={filters.sort} onChange={e => update('sort', e.target.value)}>
        <option value="newest">Newest first</option><option value="oldest">Oldest first</option><option value="type">Observation type</option>
      </select></Field>
      <button className="button secondary" type="button" onClick={() => { setFilters(DEFAULT_FILTERS); setPage(0); }}>Reset filters</button>
    </div>
    {invalidRange ? <p className="error" role="alert">The end time must be on or after the start time.</p>
      : !filtered.length ? <p className="empty" role="status">{observations.length ? 'No observations match these filters.' : 'No saved observations for this visit.'}</p>
        : <ReadingTable label="Observation history readings" readings={filtered.slice(currentPage * pageSize, (currentPage + 1) * pageSize)} />}
    <div className="models-table-footer">
      <Field label="Rows per page"><select value={pageSize} onChange={e => { setPageSize(Number(e.target.value)); setPage(0); }}>
        {[10, 25, 50].map(size => <option key={size}>{size}</option>)}
      </select></Field>
      <PageControls name="Observation history pages" page={currentPage} size={pageSize} count={filtered.length} onPage={setPage} />
    </div>
  </>;
}

function sourceReadings(observations: Row[], record: Row, batch: unknown) {
  return typeof batch === 'string' && batch.length > 0
    ? observations.filter(row => row.batch_event_id === batch && sameVisit(row, record)).sort((a, b) =>
      READING_ORDER.indexOf(a.kind) - READING_ORDER.indexOf(b.kind)) : [];
}

export function UrgencyInputs({ prediction, observations, sourceBatch }: { prediction: Row; observations: Row[]; sourceBatch?: string }) {
  const readings = sourceReadings(observations, prediction, sourceBatch);
  return readings.length ? <SourceReadingTable label="Saved urgency input readings" readings={readings} />
    : <p className="empty">Source readings are unavailable for this assessment.</p>;
}

const featureLabels = { slope_per_minute: 'Change per minute', mean: 'Mean', std: 'Standard deviation', changes: 'Number of changes' };
function featureDisplay(name: string, value: unknown) {
  for (const [suffix, label] of Object.entries(featureLabels)) {
    if (!name.endsWith(`_${suffix}`)) continue;
    return { label: `${fieldLabel(name.slice(0, -suffix.length - 1))} · ${label}`, text: String(value ?? '—') };
  }
  return { label: fieldLabel(name), text: formattedReading({ kind: name, value }) };
}

export function ForecastInputs({ forecast, observations }: { forecast: Row; observations: Row[] }) {
  const evidence = savedObject(forecast.evidence);
  const features = Object.entries(savedObject(evidence.features));
  const historyIds = [...new Set([evidence.source_event_ids, evidence.source_observation_ids].flatMap(ids =>
    Array.isArray(ids) ? ids.filter((id): id is string => typeof id === 'string' && id.length > 0) : []))];
  const source = sourceReadings(observations, forecast, forecast.source_event_id);
  const history = historyIds.filter(id => id !== forecast.source_event_id).map(id => ({ id, rows: sourceReadings(observations, forecast, id) }));
  return <>
    {source.length ? <SourceReadingTable label="Forecast source batch readings" readings={source} />
      : <p className="empty">Source batch readings are unavailable for this forecast.</p>}
    {historyIds.length ? <details className="evidence"><summary>Linked history batches ({historyIds.length})</summary>
      <p className="small muted">The saved forecast links whole batches. Each table lists the readings saved in that batch.</p>
      {historyIds.includes(forecast.source_event_id) && <p className="small muted">The source batch above is also linked in the history.</p>}
      {history.map(({ id, rows }) => <details className="evidence" key={id}>
        <summary>{rows.length ? modelTime(rows[0].observed_at) : 'Saved batch readings unavailable'}</summary>
        <SourceReadingTable label="Linked history batch readings" readings={rows} />
        {!rows.length && <Evidence value={id} title="Saved batch ID" />}
      </details>)}
    </details> : <p className="small muted">No contributing history batches were identified in this record.</p>}
    {features.length ? <details className="evidence"><summary>Saved temporal features ({features.length})</summary>
      <dl className="models-features">{features.map(([name, value]) => {
        const { label, text } = featureDisplay(name, value);
        return <div key={name}><dt>{label}</dt><dd>{text}</dd></div>;
      })}</dl>
    </details> : <p className="small muted">No temporal features were saved for this record.</p>}
  </>;
}

export function ModelInputs({ observations, prediction, forecast, urgencySource }: {
  observations: Row[]; prediction?: Row; forecast?: Row; urgencySource?: string;
}) {
  const [mode, setMode] = useState<Mode>(MODES[0]);
  const latestByType = new Map<string, Row>();
  if (mode === MODES[1]) {
    for (const row of [...observations].sort(newest)) {
      if (!latestByType.has(row.kind)) latestByType.set(row.kind, row);
    }
  }
  return <Panel title="Recorded inputs">
    <div className="tabs models-input-modes" role="group" aria-label="Recorded input view">{MODES.map(view => <button type="button"
      key={view} className={mode === view ? 'active' : ''} aria-pressed={mode === view} onClick={() => setMode(view)}>{view}</button>)}</div>
    {mode === MODES[0] && <div className="grid-2 models-input-sources">
      <section><h3>Urgency source readings</h3>{prediction ? <UrgencyInputs prediction={prediction} observations={observations} sourceBatch={urgencySource} />
        : <p className="empty">Select a saved urgency assessment to view its inputs.</p>}</section>
      <section><h3>Forecast source readings</h3>{forecast ? <ForecastInputs forecast={forecast} observations={observations} />
        : <p className="empty">Select a saved forecast to view its inputs.</p>}</section>
    </div>}
    {mode === MODES[1] && <>
      <p className="small muted">Latest saved reading of each type, with its own observation time.</p>
      <ReadingTable label="Latest observed readings" readings={[...latestByType.values()]} />
    </>}
    {mode === MODES[2] && <ObservationTable observations={observations} />}
  </Panel>;
}
