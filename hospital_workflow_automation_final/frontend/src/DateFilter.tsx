import { type ReactNode } from 'react';
import { Field, useDraft } from './UI';

type Row = Record<string, any>;
const TIMESTAMPS = ['recorded_at', 'created_at', 'received_at', 'requested_at', 'started_at', 'observed_at', 'prediction_as_of'];
const DAY = 86400000;

export function malaysiaDate(value: unknown): string {
  if (typeof value !== 'string' || !value.trim()) return '';
  const time = Date.parse(value);
  return Number.isNaN(time) ? '' : new Date(time + 8 * 3600000).toISOString().slice(0, 10);
}

export function DateFilter<T extends Row>({ storageKey, rows, fields = TIMESTAMPS, formatCount, children }: {
  storageKey: string; rows: T[]; fields?: string[];
  formatCount?: (filtered: T[], total: number) => string;
  children: (filtered: T[]) => ReactNode;
}) {
  const [range, setRange] = useDraft(storageKey, { from: '', to: '' });
  const invalid = Boolean(range.from && range.to && range.from > range.to);
  const active = Boolean(range.from || range.to);
  const filtered = !active ? rows : invalid ? [] : rows.filter(row => {
    // The first populated timestamp defines this record's date, even if it is invalid.
    const date = malaysiaDate(fields.map(field => row[field]).find(value => value != null && value !== ''));
    return date && (!range.from || date >= range.from) && (!range.to || date <= range.to);
  });
  function recent(days: number) {
    setRange({ from: malaysiaDate(new Date(Date.now() - (days - 1) * DAY).toISOString()), to: malaysiaDate(new Date().toISOString()) });
  }
  return <>
    <div className="history-date-filter" role="group" aria-label="Filter records by date">
      <div className="history-date-fields">
        <Field label="From date (MYT)"><input type="date" value={range.from} max={range.to || undefined} onChange={e => setRange({ ...range, from: e.target.value })} /></Field>
        <Field label="To date (MYT)"><input type="date" value={range.to} min={range.from || undefined} onChange={e => setRange({ ...range, to: e.target.value })} /></Field>
      </div>
      <div className="staff-actions">
        <button type="button" className="button secondary" onClick={() => recent(1)}>Today</button>
        <button type="button" className="button secondary" onClick={() => recent(7)}>Last 7 days</button>
        <button type="button" className="button secondary" onClick={() => setRange({ from: '', to: '' })}>All dates</button>
      </div>
      <p className="small muted" aria-live="polite">{formatCount ? formatCount(filtered, rows.length) : `Showing ${filtered.length} of ${rows.length} records`} · {active ? 'Malaysia time (UTC+08:00), inclusive dates. Records without a valid date are excluded.' : 'All dates.'}</p>
      {invalid && <p className="error" role="alert">From date must be on or before To date.</p>}
    </div>
    {!invalid && (active && !filtered.length ? <p className="empty">No records match the selected dates.</p> : children(filtered))}
  </>;
}
