import { useEffect, useRef, useState, type ReactNode, type Dispatch, type SetStateAction } from 'react';
import { decode, localTime } from './api';

export function Panel({ title, children, className = '' }: { title?: ReactNode; children: ReactNode; className?: string }) {
  return <section className={`panel ${className}`}>{title && <h2>{title}</h2>}{children}</section>;
}
export function Field({ label, children }: { label: ReactNode; children: ReactNode }) {
  return <label className="field"><span>{label}</span>{children}</label>;
}
export function Status({ value }: { value: any }) {
  const text = value == null || value === '' ? 'Unavailable' : String(value).replaceAll('_', ' ');
  return <span className={`status status-${String(value).replaceAll('_', '-')}`}>{text}</span>;
}
export function Evidence({ value, title = 'Saved evidence & source details' }: { value: any; title?: string }) {
  return <details className="evidence"><summary>{title}</summary><pre>{JSON.stringify(decode(value), null, 2)}</pre></details>;
}
export function visitChoices(visits: Record<string, any>[], detail?: (visit: Record<string, any>) => string) {
  const choices = visits.map(visit => ({
    id: visit.encounter_id,
    label: [visit.display_name !== visit.patient_id && visit.display_name, visit.patient_id,
      visit.started_at ? localTime(visit.started_at) : visit.encounter_id, visit.is_simulation && 'Simulation']
      .filter(Boolean).join(' · '),
    detail: detail?.(visit) ?? '',
  }));
  const counts = new Map<string, number>();
  const key = (label: string, detail: string) => JSON.stringify([label, detail]);
  choices.forEach(choice => {
    const group = key(choice.label, choice.detail);
    counts.set(group, (counts.get(group) || 0) + 1);
  });
  return choices.map(({ id, label, detail }) => ({
    id,
    label: counts.get(key(label, detail)) === 1 ? label : `${label} · ${id}`,
  }));
}
export function Records({ rows, columns }: { rows: Record<string, any>[]; columns?: string[] }) {
  if (!rows?.length) return <p className="empty">No saved records yet.</p>;
  const fields = (columns || Object.keys(rows[0]).filter(k => !k.endsWith('_id') && !['evidence', 'payload', 'source_snapshot', 'password_hash'].includes(k)).slice(0, 7)).filter(k => k !== 'is_simulation');
  const showSource = rows.some(r => r.is_simulation);
  return <div className="table-wrap"><table><thead><tr>{fields.map(k => <th key={k}>{k.replaceAll('_', ' ')}</th>)}{showSource && <th>Source</th>}</tr></thead>
    <tbody>{rows.map((r, i) => <tr key={r.id || r.event_id || `${i}`}>
      {fields.map(k => <td key={k}>{k.includes('status') || ['urgency', 'outcome', 'staff_urgency'].includes(k) ? <Status value={r[k]} />
        : k.endsWith('_at') ? localTime(r[k]) : r[k] == null ? '—' : typeof r[k] === 'object' ? JSON.stringify(r[k]) : String(r[k])}</td>)}
      {showSource && <td>{r.is_simulation ? 'Simulation' : 'Manual'}</td>}
    </tr>)}</tbody></table></div>;
}
export function useDraft<T>(key: string, initial: T | (() => T)): [T, Dispatch<SetStateAction<T>>] {
  const storageKey = `hwa:draft:${key}`;
  const currentKey = useRef(storageKey);
  const initialValue = useRef(initial);
  initialValue.current = initial;
  const [value, setValue] = useState<T>(() => {
    try { const saved = sessionStorage.getItem(storageKey); if (saved) return JSON.parse(saved); } catch { /* browser storage may be unavailable */ }
    return typeof initial === 'function' ? (initial as () => T)() : initial;
  });
  useEffect(() => {
    if (currentKey.current === storageKey) return;
    currentKey.current = storageKey;
    let restored: T | undefined;
    try { const saved = sessionStorage.getItem(storageKey); if (saved) restored = JSON.parse(saved); } catch { /* unavailable storage */ }
    const fresh = initialValue.current;
    setValue(restored === undefined ? typeof fresh === 'function' ? (fresh as () => T)() : fresh : restored);
  }, [storageKey]);
  const update: Dispatch<SetStateAction<T>> = next => setValue(current => {
    const resolved = typeof next === 'function' ? (next as (v: T) => T)(current) : next;
    try { sessionStorage.setItem(storageKey, JSON.stringify(resolved)); } catch { /* retain in memory */ }
    return resolved;
  });
  return [value, update];
}
