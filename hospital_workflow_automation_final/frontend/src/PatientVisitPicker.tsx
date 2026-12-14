import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { ChevronDown } from 'lucide-react';
import { Status, visitChoices } from './UI';
import type { Row } from './types';
import './patient-visit-picker.css';

const PAGE_SIZE = 20;
type VisitStatus = 'any' | 'open' | 'closed';
const startTime = (visit: Row) => Date.parse(visit.started_at) || 0;

export function PatientVisitPicker({ visits, selectedId, emptyLabel, onSelect }: {
  visits: Row[];
  selectedId: string;
  emptyLabel: string;
  onSelect: (id: string) => void;
}) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [status, setStatus] = useState<VisitStatus>('any');
  const [limit, setLimit] = useState(PAGE_SIZE);
  const [activeId, setActiveId] = useState('');
  const options = useMemo(() => {
    const sorted = [...visits].sort((a, b) => startTime(b) - startTime(a) ||
      a.encounter_id.localeCompare(b.encounter_id));
    return visitChoices(sorted, visit => visit.status).map((choice, index) => {
      const visit = sorted[index];
      return { ...choice, visit, terms: [visit.display_name, visit.patient_id, choice.id]
        .map(value => String(value ?? '').toLowerCase()) };
    });
  }, [visits]);
  const selected = options.find(option => option.id === selectedId);
  const term = query.trim().toLowerCase();
  const matches = open ? options.filter(({ visit, terms }) =>
    (status === 'any' || visit.status === status) && terms.some(value => value.includes(term))) : [];
  const visible = matches.slice(0, limit);
  const activeIndex = visible.findIndex(option => option.id === activeId);
  const optionId = (index: number) => `${id}-option-${index}`;

  useEffect(() => {
    if (open) input.current?.focus();
  }, [open]);

  useEffect(() => {
    if (activeIndex >= 0) {
      document.getElementById(`${id}-option-${activeIndex}`)?.scrollIntoView?.({ block: 'nearest' });
    }
  }, [id, activeIndex]);

  function resetResults() {
    setLimit(PAGE_SIZE);
    setActiveId('');
  }

  function openPicker() {
    setQuery('');
    setStatus('any');
    resetResults();
    setOpen(true);
    input.current?.focus();
  }

  function closePicker() {
    setOpen(false);
    trigger.current?.focus();
  }

  function commit(visitId: string) {
    closePicker();
    onSelect(visitId);
  }

  function moveThroughResults(event: KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing) return;
    if (event.key === 'Enter' && activeIndex >= 0) {
      event.preventDefault();
      commit(visible[activeIndex].id);
    }
    if (!visible.length || (event.key !== 'ArrowDown' && event.key !== 'ArrowUp')) return;
    event.preventDefault();
    const next = event.key === 'ArrowDown' ? Math.min(activeIndex + 1, visible.length - 1)
      : activeIndex < 0 ? visible.length - 1 : Math.max(0, activeIndex - 1);
    setActiveId(visible[next].id);
  }

  return <div className="visit-picker" onBlur={event => {
    if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
  }} onKeyDown={event => {
    if (open && event.key === 'Escape' && !event.nativeEvent.isComposing) {
      event.preventDefault();
      closePicker();
    }
  }}>
    <span id={id + '-label'} className="visit-picker-label">Patient visit</span>
    <button ref={trigger} type="button" className="visit-picker-trigger" aria-expanded={open}
      aria-controls={open ? id + '-panel' : undefined} aria-labelledby={`${id}-label ${id}-value`}
      onClick={() => open ? closePicker() : openPicker()}>
      <span id={id + '-value'} title={selected?.label}>{selected?.label || emptyLabel}</span>
      <ChevronDown size={16} aria-hidden="true" />
    </button>
    {open && <div id={id + '-panel'} className="visit-picker-panel">
      <div className="visit-picker-fields">
        <input ref={input} type="text" role="combobox" aria-label="Search patient visits"
          aria-expanded="true" aria-autocomplete="list" aria-controls={id + '-results'}
          aria-activedescendant={activeIndex >= 0 ? optionId(activeIndex) : undefined}
          autoComplete="off" placeholder="Patient name, patient ID or encounter ID" value={query}
          onChange={event => { setQuery(event.target.value); resetResults(); }}
          onKeyDown={moveThroughResults} />
        <select aria-label="Visit status" value={status} onChange={event => {
          setStatus(event.target.value as VisitStatus);
          resetResults();
        }}>
          <option value="any">Any status</option>
          <option value="open">Open</option>
          <option value="closed">Closed</option>
        </select>
      </div>
      <div role="listbox" aria-label="Matching visits" id={id + '-results'} className="visit-picker-results">
        {visible.map(({ id: visitId, label, visit }, index) => <div key={visitId} role="option"
          id={optionId(index)} aria-selected={visitId === selectedId} data-active={index === activeIndex}
          onMouseDown={event => event.preventDefault()} onClick={() => commit(visitId)}>
          <span>{label}</span><Status value={visit.status} />
        </div>)}
      </div>
      {matches.length === 0 && <p className="visit-picker-message" role="status">
        {visits.length ? 'No matching visits.' : 'No visits available.'}
      </p>}
      <div className="visit-picker-actions">
        {matches.length > limit && <button type="button" className="text-button" onClick={() => {
          setLimit(limit + PAGE_SIZE);
          setActiveId(matches[limit].id);
          input.current?.focus();
        }}>Show more</button>}
        {matches.length === 0 && (term || status !== 'any') && <button type="button" className="text-button"
          onClick={openPicker}>Clear search and filter</button>}
        {selected && <button type="button" className="text-button" onClick={() => commit('')}>Clear selection</button>}
      </div>
    </div>}
  </div>;
}
