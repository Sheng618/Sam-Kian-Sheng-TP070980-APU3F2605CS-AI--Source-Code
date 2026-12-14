import { useState, useEffect, useRef, useSyncExternalStore, type ReactNode } from 'react';
import { Panel, Status, Records, Evidence, Field, useDraft, visitChoices } from './UI';
import { DateFilter } from './DateFilter';
import { LabPanelRequest, LabRequests, LabReviewEvidence, LabTimeline } from './Laboratory';
import { CommandForm, encounterFormKey, scoped, useOperation } from './WorkspaceCommand';
import { forecastScore, forecastSimulationTime, forecastStatus, forecastThreshold, forecastWindowEnd, useForecastWindowEnded } from './forecastPresentation';
import { ForecastRequestNotice, latestForecastRequests } from './ForecastRequestNotice';
import { formatClaimAmount } from './insuranceClaims';
import { LiveSimulation } from './LiveSimulation';
import { ReviewInbox, actionableCount, inboxNeedsAttention, inboxSourceKey } from './ReviewInbox';
import { ObservationHistory, ReadingValues } from './ObservationHistory';
import { AdvisoryExplanation, News2Breakdown } from './News2Breakdown';
import { ActivityLog } from './ActivityLog';
import { InsuranceCases } from './InsuranceCases';
import { request } from './api';
import { useQuery } from '@tanstack/react-query';
import type { WorkflowDomain, WorkflowSummary, WorkspaceAccess } from './types';
import './workspaces.css';
import './review-cards.css';
import { Activity as PulseIcon, CalendarDays, ChartNoAxesColumn } from 'lucide-react';

type Row = Record<string, any>;
type Run = (operation: string, args: Record<string, unknown>) => Promise<any>;
export interface WorkspaceProps {
  page: string;
  state: Record<string, Row[]>;
  actor: { username: string; role: string };
  encounterId: string;
  encounterExplicitlySelected?: boolean;
  onEncounter: (id: string) => void;
  onCreatedEncounter?: (id: string) => Promise<void>;
  run: Run;
  canOpenWorkspace: WorkspaceAccess;
  onNavigate: (page: string, record?: string) => void;
  activityRecord?: string;
  insuranceRecord?: string;
  onActivityRecord?: (record: string) => void;
  workflowSummary?: WorkflowSummary[];
  config?: any;
  simulationEnabled?: boolean;
}
const PRIORITIES = ['low', 'medium', 'high', 'critical'];
const RESOURCES = { review_room_a: 'Review room A', review_room_b: 'Review room B', assessment_station: 'Assessment station' };
const TIMES = Array.from({ length: 16 }, (_, i) => `${String(9 + Math.floor(i / 2)).padStart(2, '0')}:${i % 2 ? '30' : '00'}`);
const SCENARIOS = { normal: 'Normal lookup', timeout: 'Service timeout', server_error: 'Service error', malformed_response: 'Invalid response' };
const FEATURES = [
  ['respiratory_rate_bpm', 'Respiratory rate (breaths/min)', 16, 1, 60],
  ['spo2_pct', 'SpO₂ (%)', 98, 50, 100],
  ['systolic_bp_mmhg', 'Systolic blood pressure (mmHg)', 120, 40, 300],
  ['heart_rate_bpm', 'Heart rate (beats/min)', 80, 20, 250],
  ['temperature_c', 'Temperature (°C)', 37, 30, 43],
] as const;
const AGE_ISSUES: Record<string, string> = {
  missing: 'Assessment requires a recorded encounter age.',
  outside_pilot_population: 'Encounter age is outside the supported range of 18–90 years.',
  invalid_age: 'The assessment requires a valid age in whole years.',
};
function ageIssueMessage(reference?: Row) {
  const issue = reference?.issues?.find((item: Row) => item.field === 'age_years');
  return issue && AGE_ISSUES[issue.reason];
}
const SOURCE_PAGES: Record<string, string> = { alerts: 'observations', forecasts: 'forecasts', staff_decisions: 'observations', decisions: 'observations', appointments: 'scheduling', priority_proposals: 'scheduling', schedule_priority_proposals: 'scheduling', lab_results: 'labs', labs: 'labs', pharmacy_checks: 'pharmacy', pharmacy_collections: 'pharmacy', insurance_checks: 'insurance', insurance_claims: 'insurance', handovers: 'handovers', handover_tasks: 'handovers', workflow_events: 'activity', events: 'activity' };
const rows = (p: WorkspaceProps, key: string) => p.state[key] || [];
const parse = (value: any, fallback: any = {}) => { if (typeof value !== 'string') return value ?? fallback; try { return JSON.parse(value); } catch { return fallback; } };
const active = (p: WorkspaceProps) => rows(p, 'encounters').filter(e => e.status === 'open' && e.patient_status === 'active');
const can = (p: WorkspaceProps, roles: string[]) => roles.includes(p.actor.role);
const clone = <T,>(value: T): T => JSON.parse(JSON.stringify(value));
const dateMYT = (offset = 0) => new Date(Date.now() + 8 * 3600000 + offset * 86400000).toISOString().slice(0, 10);
const timeMYT = (value: any) => { if (!value) return 'Not recorded'; const d = new Date(value); return Number.isNaN(d.getTime()) ? String(value) : d.toLocaleString('en-MY', { timeZone: 'Asia/Kuala_Lumpur', dateStyle: 'medium', timeStyle: 'short' }) + ' MYT'; };
const priority = (value: any) => typeof value === 'number' && PRIORITIES[value] ? PRIORITIES[value] : value ?? 'Not assigned';
function selectSource(p: WorkspaceProps, table: string, id: string) {
  if (['insurance_cases', 'insurance_checks', 'insurance_claims'].includes(table) && id && p.canOpenWorkspace('insurance')) {
    p.onNavigate('insurance', table === 'insurance_cases' ? id : table + ':' + id);
    return;
  }
  const page = SOURCE_PAGES[table] || 'journey';
  if (!id || !p.canOpenWorkspace(page)) return;
  if (page === 'activity') {
    p.onNavigate(page, `workflow_events:${id}`);
    return;
  }
  const selection: Record<string, string> = { alerts: 'alert', forecasts: 'forecast', appointments: 'appointment', lab_results: 'lab request', labs: 'lab request', pharmacy_checks: 'pharmacy check', pharmacy_collections: 'pharmacy collection', handovers: 'handover' };
  if (table === 'handover_tasks') {
    const task = rows(p, 'handover_tasks').find(t => t.task_id === id);
    if (!task) return;
    sessionStorage.setItem(`hwa:draft:${scoped(p, `handover-task:${task.handover_id}`)}`, JSON.stringify(id));
    table = 'handovers'; id = task.handover_id;
  } else if (table === 'handovers') {
    sessionStorage.removeItem(`hwa:draft:${scoped(p, `handover-task:${id}`)}`);
  }
  if (table === 'schedule_priority_proposals') {
    const proposal = rows(p, 'schedule_priority_proposals').find(q => q.proposal_id === id);
    if (!proposal) return;
    sessionStorage.setItem(scoped(p, `priority-target:${proposal.appointment_id}`), id);
    table = 'appointments'; id = proposal.appointment_id;
  } else if (table === 'appointments') {
    sessionStorage.removeItem(scoped(p, `priority-target:${id}`));
  }
  if (selection[table]) {
    sessionStorage.setItem(`hwa:draft:${scoped(p, `selection:${selection[table]}`)}`, JSON.stringify(id));
    sessionStorage.setItem(scoped(p, `source-target:${selection[table]}`), id);
  }
  const initialTabs: Record<string, [string, string]> = { alerts: ['Observations', 'Alerts & review'], appointments: ['Scheduling', 'Appointments & decisions'], lab_results: ['labs', 'Requests'], labs: ['labs', 'Requests'], pharmacy_checks: ['pharmacy', 'Results & history'], pharmacy_collections: ['pharmacy', 'Collection status'] };
  if (initialTabs[table]) { const [name, tab] = initialTabs[table]; sessionStorage.setItem(`hwa:draft:${scoped(p, `tab:${name}`)}`, JSON.stringify(tab)); }
  if (table === 'handovers') { sessionStorage.setItem(`hwa:draft:${scoped(p, 'tab:Handovers')}`, JSON.stringify('Handovers & progress')); sessionStorage.setItem(`hwa:draft:${scoped(p, 'handover-queue')}`, JSON.stringify('All handovers')); }
  window.dispatchEvent(new Event('hwa:source-selection'));
  p.onNavigate(page);
}

function Tabs({ p, name, choices, actions, children }: {
  p: WorkspaceProps;
  name: string;
  choices: string[];
  actions?: (tab: string) => ReactNode;
  children: (tab: string, select: (value: string) => void) => ReactNode;
}) {
  const [value, setValue] = useDraft(scoped(p, `tab:${name}`), choices[0]);
  useEffect(() => { const update = () => { const saved = sessionStorage.getItem(`hwa:draft:${scoped(p, `tab:${name}`)}`); if (saved) setValue(parse(saved, choices[0])); }; window.addEventListener('hwa:source-selection', update); return () => window.removeEventListener('hwa:source-selection', update); }, [p.actor.username, p.actor.role, name]);
  const tab = choices.includes(value) ? value : choices[0];
  const controls = actions?.(tab);
  const tabs = <div className="tabs" role="tablist" aria-label={`${name} views`}>
    {choices.map(item => <button type="button" role="tab" aria-selected={item === tab}
      className={item === tab ? 'active' : ''} key={item} onClick={() => setValue(item)}>{item}</button>)}
  </div>;
  return <>{actions ? <div className="tabs-with-actions">{tabs}
    {controls && <div className="tab-actions">{controls}</div>}
  </div> : tabs}
    <div role="tabpanel">{children(tab, setValue)}</div>
  </>;
}
function selectedActiveVisit(p: WorkspaceProps) {
  const visit = selectedFormEncounter(p);
  return visit && encounterIsActive(visit) ? visit : undefined;
}
const selectedFormEncounter = (p: WorkspaceProps) => p.encounterExplicitlySelected === false
  ? undefined
  : rows(p, 'encounters').find(encounter => encounter.encounter_id === p.encounterId);
const encounterIsActive = (encounter: Row) => encounter.status === 'open' && encounter.patient_status === 'active';
function VisitRequired({ visit, manual = false }: { visit?: Row; manual?: boolean }) {
  const guidance = `Select ${manual ? 'an open manual visit for an active patient' : 'an open visit for an active patient'} under Patient visit.`;
  const reason = visit?.status === 'closed' ? 'This visit is closed.'
    : visit && visit.patient_status !== 'active' ? 'This patient is not active.'
    : manual && visit?.is_simulation ? 'This is a simulation visit.' : '';
  return <p className="notice">{reason ? `${reason} ${guidance}` : guidance}</p>;
}
type RecordListProps = { p: WorkspaceProps; name: string; data: Row[]; id: string; children: (r: Row) => ReactNode };

function subscribeToSourceTarget(update: () => void) {
  window.addEventListener('hwa:source-selection', update);
  window.addEventListener('hwa:source-released', update);
  return () => {
    window.removeEventListener('hwa:source-selection', update);
    window.removeEventListener('hwa:source-released', update);
  };
}
function useRecordSelection({ p, name, data, id }: Omit<RecordListProps, 'children'>) {
  const [selected, setSelected] = useDraft<string | null>(scoped(p, `selection:${name}`), data[0]?.[id] || '');
  const targetKey = scoped(p, `source-target:${name}`);
  const pinned = useSyncExternalStore(subscribeToSourceTarget, () => sessionStorage.getItem(targetKey));
  useEffect(() => { if (!pinned && data.length && !data.some(r => r[id] === selected)) setSelected(data[0][id]); }, [data, id, selected, pinned]);
  useEffect(() => { const update = () => { const saved = sessionStorage.getItem(`hwa:draft:${scoped(p, `selection:${name}`)}`); if (saved) setSelected(parse(saved, '')); }; window.addEventListener('hwa:source-selection', update); return () => window.removeEventListener('hwa:source-selection', update); }, [p.actor.username, p.actor.role, name]);
  const row = data.find(r => r[id] === (pinned || selected)) || (pinned ? undefined : data[0]);
  const select = (value: string | null) => {
    if (pinned) {
      sessionStorage.removeItem(targetKey);
      if (name === 'appointment') sessionStorage.removeItem(scoped(p, `priority-target:${pinned}`));
      window.dispatchEvent(new Event('hwa:source-released'));
    }
    setSelected(value);
  };
  return { row, pinned, select };
}

function RecordPicker({ p, name, data, id, label, children }: RecordListProps & { label: (r: Row) => string }) {
  const { row, pinned, select } = useRecordSelection({ p, name, data, id });
  return data.length || pinned ? <><Field label={`Inspect ${name}`}><select value={row?.[id] || ''} onChange={e => select(e.target.value)}>
    {!row && <option value="">Select another record</option>}{data.map(r => <option key={r[id]} value={r[id]}>{label(r)}{r.is_simulation ? ' · Simulation' : ''}</option>)}</select></Field>
    {row ? <div key={row[id]}>{children(row)}</div> : <p className="notice">The linked {name} is unavailable in this selection.</p>}</> : <div className="notice">No saved {name} records for this selection.</div>;
}

function RecordBrowser({ p, name, data, id, showAll, heading, overview, summary, children }: Omit<RecordListProps, 'children'> & {
  showAll: boolean; heading: (record: Row, visit: string) => ReactNode; overview: (record: Row) => ReactNode;
  summary: (record: Row, visit: string) => ReactNode;
  children: (record: Row, changed: boolean) => ReactNode;
}) {
  const { row, pinned, select } = useRecordSelection({ p, name, data, id });
  const [inline, setInline] = useState(() => window.matchMedia('(max-width: 1040px)').matches);
  useEffect(() => {
    const media = window.matchMedia('(max-width: 1040px)');
    const update = () => setInline(media.matches);
    update();
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, []);
  const reviewLabel = name === 'alert' ? 'Alert' : name === 'appointment' ? 'Appointment' : undefined;
  const reviewRow = reviewLabel ? row : undefined;
  const [reviewed, setReviewed] = useState(reviewRow);
  if (reviewRow?.[id] !== reviewed?.[id]) setReviewed(reviewRow);
  const displayed = reviewed ?? row;
  const selectedId = row?.[id];
  const changed = displayed?.revision !== row?.revision || displayed?._reviewKey !== row?._reviewKey;
  const Icon = name === 'alert' ? PulseIcon : name === 'appointment' ? CalendarDays : ChartNoAxesColumn;
  const listName = name === 'forecast' ? 'Forecast timeline' : name === 'appointment' ? 'Appointment queue' : 'Alert queue';
  useEffect(() => {
    if (!selectedId) return;
    const button = document.getElementById(`${name}-heading-${selectedId}`);
    if (pinned === selectedId) button?.focus();
    else if (!inline && button) {
      const list = button.closest('ul');
      if (list) {
        const bounds = list.getBoundingClientRect();
        const item = button.getBoundingClientRect();
        if (item.top < bounds.top) list.scrollTop += item.top - bounds.top;
        else if (item.bottom > bounds.bottom) list.scrollTop += item.bottom - bounds.bottom;
      }
    }
  }, [name, selectedId, pinned, inline]);
  const visits = new Map(showAll ? visitChoices(rows(p, 'encounters')).map(v => [v.id, v.label]) : []);
  const visit = (record: Row) => visits.get(record.encounter_id) ||
    (showAll ? [record.patient_id, record.encounter_id].filter(Boolean).join(' · ') : record.patient_id);
  const source = name === 'forecast' ? displayed?.source_event_id : displayed?.current_observation_id ||
    (displayed?.forecast_prediction_id && parse(displayed.evidence)?.source_event_id);
  const readings = source ? rows(p, 'observations').filter(r => r.batch_event_id === source &&
    r.patient_id === displayed?.patient_id && r.encounter_id === displayed?.encounter_id) : [];
  const card = displayed && row && <article className={`review-card review-card-${name}`} key={selectedId}
    id={`${name}-details-${selectedId}`} aria-labelledby={`${name}-title-${selectedId}`}>
    <header className="review-card-header" id={`${name}-title-${selectedId}`}>
      <span className="review-card-icon" aria-hidden="true"><Icon /></span>
      <div>{heading(displayed, visit(displayed))}</div>
    </header>
    {overview(displayed)}
    {readings.length > 0 && <section className="review-card-readings"><h4>Recorded readings</h4><ReadingValues readings={readings} /></section>}
    <div className="review-card-details">
      {reviewLabel && <ReviewRevision label={reviewLabel} saved={displayed} row={row} changed={changed} refresh={() => setReviewed(row)} />}
      <div key={displayed._reviewKey ?? displayed.revision}>{children(displayed, changed)}</div>
    </div>
  </article>;
  return <>
    <p className="review-record-count">{data.length} {name}{data.length === 1 ? '' : 's'}</p>
    {pinned && !row ? <p className="notice">The linked {name} is unavailable in this selection.</p>
      : !data.length && <p className="notice">No saved {name} records for this selection.</p>}
    {!!data.length && <div className="review-browser">
      <ul className="review-record-list" aria-label={listName}>
        {data.map((record, index) => {
          const key = record[id];
          const active = key === selectedId;
          return <li key={key}><button type="button" className="review-record-row" id={`${name}-heading-${key}`}
            aria-expanded={active} aria-controls={active ? `${name}-details-${key}` : undefined}
            onClick={() => select(key)} onKeyDown={event => {
              const target = { Home: 0, End: data.length - 1, ArrowDown: Math.min(index + 1, data.length - 1), ArrowUp: Math.max(index - 1, 0) }[event.key];
              if (target === undefined) return;
              event.preventDefault();
              document.getElementById(`${name}-heading-${data[target][id]}`)?.focus();
            }}>
            {summary(record, showAll ? visit(record) : '')}
          </button>{inline && active && card}</li>;
        })}
      </ul>
      {!inline && card}
    </div>}
  </>;
}
function FrozenReview({ row, label, children }: { row: Row; label: string; children: (saved: Row) => ReactNode }) {
  const [saved, setSaved] = useState(() => clone(row));
  return <><ReviewRevision row={row} saved={saved} label={label} refresh={() => setSaved(clone(row))} />
    <div key={saved.revision}>{children(saved)}</div></>;
}
function ReviewRevision({ row, saved, label, refresh, changed = row.revision !== saved.revision }: { row: Row; saved: Row; label: string; refresh: () => void; changed?: boolean }) {
  return <><div className="revision-strip"><span>{label} · Reviewed revision {saved.revision}</span><button type="button" className="button secondary" onClick={refresh}>Review latest record</button></div>
    {changed && <div className="notice">This record changed after you opened it. Review the latest record before making a new decision.</div>}
  </>;
}
function History({ p, name, rows: data, columns }: { p: WorkspaceProps; name: string; rows: Row[]; columns?: string[] }) { return <Panel title={name}><DateFilter storageKey={scoped(p, `dates:${p.page}:${name}`)} rows={data}>{filtered => <Records rows={filtered} columns={columns || (data[0] ? Object.keys(data[0]).filter(k => !k.startsWith('_')) : undefined)} />}</DateFilter></Panel>; }
function useVisitScope(p: WorkspaceProps) {
  const [all, setAll] = useDraft(scoped(p, `all:${p.page}`), false);
  const showAll = all || !p.encounterId;
  const filter = (data: Row[]) => showAll ? data : data.filter(row => row.encounter_id === p.encounterId);
  return { showAll, setAll, filter };
}

function VisitScope({ showAll, setAll, hasVisit = true }: {
  showAll: boolean;
  setAll: (all: boolean) => void;
  hasVisit?: boolean;
}) {
  return <div className="segmented visit-scope" role="group" aria-label="Visit scope">
    <button type="button" disabled={!hasVisit} aria-pressed={!showAll} onClick={() => setAll(false)}>This visit</button>
    <button type="button" aria-pressed={showAll} onClick={() => setAll(true)}>All visits</button>
  </div>;
}
function ResourceFields({ value, set }: { value: { resource: string; date: string; time: string }; set: (patch: Row) => void }) {
  return <div className="grid-3"><Field label="Resource"><select value={value.resource} onChange={e => set({ resource: e.target.value })}>{Object.entries(RESOURCES).map(([id, label]) => <option value={id} key={id}>{label}</option>)}</select></Field>
    <Field label="Date (Malaysia time)"><input type="date" required value={value.date} min={dateMYT()} max={dateMYT(30)} onChange={e => set({ date: e.target.value })} /></Field>
    <Field label="Start time (Malaysia time)"><select value={value.time} onChange={e => set({ time: e.target.value })}>{TIMES.map(t => <option key={t}>{t}</option>)}</select></Field></div>;
}
function PrioritySelect({ value, onChange, numeric = false }: { value: any; onChange: (v: any) => void; numeric?: boolean }) { return <select value={value} onChange={e => onChange(numeric ? Number(e.target.value) : e.target.value)}>{PRIORITIES.map((v, i) => <option key={v} value={numeric ? i : v}>{v[0].toUpperCase() + v.slice(1)}</option>)}</select>; }
function Reason({ value, onChange }: { value: string; onChange: (v: string) => void }) { return <Field label="Staff reason"><textarea required maxLength={500} value={value} onChange={e => onChange(e.target.value)} rows={3} /></Field>; }
function ReadOnly({ p, roles, children }: { p: WorkspaceProps; roles: string[]; children: ReactNode }) { return can(p, roles) ? children : <div className="notice">Your {p.actor.role} role can inspect saved records. This action requires {roles.filter(r => r !== 'admin').join(' or ')} staff or an administrator.</div>; }

function AgeInput({ value, onChange, label = 'Age (years)' }: { value: string; onChange: (value: string) => void; label?: string }) {
  return <Field label={label}><input type="number" min="0" max={Number.MAX_SAFE_INTEGER} step="1" placeholder="Unknown" value={value} onChange={e => onChange(e.target.value)} /></Field>;
}

function StartVisit({ p, visit }: { p: WorkspaceProps; visit: Row }) {
  const [age, setAge] = useDraft(scoped(p, encounterFormKey('return-visit-age', visit)), '');
  const cmd = useOperation(p, 'start-visit', 'start_visit', 'event_id', visit);
  return <Panel title="Return visit">
    <p>{visit.display_name} · {visit.patient_id}</p>
    <CommandForm cmd={cmd} label="Start visit" onSubmit={() => cmd.submit(
      { patient_id: visit.patient_id, age_years: age === '' ? null : Number(age) },
      result => {
        if (result?.encounter_id) void (p.onCreatedEncounter || p.onEncounter)(result.encounter_id);
      },
    )}>
      <AgeInput value={age} onChange={setAge} label="Visit age (years)" />
    </CommandForm>
  </Panel>;
}

function Patients(p: WorkspaceProps) {
  const [draft, setDraft] = useDraft(scoped(p, 'registration'), { patient_id: '', display_name: '', age_years: '' });
  const cmd = useOperation(p, 'first-visit', 'register_first_visit', 'event_id');
  const encounters = rows(p, 'encounters');
  const selected = encounters.find(e => e.encounter_id === p.encounterId);
  const existing = rows(p, 'patients').find(patient => patient.patient_id === draft.patient_id);
  function newRegistration() {
    cmd.reset();
    setDraft({ patient_id: '', display_name: '', age_years: '' });
  }
  function register() {
    const age = draft.age_years ?? '';
    cmd.submit(
      { patient_id: draft.patient_id, display_name: draft.display_name, age_years: age === '' ? null : Number(age) },
      result => {
        if (result?.encounter_id) void (p.onCreatedEncounter || p.onEncounter)(result.encounter_id);
      },
    );
  }
  return <div className="staff-stack"><ReadOnly p={p} roles={['admin', 'nurse']}><Panel title="Register a synthetic patient">
    {existing && !cmd.locked && <p>Patient ID already exists. Select their record to start a return visit.</p>}
    <CommandForm cmd={{ ...cmd, reset: newRegistration }} label="Save registration" newLabel="New registration" onSubmit={register} submitDisabled={Boolean(existing && !cmd.locked)}>
      <div className="grid-2">{[['patient_id', 'Patient ID'], ['display_name', 'Synthetic display name']].map(([key, label]) => <Field label={label} key={key}><input required value={draft[key as keyof typeof draft]} onChange={e => setDraft({ ...draft, [key]: e.target.value })} /></Field>)}
        <AgeInput value={draft.age_years ?? ''} onChange={age_years => setDraft({ ...draft, age_years })} />
      </div>
    </CommandForm></Panel>
    {selected?.patient_status === 'active' && !selected.is_simulation && <StartVisit key={selected.encounter_id} p={p} visit={selected} />}
    </ReadOnly>
    <History p={p} name="Patient records" rows={rows(p, 'patients')} columns={['patient_id', 'display_name', 'status', 'created_at']} />
    <History p={p} name={selected ? `Visits for ${selected.display_name}` : 'Visits'} rows={selected ? encounters.filter(e => e.patient_id === selected.patient_id) : encounters} columns={['patient_id', 'display_name', 'age_years', 'status', 'started_at']} /></div>;
}

function EncounterAgeForm({ p, encounter }: { p: WorkspaceProps; encounter: Row }) {
  const key = `encounter-age:${encounter.encounter_id}`;
  const latest = { age: encounter.age_years == null ? '' : String(encounter.age_years), reason: '', revision: encounter.age_revision ?? 0 };
  const [edited, setEdited] = useDraft<typeof latest | null>(scoped(p, key), null);
  const draft = edited ?? latest;
  const cmd = useOperation(p, key, 'set_encounter_age', 'command_id');
  const changed = !cmd.done && (cmd.payload?.expected_revision ?? draft.revision) !== latest.revision;
  const needsReview = changed && !cmd.locked;
  function reviewAge() {
    cmd.reset();
    setEdited(changed ? { ...draft, revision: latest.revision } : null);
  }
  function save() {
    if (needsReview) return;
    void cmd.submit({
      encounter_id: encounter.encounter_id,
      age_years: draft.age === '' ? null : Number(draft.age),
      expected_revision: draft.revision,
      reason: draft.reason,
    });
  }
  return <details className="evidence"><summary>{encounter.age_years == null ? 'Confirm age' : 'Correct age'}</summary>
    <p className="muted">The saved age applies to new observation sets.</p>
    {changed && <div className="notice" role="status">The saved age changed. Review the registered age above before submitting a new correction.</div>}
    <CommandForm cmd={{ ...cmd, reset: reviewAge }} label="Save encounter age" newLabel={changed ? 'Review latest age' : 'New age change'} disabled={needsReview} onSubmit={save}>
      <AgeInput value={draft.age} onChange={age => setEdited({ ...draft, age })} />
      <Reason value={draft.reason} onChange={reason => setEdited({ ...draft, reason })} />
    </CommandForm>
  </details>;
}

function ObservationEntry(p: WorkspaceProps) {
  const selected = selectedFormEncounter(p);
  const encounter = selected && !selected.is_simulation && encounterIsActive(selected) ? selected : undefined;
  const age = encounter?.age_years;
  return <Panel title="Enter synthetic observations"><ReadOnly p={p} roles={['admin', 'nurse']}>
    {encounter ? <>
      <p>Registered age <strong>{age == null ? 'Unknown' : `${age} years`}</strong></p>
      {age == null && <p className="notice">{AGE_ISSUES.missing}</p>}
      {age != null && (age < 18 || age > 90) && <p className="notice">{AGE_ISSUES.outside_pilot_population}</p>}
      <EncounterAgeForm key={`age:${encounter.encounter_id}`} p={p} encounter={encounter} />
      <ObservationForm key={encounter.encounter_id} p={p} encounter={encounter} />
    </> : <VisitRequired visit={selected} manual />}
  </ReadOnly></Panel>;
}

function ObservationForm({ p, encounter }: { p: WorkspaceProps; encounter: Row }) {
  const key = `observations:${encounter.encounter_id}`;
  const initial: Row = { ...Object.fromEntries(FEATURES.map(f => [f[0], f[2]])), consciousness: 'alert', supplemental_oxygen: false, age_minutes: 0, statuses: {} };
  const [draft, setDraft] = useDraft<Row>(scoped(p, key), initial);
  const cmd = useOperation(p, key, 'submit_observations', 'event_id');
  const patch = (v: Row) => setDraft({ ...draft, ...v });
  const status = (key: string) => draft.statuses[key] || 'valid';
  function submit() {
    const observed = new Date(new Date(cmd.startedAt).getTime() - Number(draft.age_minutes) * 60000).toISOString();
    const keys = [...FEATURES.map(f => f[0]), 'consciousness', 'supplemental_oxygen'];
    const snapshot = { ...Object.fromEntries(keys.map(key => [key, status(key) === 'missing' ? null : draft[key]])), patient_id: encounter.patient_id, encounter_id: encounter.encounter_id, synthetic: true, pregnancy_status: 'not_pregnant', spo2_scale: 'scale_1', prediction_time: cmd.startedAt,
      observation_meta: Object.fromEntries(keys.map(key => [key, { observed_at: observed, available_at: observed, status: status(key) }])) };
    cmd.submit({ snapshot });
  }
  const statusControl = (key: string) => <select aria-label={`${key.replaceAll('_', ' ')} reading status`} value={status(key)} onChange={e => patch({ statuses: { ...draft.statuses, [key]: e.target.value } })}><option value="valid">Valid reading</option><option value="missing">Unavailable</option><option value="invalid">Invalid reading</option></select>;
  return <CommandForm cmd={cmd} label="Submit observations" newLabel="New observation set" onSubmit={submit}>
    <div className="grid-3">{FEATURES.map(([key, label, , min, max]) => <Field key={key} label={label}><input type="number" required={status(key) !== 'missing'} min={min} max={max} step={key === 'temperature_c' ? '.1' : '1'} value={draft[key]} disabled={status(key) === 'missing'} onChange={e => patch({ [key]: Number(e.target.value) })} />{statusControl(key)}</Field>)}
    <Field label="Consciousness"><select value={draft.consciousness} onChange={e => patch({ consciousness: e.target.value })}>{['alert', 'new_confusion', 'voice', 'pain', 'unresponsive'].map(v => <option value={v} key={v}>{v.replaceAll('_', ' ')}</option>)}</select>{statusControl('consciousness')}</Field>
    <Field label="Supplemental oxygen"><label className="check"><input type="checkbox" checked={draft.supplemental_oxygen} onChange={e => patch({ supplemental_oxygen: e.target.checked })} />Recorded as supplied</label>{statusControl('supplemental_oxygen')}</Field>
    <Field label="Reading age at draft creation (minutes)"><input type="number" min="0" max="120" required value={draft.age_minutes} onChange={e => patch({ age_minutes: Number(e.target.value) })} /></Field></div>
    <p className="muted">Not pregnant · oxygen saturation Scale 1. Draft time {timeMYT(cmd.startedAt)}. Freshness is checked by the worker.</p>
  </CommandForm>;
}

function ReviewAppointment({ p, alert }: { p: WorkspaceProps; alert: Row }) {
  const linked = rows(p, 'appointments').filter(a => a.source_alert_id === alert.alert_id);
  const existing = linked.find(a => a.status !== 'cancelled');
  const current = rows(p, 'alerts').find(row => row.alert_id === alert.alert_id) ?? alert;
  const newerObservation = current.latest_observation_id && current.latest_observation_id !== current.current_observation_id
    ? current.latest_observation_id
    : null;
  const [acknowledgedObservation, setAcknowledgedObservation] = useState<string | null>(null);
  const [draft, setDraft] = useDraft(scoped(p, `review-appointment:${alert.alert_id}:${linked.length}`), { resource: 'review_room_a', date: dateMYT(1), time: '09:00', reason: 'Follow-up appointment after staff urgency review' });
  const cmd = useOperation(p, `review-appointment:${alert.alert_id}:${linked.length}:${alert.revision}`, 'request_review_appointment', 'event_id');
  if (existing) return <Panel title="Linked review appointment"><p><Status value={existing.status} /> · {priority(existing.priority)} queue · {timeMYT(existing.slot)}</p><p className="muted">Requested by {existing.requested_by} · Booking owner {existing.owner || 'Not confirmed'}</p><button type="button" className="button secondary" onClick={() => { p.onEncounter(existing.encounter_id); sessionStorage.setItem(`hwa:draft:${scoped(p, 'tab:Scheduling')}`, JSON.stringify('Appointments & decisions')); selectSource(p, 'appointments', existing.appointment_id); }}>Open linked appointment</button><Evidence value={{ appointment_id: existing.appointment_id, source_alert_id: existing.source_alert_id, source_decision_id: existing.source_decision_id, reviewed_priority: existing.reviewed_priority }} title="Review source links" /></Panel>;
  if (alert.kind !== 'urgency' || alert.status !== 'resolved' || !alert.staff_urgency || !active(p).some(e => e.encounter_id === alert.encounter_id)) return null;
  if (p.page === 'scheduling' && selectedActiveVisit(p)?.encounter_id !== alert.encounter_id) {
    return <p className="notice">Select this review’s visit under Patient visit to arrange its follow-up.</p>;
  }
  if (!cmd.locked && newerObservation && current.historical_followup_allowed === false) {
    return <Panel title="Arrange review appointment"><div className="notice">Select a fresh staff review to arrange this appointment.</div></Panel>;
  }
  return <ReadOnly p={p} roles={['admin', 'nurse', 'scheduler']}><Panel title="Arrange review appointment"><p>Reviewed staff priority: <strong>{alert.staff_urgency}</strong>. The Scheduler Agent proposes a slot; staff confirm the booking separately.</p>
    {current.decision_at && <p className="muted">Staff decision recorded {timeMYT(current.decision_at)}</p>}
    {newerObservation && <div className="notice">Newer observations were saved {timeMYT(current.latest_observation_at)}. This follow-up uses the earlier staff decision.</div>}
    {newerObservation && <label className="check"><input type="checkbox" disabled={cmd.locked} checked={acknowledgedObservation === newerObservation} onChange={e => setAcknowledgedObservation(e.target.checked ? newerObservation : null)} />I acknowledge the newer observations and want to use this earlier staff decision</label>}
    <CommandForm cmd={cmd} label="Arrange review appointment"
      disabled={!cmd.locked && Boolean(newerObservation && acknowledgedObservation !== newerObservation)}
      onSubmit={() => {
        if (!cmd.locked && newerObservation && acknowledgedObservation !== newerObservation) return;
        void cmd.submit({
          alert_id: alert.alert_id, expected_revision: alert.revision, resource: draft.resource,
          slot: `${draft.date}T${draft.time}:00+08:00`, reason: draft.reason,
          ...(newerObservation ? { acknowledged_observation_id: acknowledgedObservation } : {}),
        });
      }}>
      <ResourceFields value={draft} set={v => setDraft({ ...draft, ...v })} /><Reason value={draft.reason} onChange={reason => setDraft({ ...draft, reason })} /></CommandForm></Panel></ReadOnly>;
}
function AlertDecision({ p, alert }: { p: WorkspaceProps; alert: Row }) {
  const [draft, setDraft] = useDraft(scoped(p, `review:${alert.alert_id}`), { decision: 'confirmed', urgency: 'low', reason: '' });
  const ack = useOperation(p, `ack:${alert.alert_id}:${alert.revision}`, 'acknowledge_alert');
  const cmd = useOperation(p, `decision:${alert.alert_id}:${alert.revision}`, 'decide_alert', 'decision_id');
  if (alert.status === 'resolved') return <ReviewAppointment p={p} alert={alert} />;
  if (!can(p, ['admin', 'nurse'])) return <div className="notice">A nurse or administrator reviews this advisory.</div>;
  const live = rows(p, 'alerts').find(row => row.alert_id === alert.alert_id) || alert;
  const freshness = live.review_freshness;
  const notices: Record<string, string> = {
    pending: 'New observations are awaiting assessment.',
    failed: 'Assessment of the latest observations failed.',
    superseded: 'New observations superseded this assessment.',
  };
  const freshnessNotice = notices[freshness];
  const notice = freshnessNotice && <div className="notice">{freshnessNotice}</div>;
  if (live.revision !== alert.revision) return notice || null;
  if (alert.status === 'open' && freshness !== 'superseded') {
    return notice || <CommandForm cmd={ack} label="Acknowledge and take ownership" newLabel="Reset acknowledgement" onSubmit={() => ack.submit({ alert_id: alert.alert_id, expected_revision: alert.revision })} />;
  }
  if (alert.status === 'acknowledged' && alert.owner !== p.actor.username) return <>{notice}<div className="notice">This alert belongs to {alert.owner}. Only its owner can record the staff decision.</div></>;
  const canAssignPriority = alert.kind === 'urgency' && !freshnessNotice;
  const decision = canAssignPriority ? draft.decision : 'rejected';
  return <>{notice}<CommandForm cmd={cmd} label={freshnessNotice ? 'Close without priority' : 'Save staff decision'} newLabel="New review command" onSubmit={() => cmd.submit({ alert_id: alert.alert_id, expected_revision: alert.revision, decision, urgency: decision === 'confirmed' ? alert.urgency : decision === 'overridden' ? draft.urgency : null, reason: draft.reason })}>
    {canAssignPriority ? <div className="grid-2"><Field label="Staff decision"><select value={draft.decision} onChange={e => setDraft({ ...draft, decision: e.target.value })}><option value="confirmed">Confirm recommendation</option><option value="overridden">Override priority</option><option value="rejected">Close without priority</option></select></Field>{decision === 'overridden' && <Field label="Explicit staff priority"><PrioritySelect value={draft.urgency} onChange={urgency => setDraft({ ...draft, urgency })} /></Field>}</div> : !freshnessNotice && <div className="notice">Close after reviewing the unavailable assessment or future forecast. This review does not assign current urgency.</div>}
    <Reason value={draft.reason} onChange={reason => setDraft({ ...draft, reason })} /></CommandForm></>;
}

function ForecastWindow({ row, simulationTime }: { row: Row; simulationTime?: string | null }) {
  const end = forecastWindowEnd(row.prediction_as_of, row.horizon_minutes);
  const ended = useForecastWindowEnded(end, simulationTime);
  return <>
    <p className="muted">{end ? <>Prediction window {timeMYT(row.prediction_as_of)} to {timeMYT(end)}</> : <>Prediction as of {timeMYT(row.prediction_as_of)} · Window end unavailable</>}</p>
    <div aria-live="polite">{ended === null ? <p className="muted">Simulation clock unavailable. Forecast expiry is unknown.</p> : ended && <p className="muted">Historical forecast. This prediction window has ended.</p>}</div>
  </>;
}

function ForecastReviewContext({ p, alert, evidence }: { p: WorkspaceProps; alert: Row; evidence: Row }) {
  const sameEncounter = (row: Row) => row.encounter_id === alert.encounter_id && row.patient_id === alert.patient_id;
  const simulationTime = forecastSimulationTime(rows(p, 'encounters'), alert);
  // The snapshot lists saved forecasts and current assessments newest first.
  const forecasts = rows(p, 'forecasts').filter(sameEncounter);
  const original = forecasts.find(row => row.forecast_prediction_id === alert.forecast_prediction_id);
  const trigger = original || evidence;
  const latest = forecasts.find(row => (!trigger.endpoint_version || row.endpoint_version === trigger.endpoint_version)
    && (!trigger.horizon_minutes || row.horizon_minutes === trigger.horizon_minutes));
  const assessment = rows(p, 'predictions').find(sameEncounter);
  const current = parse(assessment?.explanation) || {};
  const latestReady = latest?.prediction_status === 'ready' && latest.probability != null;
  const latestEvidence = parse(latest?.evidence);
  const latestReason = ageIssueMessage(latestEvidence.reference) || FORECAST_REASONS[latestEvidence.reason];

  return <div className="forecast-review-context">
    <div className="grid-2">
      <section>
        <h3>Triggering forecast</h3>
        <p>Forecast score <strong>{forecastScore(trigger.probability)}</strong>{trigger.threshold != null && <> · Review threshold {forecastThreshold(trigger.threshold)}</>}</p>
        <ForecastWindow row={trigger} simulationTime={simulationTime} />
        <p>Reference urgency at trigger <strong>{evidence.reference?.urgency_label || 'Incomplete'}</strong></p>
        {original && p.canOpenWorkspace('forecasts') && <button type="button" className="button secondary" onClick={() => { p.onEncounter(alert.encounter_id); selectSource(p, 'forecasts', alert.forecast_prediction_id); }}>Open triggering forecast</button>}
      </section>
      <section>
        <h3>Latest saved forecast</h3>
        {!latest ? <p>No forecast record available for this encounter.</p>
          : latest.forecast_prediction_id === alert.forecast_prediction_id ? <p>Same saved record as the triggering forecast.</p>
          : latestReady ? <>
            <p>Forecast score <strong data-fsv-evidence="latest-saved-score" data-fsv-prediction={latest.forecast_prediction_id}
              data-fsv-source={latest.source_event_id}>{forecastScore(latest.probability)}</strong> · {latest.probability >= latest.threshold ? 'Reached' : 'Below'} {forecastThreshold(latest.threshold)} review threshold</p>
            <ForecastWindow row={latest} simulationTime={simulationTime} />
          </> : <>
            <p><strong>{forecastStatus(latest.prediction_status)}</strong></p>
            <p className="muted">As of {timeMYT(latest.prediction_as_of)}{latestReason && <> · {latestReason}</>}</p>
          </>}
      </section>
    </div>
    <section>
      <h3>Latest urgency assessment</h3>
      {assessment ? <>
        <p>Model <strong>{current.urgency_label || assessment.urgency || 'Unavailable'}</strong> · Reference rule <strong>{current.reference_rule_explanation?.urgency_label || 'Incomplete'}</strong></p>
        <p className="muted">Assessed {timeMYT(current.evaluated_at || assessment.created_at)}</p>
      </> : <p>No current urgency assessment available for this encounter.</p>}
    </section>
  </div>;
}

function staffOutcome(decision?: Row) {
  if (!decision) return '';
  if (decision.decision === 'rejected') return 'Closed without assigning a priority';
  const priority = decision.new_value ? ` · ${decision.new_value}` : '';
  if (decision.decision === 'confirmed') return 'Staff confirmed priority' + priority;
  if (decision.decision === 'overridden') return 'Staff changed priority' + priority;
  return 'Staff decision recorded';
}

function alertTitle(alert: Row) {
  const urgency = alert.urgency ? alert.urgency[0].toUpperCase() + alert.urgency.slice(1) : '';
  const type = alert.forecast_prediction_id ? 'Forecast review' : alert.kind === 'urgency' ? `${urgency || 'Urgency'} advisory` : 'Assessment review';
  return type + (alert.kind !== 'urgency' && urgency ? ` · ${urgency}` : '');
}
function AlertHeading({ alert, visit, decision }: { alert: Row; visit: string; decision?: Row }) {
  const next = alert.status === 'resolved' ? staffOutcome(decision) : alert.required_action;
  return <>
    <div className="review-card-title-line"><h3>{alertTitle(alert)}</h3><Status value={alert.status} /></div>
    <p>{visit} · {timeMYT(alert.created_at)}</p>
    <p>Owner · {alert.owner || 'Unassigned'}</p>
    {next && <p className="review-card-next">{next}</p>}
  </>;
}

function probabilityLabel(value: number) {
  if (value > 0 && value < 0.001) return '<0.1%';
  if (value < 1 && value > 0.999) return '>99.9%';
  return new Intl.NumberFormat('en-MY', { style: 'percent', maximumFractionDigits: 1 }).format(value);
}

function AlertOverview({ row }: { row: Row }) {
  const evidence = parse(row.evidence) || {};
  if (row.forecast_prediction_id) return <ForecastMetrics row={evidence} />;
  const probabilities = evidence.probabilities;
  return <section className="card-model-output"><h4>Urgency scores</h4>
    {probabilities && PRIORITIES.some(key => Number.isFinite(probabilities[key])) ? <dl className="urgency-probabilities">
      {PRIORITIES.map(key => {
        const value = probabilities[key];
        const valid = Number.isFinite(value) && value >= 0 && value <= 1;
        return <div key={key}><dt>{key}</dt><dd>{valid ? probabilityLabel(value) : 'Unavailable'}</dd>
          <span className="probability-track" aria-hidden="true"><i style={{ width: valid ? `${value * 100}%` : 0 }} /></span></div>;
      })}
    </dl> : <p>No urgency scores recorded.</p>}
  </section>;
}

function AlertDetails({ p, alert, controls }: { p: WorkspaceProps; alert: Row; controls?: ReactNode }) {
  const evidence = parse(alert.evidence) || {};
  const future = Boolean(alert.forecast_prediction_id);
  const reference = future ? evidence.reference || {} : evidence.reference_rule_explanation || {};
  const ageIssue = ageIssueMessage(reference);
  const missingReadings = reference.missing_fields?.filter((name: string) => name !== 'age_years' || !ageIssue) ?? [];
  const sameEncounter = (row: Row) => row.encounter_id === alert.encounter_id && row.patient_id === alert.patient_id;
  const request = latestForecastRequests(rows(p, 'forecast_requests').filter(sameEncounter), rows(p, 'forecasts').filter(sameEncounter))[0];
  const card = controls === undefined;
  return <>{card ? <>
    <p>Staff priority <strong>{alert.staff_urgency || 'Not assigned'}</strong></p>
    {alert._decision && <p><strong>{staffOutcome(alert._decision)}</strong> · {alert._decision.actor} · {timeMYT(alert._decision.created_at)}<br />{alert._decision.reason}</p>}
  </> : <><div className="staff-facts"><div><span>Workflow advisory</span><strong>{alert.urgency || 'Review required'}</strong></div><div><span>Staff priority</span><strong>{alert.staff_urgency || 'Not assigned'}</strong></div><div><span>Owner</span><strong>{alert.owner || 'Nurse/admin review queue'}</strong></div><div><span>Status</span><Status value={alert.status} /></div></div>
    <p>{alert.required_action}</p></>}
    {request && <ForecastRequestNotice request={request} onInspect={p.canOpenWorkspace('activity') ? () => selectSource(p, 'events', request.event_id) : undefined} />}
    {future ? <><p className="muted">This review covers the 30-minute forecast. Current urgency is assessed separately.</p>
      <ForecastReviewContext p={p} alert={alert} evidence={evidence} /></> : <>
      <AdvisoryExplanation model={evidence.urgency_label} reference={reference.urgency_label} advisory={alert.urgency} />
      {!reference.urgency_label && reference.observed_trigger && <p>Observed reference warning · {reference.observed_trigger.replaceAll('_', ' ')}</p>}
      <News2Breakdown reference={reference} observations={rows(p, 'observations')} assessment={alert} batchId={alert.current_observation_id} />
    </>}
    {ageIssue && <div className="notice">{ageIssue}</div>}
    {missingReadings.length > 0 && <div className="notice">Readings requiring review: {missingReadings.join(', ')}</div>}
    {card ? <Evidence title="Technical details" value={{ alert_id: alert.alert_id, event_id: alert.event_id, correlation_id: alert.correlation_id, evidence }} />
      : <>{evidence.probabilities && <><p>Urgency scores</p><Records rows={[evidence.probabilities]} /></>}<Evidence value={evidence} title="Saved reference components and audit evidence" /><details><summary>Source record</summary><p>{timeMYT(alert.created_at)} · Correlation {alert.correlation_id} · Source event {alert.event_id}</p></details></>}
    {card ? <AlertDecision p={p} alert={alert} /> : controls}</>;
}
function InboxAlertControls({ p, item, alert, stale, expectedContext }: { p: WorkspaceProps; item: Row; alert: Row; stale: boolean; expectedContext?: Row }) {
  const sourceKey = `inbox-review:${inboxSourceKey(item)}`;
  const revisionKey = `${sourceKey}:${alert.revision}:${JSON.stringify(expectedContext)}`;
  const [reason, setReason] = useDraft(scoped(p, sourceKey + ':reason'), '');
  const [decision, setDecision] = useDraft(scoped(p, revisionKey + ':choice'), '');
  const [urgency, setUrgency] = useDraft(scoped(p, revisionKey + ':priority'), '');
  const [transferReason, setTransferReason] = useDraft(scoped(p, sourceKey + ':transfer-reason'), '');
  const submit = useOperation(p, revisionKey + ':decision', 'decide_alert', 'decision_id');
  const claim = useOperation(p, revisionKey + ':claim', 'acknowledge_alert');
  const transfer = useOperation(p, revisionKey + ':transfer', 'transfer_alert', 'command_id');
  const canReview = can(p, ['admin', 'nurse']);
  const lab = alert.lab_review_kind;
  if (alert.status === 'resolved') return lab ? null : <ReviewAppointment p={p} alert={alert} />;
  if (!canReview) return <p className="muted">Read-only review.</p>;
  if (stale) {
    const recorded = rows(p, 'decisions').find(d => d.alert_id === alert.alert_id && d.decision_id === submit.id && d.actor === p.actor.username);
    if (recorded) return <p role="status" className="notice">Review saved by {recorded.actor}.{!lab && ` Staff priority ${recorded.new_value || 'unassigned'}.`}</p>;
    return <><p role="status" className="notice">New evidence or ownership is available. Review the latest record before submitting. Your note is retained.</p>
      {submit.locked && !submit.done && !submit.busy && <CommandForm cmd={submit} label="Retry identical submission" onSubmit={() => void submit.submit({})} />}</>;
  }
  if (alert.owner && alert.owner !== p.actor.username) return <p className="notice">Waiting for {alert.owner} to record the review or transfer ownership.</p>;
  const handover = rows(p, 'handovers').find(h => item.handover_ids?.includes(h.handover_id)
    && h.encounter_id === item.encounter_id && h.patient_id === item.patient_id
    && h.status === 'acknowledged' && h.outgoing_owner === p.actor.username && h.receiving_owner !== p.actor.username
    && rows(p, 'handover_alert_refs').some(ref => ref.handover_id === h.handover_id
      && [ref.alert_id, ref.effective_alert_id].includes(alert.alert_id)));
  const priorityAllowed = !lab && alert.kind === 'urgency' && item.freshness === 'current';
  const finalDecision = priorityAllowed ? decision : 'rejected';
  const finalUrgency = finalDecision === 'confirmed' ? alert.urgency : finalDecision === 'overridden' ? urgency : null;
  const invalid = !reason.trim() || !finalDecision || (finalDecision === 'overridden' && (!urgency || urgency === alert.urgency));
  const acknowledge = item.actionable && alert.status === 'open' && item.freshness !== 'superseded';
  const acknowledgement = acknowledge && <CommandForm cmd={claim} label={lab === 'recollection' ? 'Acknowledge recollection task' : 'Take ownership'}
    onSubmit={() => void claim.submit({ alert_id: alert.alert_id, expected_revision: alert.revision })} />;
  return <>
    {lab === 'recollection' ? acknowledgement : item.actionable ? <CommandForm cmd={submit} label={lab ? 'Record laboratory review' : priorityAllowed ? 'Save review' : 'Record review without assigning priority'}
      submitDisabled={!submit.locked && invalid} newLabel="Reset submission" onSubmit={() => {
        if (!submit.locked && invalid) return;
        void submit.submit({ alert_id: alert.alert_id, expected_revision: alert.revision, ...(expectedContext && { expected_context: expectedContext }), decision: finalDecision,
          urgency: finalUrgency, reason, ...(alert.status === 'open' && item.freshness !== 'superseded' ? { claim_if_open: true } : {}) });
      }}>
      {priorityAllowed && <Field label="Staff decision"><select required value={decision} onChange={e => setDecision(e.target.value)}>
        <option value="">Choose a decision</option><option value="confirmed">Confirm advisory priority</option>
        <option value="overridden">Override advisory priority</option><option value="rejected">Close without assigning priority</option>
      </select></Field>}
      {decision === 'overridden' && <Field label="Explicit staff priority"><select required value={urgency} onChange={e => setUrgency(e.target.value)}>
        <option value="">Choose a different priority</option>{PRIORITIES.filter(v => v !== alert.urgency).map(v => <option key={v} value={v}>{v}</option>)}
      </select></Field>}
      <Reason value={reason} onChange={setReason} />
    </CommandForm> : <p className="notice">{item.freshness === 'superseded' ? 'Earlier assessment retained in history.' : 'A final review is unavailable for this source.'}</p>}
    {lab !== 'recollection' && acknowledge && <details><summary>Take ownership for later</summary>{acknowledgement}</details>}
    {alert.status === 'acknowledged' && alert.owner === p.actor.username && handover && <details><summary>Transfer review ownership</summary>
      <CommandForm cmd={transfer} label={`Transfer to ${handover.receiving_owner}`} newLabel="Reset transfer" submitDisabled={!transfer.locked && !transferReason.trim()}
        onSubmit={() => void transfer.submit({ alert_id: alert.alert_id, expected_revision: alert.revision, handover_id: handover.handover_id, receiving_owner: handover.receiving_owner, reason: transferReason })}>
        <Field label="Transfer reason"><textarea required maxLength={500} value={transferReason} onChange={e => setTransferReason(e.target.value)} /></Field>
      </CommandForm></details>}
  </>;
}

function InboxAlert({ p, item, alert }: { p: WorkspaceProps; item: Row; alert: Row }) {
  // Freeze the evidence actually displayed while polling continues to update the list.
  const capture = () => {
    const evidenceRows = (key: string) => rows(p, key).filter(r => r.patient_id === alert.patient_id && r.encounter_id === alert.encounter_id);
    return { alert, item, forecasts: evidenceRows('forecasts'), predictions: evidenceRows('predictions'), forecast_requests: evidenceRows('forecast_requests'),
      readings: evidenceRows('observations').filter(r => r.batch_event_id && r.batch_event_id === alert.current_observation_id) };
  };
  const [saved, setSaved] = useState(capture);
  const [version, setVersion] = useState(0);
  const live = capture();
  const signature = (view: typeof live) => JSON.stringify([view.alert.revision, view.item.freshness, view.item.actionable,
    view.forecasts[0]?.forecast_prediction_id, view.predictions[0]?.prediction_id,
    view.forecast_requests[0]?.event_id, view.forecast_requests[0]?.processing_status]);
  const stale = signature(saved) !== signature(live);
  const evidenceProps = { ...p, state: { ...p.state, observations: saved.readings, forecasts: saved.forecasts, predictions: saved.predictions, forecast_requests: saved.forecast_requests } };
  const expectedContext = { prediction_id: saved.predictions[0]?.prediction_id ?? null, forecast_id: saved.forecasts[0]?.forecast_prediction_id ?? null,
    request_id: saved.forecast_requests[0]?.event_id ?? null, request_status: saved.forecast_requests[0]?.processing_status ?? null };
  const disposition = rows(p, 'decisions').find(d => d.alert_id === alert.alert_id);
  return <><div className="revision-strip" data-fsv-reviewed-revision={saved.alert.revision} data-fsv-stale={stale}><span>Reviewed revision {saved.alert.revision}</span>
    {stale && <button type="button" className="button secondary" onClick={() => { setSaved(live); setVersion(v => v + 1); }}>Review latest record</button>}</div>
    {saved.readings.length > 0 && <details><summary>Reviewed observations</summary>
      <Records rows={saved.readings.map(r => ({ ...r, reading: decodeReading(r) }))} columns={['kind', 'reading', 'unit', 'status', 'observed_at']} />
    </details>}
    <AlertDetails p={evidenceProps} alert={saved.alert} controls={<InboxAlertControls key={version} p={p} item={saved.item} alert={saved.alert} stale={stale} expectedContext={expectedContext} />} />
    {disposition && <details><summary>Saved staff decision</summary><Records rows={[disposition]} columns={['actor', 'decision', 'previous_value', 'new_value', 'reason', 'created_at']} /></details>}
  </>;
}

function LaboratoryInboxDetail({ p, item, alert }: { p: WorkspaceProps; item: Row; alert: Row }) {
  const disposition = rows(p, 'decisions').find(decision => decision.alert_id === alert.alert_id);
  return <FrozenReview row={alert} label="Laboratory review">{saved => <>
    <LabReviewEvidence p={p} alert={saved} />
    <InboxAlertControls key={saved.revision} p={p} item={item} alert={saved} stale={saved.revision !== alert.revision} />
    {disposition && <details><summary>Staff review recorded</summary><Records rows={[disposition]} columns={['actor', 'reason', 'created_at']} /></details>}
    {p.canOpenWorkspace('labs') && <button type="button" className="button secondary" onClick={() => {
      p.onEncounter(item.encounter_id);
      selectSource(p, 'lab_results', alert.lab_result_id);
    }}>Open laboratory request</button>}
  </>}</FrozenReview>;
}

function decodeReading(row: Row) {
  return row.value_json == null ? row.value : parse(row.value_json, row.value);
}

function InboxDetail({ p, item }: { p: WorkspaceProps; item: Row }) {
  const exact = (table: string, field: string) => rows(p, table).find(r => r[field] === item.source_id && r.encounter_id === item.encounter_id && r.patient_id === item.patient_id);
  if (item.source_table === 'alerts') {
    const alert = exact('alerts', 'alert_id');
    if (alert) return alert.lab_review_kind ? <LaboratoryInboxDetail p={p} item={item} alert={alert} /> : <InboxAlert p={p} item={item} alert={alert} />;
  } else if (item.category === 'lab_update' && p.canOpenWorkspace('labs')) {
    return <button type="button" className="button secondary" onClick={() => {
      p.onEncounter(item.encounter_id);
      selectSource(p, 'lab_results', item.lab_result_id || item.source_id);
    }}>Open released results</button>;
  } else if (item.source_table === 'forecasts') {
    const forecast = exact('forecasts', 'forecast_prediction_id');
    if (forecast) return <><ForecastHeading p={p} row={forecast} visit={forecast.patient_id} /><ForecastDetails p={p} row={forecast} /></>;
  } else if (['handover_tasks', 'handovers'].includes(item.source_table)) {
    const task = rows(p, 'handover_tasks').find(t => item.source_table === 'handover_tasks' && t.task_id === item.source_id);
    const h = rows(p, 'handovers').find(h => h.handover_id === (task?.handover_id || item.source_id)
      && h.patient_id === item.patient_id && h.encounter_id === item.encounter_id);
    if (h && (item.source_table === 'handovers' || task)) {
      const handover = { ...h, _tasks: rows(p, 'handover_tasks').filter(t => t.handover_id === h.handover_id) };
      return <FrozenReview row={handover} label="Handover">{saved => <>
        <p>{saved.summary}</p><p>From {saved.outgoing_owner} to {saved.receiving_owner}</p>
        <HandoverDecision p={p} handover={saved} selectedTaskId={task?.task_id} />
        <button type="button" className="button secondary" onClick={() => { p.onEncounter(item.encounter_id); selectSource(p, item.source_table, item.source_id); }}>Open handover details</button>
      </>}</FrozenReview>;
    }
  } else if (SOURCE_PAGES[item.source_table] && p.canOpenWorkspace(SOURCE_PAGES[item.source_table])) {
    return <button type="button" className="button secondary" onClick={() => { p.onEncounter(item.encounter_id); selectSource(p, item.source_table, item.source_id); }}>Open exact source record</button>;
  }
  return <p className="notice">This source is unavailable. Refresh the saved state.</p>;
}

function Observations(p: WorkspaceProps) {
  const { showAll, setAll, filter } = useVisitScope(p);
  return <Tabs p={p} name="Observations" choices={['Alerts & review', 'Enter observations', ...(p.simulationEnabled ? ['Live simulation'] : []), 'History']}
    actions={tab => p.encounterId && (tab === 'Alerts & review' || tab === 'History')
      ? <VisitScope showAll={showAll} setAll={setAll} /> : null}>{tab => {
    if (tab === 'Live simulation') return <LiveSimulation actor={p.actor} onEncounter={p.onEncounter}
      selectedRunId={rows(p, 'encounters').find(e => e.encounter_id === p.encounterId)?.simulation_run_id || ''}
      onCreatedEncounter={p.onCreatedEncounter} onReview={() => { sessionStorage.setItem(`hwa:draft:${scoped(p, 'tab:Observations')}`, JSON.stringify('Alerts & review')); window.dispatchEvent(new Event('hwa:source-selection')); }} />;
    if (tab === 'Enter observations') return <ObservationEntry {...p} />;
    const alerts = filter(rows(p, 'alerts')).filter(alert => !alert.lab_review_kind);
    if (tab === 'History') {
      const alertIds = new Set(alerts.map(alert => alert.alert_id));
      return <div className="staff-stack">
        <ObservationHistory observations={filter(rows(p, 'observations'))} predictions={filter(rows(p, 'predictions'))}
          encounters={rows(p, 'encounters')} showAll={showAll}
          dateKeys={{
            predictions: scoped(p, `dates:${p.page}:Saved urgency predictions`),
            readings: scoped(p, `dates:${p.page}:Recorded readings`),
          }}
          urgencyKey={scoped(p, 'urgency:observations:history')} />
        <History p={p} name="Staff decisions" rows={rows(p, 'decisions').filter(decision => alertIds.has(decision.alert_id))} />
      </div>;
    }
    const decisions = new Map(rows(p, 'decisions').map(d => [d.alert_id, d]));
    const cardAlerts = alerts.map(alert => ({ ...alert, _decision: decisions.get(alert.alert_id) }));
    return <Panel title="Advisory alerts and review requests">
      <RecordBrowser p={p} name="alert" data={cardAlerts} id="alert_id" showAll={showAll}
        summary={(alert, visit) => <><span className="record-row-title"><strong>{alertTitle(alert)}</strong><Status value={alert.status} /></span>
          <span>{timeMYT(alert.created_at)} · {alert.owner || 'Unassigned'}</span>{visit && <span>{visit}</span>}</>}
        heading={(alert, visit) => <AlertHeading alert={alert} visit={visit} decision={alert._decision} />}
        overview={alert => <AlertOverview row={alert} />}>
        {alert => <AlertDetails p={p} alert={alert} />}
      </RecordBrowser>
    </Panel>;
  }}</Tabs>;
}

function AppointmentRequest({ p, intent, clearIntent }: { p: WorkspaceProps; intent: RequestIntent | null; clearIntent: (value: null) => void }) {
  const encounter = selectedActiveVisit(p);
  const key = 'appointment-request';
  const cmd = useOperation(p, key, 'request_appointment', 'event_id', encounter);
  const [draft, setDraft] = useDraft(scoped(p, encounter ? encounterFormKey(key, encounter) : key), () => {
    // Older sessions may retain the submitted command without a visit-scoped form draft.
    const retained = cmd.payload;
    const start = Date.parse(retained?.slot);
    const local = Number.isFinite(start) ? new Date(start + 8 * 3600000).toISOString() : '';
    return {
      resource: String(retained?.resource ?? 'review_room_a'), date: local.slice(0, 10) || dateMYT(1),
      time: local.slice(11, 16) || '09:00', priority: Number(retained?.priority ?? 0), reason: String(retained?.reason ?? ''),
    };
  });
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { if (intent) heading.current?.focus(); }, [intent]);
  useEffect(() => {
    if (!intent || !encounter || cmd.locked || cmd.busy) return;
    if (intent.slot) setDraft(current => ({ ...current, ...intent.slot }));
    clearIntent(null);
  }, [intent, encounter?.encounter_id, cmd.locked, cmd.busy, clearIntent]);
  return <Panel><h2 ref={heading} tabIndex={-1}>Request an appointment proposal</h2><ReadOnly p={p} roles={schedulingRoles}>
    {encounter ? <><p className="muted">{encounter.display_name || encounter.patient_id} · {encounter.encounter_id}</p>
    {intent?.slot && cmd.locked && <p className="notice">Choose New scheduling request to use {RESOURCES[intent.slot.resource as keyof typeof RESOURCES]} at {intent.slot.time} MYT on {intent.slot.date}.</p>}
    <CommandForm cmd={cmd} label="Request appointment proposal" newLabel="New scheduling request" onSubmit={() => cmd.submit({ patient_id: encounter.patient_id, encounter_id: encounter.encounter_id, resource: draft.resource, slot: `${draft.date}T${draft.time}:00+08:00`, priority: draft.priority, reason: draft.reason })}>
    <ResourceFields value={draft} set={v => setDraft({ ...draft, ...v })} /><Field label="Initial staff queue priority"><PrioritySelect numeric value={draft.priority} onChange={priority => setDraft({ ...draft, priority })} /></Field><Reason value={draft.reason} onChange={reason => setDraft({ ...draft, reason })} />
    <p className="muted">Choose a 30-minute slot within the next 30 days. Staff confirm the booking after the Scheduler Agent proposes a time.</p>
  </CommandForm></> : <VisitRequired visit={selectedFormEncounter(p)} />}</ReadOnly></Panel>;
}
function AppointmentDecision({ p, appointment, changed }: { p: WorkspaceProps; appointment: Row; changed: boolean }) {
  const choices = appointment.status === 'proposed' ? ['confirm', 'cancel'] : appointment.status === 'confirmed' ? ['complete', 'cancel'] : ['pending', 'unavailable'].includes(appointment.status) ? ['cancel'] : [];
  const [draft, setDraft] = useDraft(scoped(p, `booking-decision:${appointment.appointment_id}:${appointment.revision}`), { action: choices[0] || 'cancel', reason: '' });
  const cmd = useOperation(p, `booking-decision:${appointment.appointment_id}:${appointment.revision}`, 'decide_appointment', 'command_id');
  if (!choices.length || !appointment.request_event_id) return <p className="muted">Closed and legacy appointments are retained as history.</p>;
  const action = choices.includes(draft.action) ? draft.action : choices[0];
  const needsPriorityReview = Boolean(appointment._pendingProposal && action === 'confirm');
  return <CommandForm cmd={cmd} label="Save booking decision" newLabel="New booking command" submitDisabled={!cmd.locked && (changed || needsPriorityReview)} onSubmit={() => cmd.submit({ appointment_id: appointment.appointment_id, revision: appointment.revision, action, reason: draft.reason })}>
    <Field label="Booking action"><select value={action} onChange={e => setDraft({ ...draft, action: e.target.value })}>{choices.map(c => <option value={c} key={c}>{c === 'confirm' ? 'Confirm this booking' : c === 'complete' ? 'Record appointment completion' : 'Cancel this appointment'}</option>)}</select></Field><Reason value={draft.reason} onChange={reason => setDraft({ ...draft, reason })} />
    {needsPriorityReview && <div className="notice">Review the pending priority proposal before confirming this booking.</div>}{action === 'complete' && <p className="muted">Completion can be recorded only after the simulated 30-minute slot ends.</p>}
  </CommandForm>;
}
function PriorityReview({ p, appointment, changed }: { p: WorkspaceProps; appointment: Row; changed: boolean }) {
  const target = useSyncExternalStore(subscribeToSourceTarget, () =>
    sessionStorage.getItem(scoped(p, 'source-target:appointment')) === appointment.appointment_id
      ? sessionStorage.getItem(scoped(p, `priority-target:${appointment.appointment_id}`)) : null);
  const proposal = appointment._pendingProposal;
  const canDecide = can(p, ['admin', 'nurse', 'scheduler']);
  const draftKey = proposal ? `priority-decision:${proposal.proposal_id}` : `priority:${appointment.appointment_id}`;
  const [draft, setDraft] = useDraft(scoped(p, draftKey), { priority: appointment.priority === 3 ? 2 : 3, reason: '', source_alert_id: '', approve: true });
  const propose = useOperation(p, `priority-propose:${appointment.appointment_id}:${appointment.revision}`, 'propose_schedule_priority', 'proposal_id');
  const decide = useOperation(p, `priority-review:${proposal?.proposal_id}:${appointment.revision}`, 'decide_schedule_priority', 'command_id');
  if (target && proposal?.proposal_id !== target) return <p className="notice">The linked priority proposal is no longer pending.</p>;
  if (!['proposed', 'confirmed'].includes(appointment.status) || !appointment.request_event_id) return null;
  const sourceAlerts = rows(p, 'alerts').filter(a => a.patient_id === appointment.patient_id && a.encounter_id === appointment.encounter_id && a.kind === 'urgency' && a.status === 'resolved' && a.staff_urgency === PRIORITIES[draft.priority]);
  if (!canDecide && !proposal) return null;
  return <Panel title="Queue priority review">{proposal ? <>
    <p>Proposed change: <strong>{priority(proposal.previous_priority)} → {priority(proposal.proposed_priority)}</strong> · proposed by {proposal.proposed_by}</p>
    <p>{proposal.reason}</p>
    <Evidence title="Priority proposal reference" value={{ proposal_id: proposal.proposal_id, source_alert_id: proposal.source_alert_id, base_revision: proposal.base_revision }} />
    {canDecide && <CommandForm cmd={decide} label="Save priority decision" newLabel="New priority decision" submitDisabled={changed && !decide.locked} onSubmit={() => decide.submit({ proposal_id: proposal.proposal_id, revision: appointment.revision, approve: draft.approve, reason: draft.reason })}><Field label="Explicit priority decision"><select value={draft.approve ? 'approve' : 'reject'} onChange={e => setDraft({ ...draft, approve: e.target.value === 'approve' })}><option value="approve">Approve queue change</option><option value="reject">Reject queue change</option></select></Field><Reason value={draft.reason} onChange={reason => setDraft({ ...draft, reason })} /></CommandForm>}
  </> : <CommandForm cmd={propose} label="Propose priority change" newLabel="New priority proposal" submitDisabled={changed && !propose.locked} onSubmit={() => propose.submit({ appointment_id: appointment.appointment_id, revision: appointment.revision, priority: draft.priority, reason: draft.reason, source_alert_id: draft.source_alert_id || null })}>
    <div className="grid-2"><Field label="Proposed staff queue priority"><PrioritySelect numeric value={draft.priority} onChange={priority => setDraft({ ...draft, priority, source_alert_id: '' })} /></Field><Field label="Saved review source (optional)"><select value={draft.source_alert_id} onChange={e => setDraft({ ...draft, source_alert_id: e.target.value })}><option value="">Explicit staff proposal</option>{sourceAlerts.map(a => <option key={a.alert_id} value={a.alert_id}>{a.staff_urgency} · {a.alert_id}</option>)}</select></Field></div><Reason value={draft.reason} onChange={reason => setDraft({ ...draft, reason })} /></CommandForm>}<p className="muted">Priority orders staff review. Approval preserves the existing booking time.</p></Panel>;
}
function Availability({ p, onRequest }: { p: WorkspaceProps; onRequest: (slot: ScheduleSlot) => void }) {
  const [date, setDate] = useDraft(scoped(p, 'availability-date'), dateMYT(1));
  const simulation = Boolean(selectedFormEncounter(p)?.is_simulation);
  const canRequest = can(p, schedulingRoles) && Boolean(selectedActiveVisit(p));
  const legacyResources = new Set<string>();
  const occupied = new Set<string>();
  for (const booking of rows(p, 'appointments')) {
    if (booking.status !== 'confirmed' || Boolean(booking.is_simulation) !== simulation) continue;
    if (!booking.request_event_id) legacyResources.add(booking.resource);
    else occupied.add(`${booking.resource}:${Date.parse(booking.slot)}`);
  }
  const resources = Object.entries(RESOURCES);
  const now = Date.now();
  return <Panel className="schedule-availability" title={simulation ? 'Simulation resource availability' : 'Resource availability'}>
    <Field label="Availability date (Malaysia time)"><input type="date" value={date} onChange={e => setDate(e.target.value)} /></Field>
    <p className="muted">Latest saved room availability. Confirmation rechecks the room and the patient for conflicts.</p>
    {!canRequest && can(p, schedulingRoles) && <p className="notice">{selectActiveVisitHint}</p>}
    {date ? <div className="table-wrap"><table aria-label="Resource availability"><thead><tr><th scope="col">Start (MYT)</th>
      {resources.map(([id, label]) => <th scope="col" key={id}>{label}</th>)}</tr></thead>
      <tbody>{TIMES.map(time => {
        const start = Date.parse(`${date}T${time}:00+08:00`);
        const withinWindow = now < start && start <= now + 30 * 86400000;
        return <tr key={time}><th scope="row">{time}</th>{resources.map(([resource, label]) => {
          const state = legacyResources.has(resource) ? 'Needs reconciliation' : occupied.has(`${resource}:${start}`) ? 'Booked' : 'Available';
          return <td key={resource}>{state === 'Available' && canRequest && withinWindow
            ? <button type="button" className="schedule-open-slot" aria-label={`Request ${label} at ${time} MYT`} onClick={() => onRequest({ resource, date, time })}>Available</button>
            : <span className={state === 'Available' ? 'muted' : 'schedule-blocked-slot'}>{state}</span>}</td>;
        })}</tr>;
      })}</tbody></table></div> : <p>Select a date to see availability.</p>}
  </Panel>;
}
function AppointmentBrowser({ p, data, showAll }: { p: WorkspaceProps; data: Row[]; showAll: boolean }) {
  const pending = new Map(rows(p, 'schedule_priority_proposals').filter(q => q.status === 'pending').map(q => [q.appointment_id, q]));
  const appointments = data.map(appointment => {
    const proposal = pending.get(appointment.appointment_id);
    return { ...appointment, _pendingProposal: proposal,
      _reviewKey: JSON.stringify([appointment.revision, proposal?.proposal_id, appointment.processing_status, appointment.processing_error]) };
  });
  const room = (a: Row) => RESOURCES[a.resource as keyof typeof RESOURCES] || a.resource || 'Resource not recorded';
  return <RecordBrowser p={p} name="appointment" id="appointment_id" data={appointments} showAll={showAll}
    summary={(a, visit) => <>
      <span className="record-row-title"><strong>{room(a)}</strong>{' '}<Status value={a.status} /></span>{' '}
      <span>{timeMYT(a.slot ?? a.requested_slot)} · {priority(a.priority)} priority</span>{' '}
      {visit && <span>{visit}</span>}
    </>}
    heading={(a, visit) => <><div className="review-card-title-line"><h3>{room(a)}</h3><Status value={a.status} /></div><p>{visit}</p></>}
    overview={a => <dl className="appointment-facts">
      {(a.requested_slot || ['pending', 'proposed', 'unavailable'].includes(a.status)) &&
        <div><dt>Requested time</dt><dd>{timeMYT(a.requested_slot)}</dd></div>}
      {a.status === 'proposed' && <div><dt>Proposed time</dt><dd>{timeMYT(a.slot)}</dd></div>}
      {['confirmed', 'completed'].includes(a.status) && <div><dt>Booked time</dt><dd>{timeMYT(a.slot)}</dd></div>}
      {a.status === 'cancelled' && a.slot && <div><dt>Recorded slot</dt><dd>{timeMYT(a.slot)}</dd></div>}
      <div><dt>Queue priority</dt><dd>{priority(a.priority)}</dd></div>
      {a.owner && <div><dt>Booking owner</dt><dd>{a.owner}</dd></div>}
    </dl>}>
    {(a, changed) => <AppointmentDetails p={p} appointment={a} changed={changed} />}
  </RecordBrowser>;
}

function AppointmentDetails({ p, appointment, changed }: { p: WorkspaceProps; appointment: Row; changed: boolean }) {
  const canOpenReview = p.canOpenWorkspace('observations');
  const source = { source_alert_id: appointment.source_alert_id, source_alert_revision: appointment.source_alert_revision, ...(canOpenReview && { source_decision_id: appointment.source_decision_id, reviewed_at: appointment.reviewed_at }) };
  const review = <PriorityReview p={p} appointment={appointment} changed={changed} />;
  const histories = [
    { label: 'Appointment history', table: 'schedule_history', columns: ['recorded_at', 'actor', 'action', 'reason', 'previous_state', 'new_state'] },
    { label: 'Priority proposal history', table: 'schedule_priority_proposals' },
  ];
  return <>
    {appointment.requested_by && <p className="muted">Requested by {appointment.requested_by}</p>}
    {appointment.request_reason && <p>{appointment.request_reason}</p>}
    {appointment.proposal_reason && ['proposed', 'unavailable'].includes(appointment.status) && <p>{appointment.proposal_reason}</p>}
    {appointment.processing_status === 'failed' && <WorkerFailure p={p} error={appointment.processing_error} />}
    {appointment.source_alert_id && <Panel title="Saved review context"><p>Reviewed staff priority {appointment.reviewed_priority}{canOpenReview && appointment.reviewed_by && ` by ${appointment.reviewed_by}`}</p>{canOpenReview && appointment.review_reason && <p>{appointment.review_reason}</p>}<Evidence value={source} title="Review source links" />{canOpenReview && <button type="button" className="button secondary" onClick={() => { p.onEncounter(appointment.encounter_id); selectSource(p, 'alerts', appointment.source_alert_id); }}>Open source review</button>}</Panel>}
    {appointment._pendingProposal && review}
    {can(p, ['admin', 'nurse', 'scheduler']) && <AppointmentDecision p={p} appointment={appointment} changed={changed} />}
    {!appointment._pendingProposal && review}
    {histories.map(({ label, table, columns }) => {
      const history = rows(p, table).filter(h => h.appointment_id === appointment.appointment_id);
      return <details key={table} className="appointment-history"><summary>{label}</summary>
        {table === 'schedule_history' && appointment.proposal_reason && !['proposed', 'unavailable'].includes(appointment.status) &&
          <p>Original proposal: {appointment.proposal_reason}</p>}
        <DateFilter storageKey={scoped(p, `dates:${p.page}:${label}`)} rows={history}>{filtered =>
          <Records rows={filtered} columns={columns ?? Object.keys(history[0] ?? {})} />}
        </DateFilter>
      </details>;
    })}
    <Evidence title="Appointment reference" value={{ appointment_id: appointment.appointment_id, encounter_id: appointment.encounter_id, request_event_id: appointment.request_event_id }} />
  </>;
}
function ReviewedFollowUps({ p, showAll }: { p: WorkspaceProps; showAll: boolean }) {
  const eligible = new Set(active(p).map(e => e.encounter_id));
  const alerts = rows(p, 'alerts').filter(a => a.kind === 'urgency' && a.status === 'resolved' && a.staff_urgency && eligible.has(a.encounter_id));
  return <RecordPicker p={p} name="reviewed follow-up" data={alerts.filter(a => showAll || a.encounter_id === p.encounterId)} id="alert_id" label={a => `${a.encounter_id} · ${a.staff_urgency} · ${a.alert_id.slice(0, 8)}`}>{alert => <FrozenReview row={alert} label="Staff review">{saved => <ReviewAppointment p={p} alert={saved} />}</FrozenReview>}</RecordPicker>;
}
const schedulingRoles = ['admin', 'nurse', 'scheduler'];
const selectActiveVisitHint = 'Select an active visit under Patient visit to request an appointment.';
type ScheduleSlot = { resource: string; date: string; time: string };
type RequestIntent = { slot?: ScheduleSlot };

function Scheduling(p: WorkspaceProps) {
  const visit = selectedFormEncounter(p);
  const [all, setAll] = useDraft(scoped(p, 'all:scheduling'), false);
  const [intent, setIntent] = useState<RequestIntent | null>(null);
  const showAll = !visit || all;
  const appointments = rows(p, 'appointments').filter(a => showAll || a.encounter_id === visit?.encounter_id);
  const pinned = sessionStorage.getItem(scoped(p, 'source-target:appointment'));
  const choices = ['Appointments & decisions', 'Request appointment', 'Availability'];
  if (p.actor.role === 'scheduler') choices.splice(2, 0, 'Reviewed follow-ups');
  return <>{visit && <CoverageNotices p={p} />}<Tabs p={p} name="Scheduling" choices={choices}
    actions={tab => tab === 'Appointments & decisions' || tab === 'Reviewed follow-ups'
      ? <VisitScope showAll={showAll} setAll={setAll} hasVisit={Boolean(visit)} /> : null}>{(tab, selectTab) => {
    function openRequest(slot?: ScheduleSlot) {
      setIntent({ slot });
      selectTab('Request appointment');
    }
    if (tab === 'Request appointment') return <AppointmentRequest p={p} intent={intent} clearIntent={setIntent} />;
    if (tab === 'Availability') return <Availability p={p} onRequest={openRequest} />;
    const followUps = tab === 'Reviewed follow-ups';
    return <Panel title={followUps ? 'Reviewed follow-ups' : 'Appointment queue'}>
      {followUps ? <ReviewedFollowUps p={p} showAll={showAll} />
        : appointments.length || pinned ? <AppointmentBrowser p={p} data={appointments} showAll={showAll} />
        : <><p>{showAll ? 'No appointments across visits.' : 'No appointments for this visit.'}</p>
          {can(p, schedulingRoles) && (selectedActiveVisit(p)
            ? <button type="button" className="button" onClick={() => openRequest()}>Request appointment</button>
            : <p className="muted">{selectActiveVisitHint}</p>)}</>}
    </Panel>;
  }}</Tabs></>;
}

function CoverageNotices({ p }: { p: WorkspaceProps }) {
  const notices = rows(p, 'insurance_coverage_notices').filter(row => row.encounter_id === p.encounterId);
  return notices.length > 0 && <Panel title="Insurance coverage">
    {notices.map(row => <p key={row.event_id}>
      {row.payload.items ? `Medication coverage review · ${row.payload.items.join(', ')}`
        : `Appointment ${row.payload.appointment_id} · ${row.payload.status.replaceAll('_', ' ')}`}
      {' · '}{timeMYT(row.recorded_at)}
    </p>)}
  </Panel>;
}
function WorkerFailure({ p, error }: { p: WorkspaceProps; error?: string }) {
  return <div className="error">Worker processing failed. {p.canOpenWorkspace('activity') ? error || 'Inspect Activity log.' : 'An administrator can inspect the failure.'}</div>;
}

function PharmacyAvailabilityRequest({ p }: { p: WorkspaceProps }) {
  const encounter = selectedActiveVisit(p);
  const key = 'request:pharmacy';
  const [draft, setDraft] = useDraft(scoped(p, encounter ? encounterFormKey(key, encounter) : key), { medication_code: 'MED-DEMO-A', quantity: 1, scenario: 'normal' });
  const cmd = useOperation(p, key, 'submit_pharmacy_request', 'event_id', encounter);
  const patch = (v: Row) => setDraft({ ...draft, ...v });
  return <Panel title="Check synthetic inventory"><ReadOnly p={p} roles={['admin', 'nurse', 'pharmacy']}>{encounter ? <CommandForm cmd={cmd} label="Submit pharmacy check" newLabel="New pharmacy check" onSubmit={() => {
    cmd.submit({ patient_id: encounter.patient_id, encounter_id: encounter.encounter_id, medication_code: draft.medication_code, quantity: draft.quantity, scenario: draft.scenario });
  }}><div className="grid-2"><Field label="Synthetic item code"><input required maxLength={40} pattern="[A-Z0-9][A-Z0-9\-]{0,39}" value={draft.medication_code} onChange={e => patch({ medication_code: e.target.value })} /></Field><Field label="Requested units"><input required type="number" min="1" max="1000" step="1" value={draft.quantity} onChange={e => patch({ quantity: Number(e.target.value) })} /></Field>
    <Field label="Simulation scenario"><select value={draft.scenario} onChange={e => patch({ scenario: e.target.value })}>{Object.entries(SCENARIOS).map(([v, label]) => <option key={v} value={v}>{label}</option>)}</select></Field></div>
    <p className="muted">The separate worker processes this request. Mock lookups preserve the result at check time and require a running local mock service.</p>
  </CommandForm> : <VisitRequired visit={selectedFormEncounter(p)} />}</ReadOnly></Panel>;
}
function DepartmentDetails({ p, department, row }: { p: WorkspaceProps; department: 'pharmacy' | 'insurance'; row: Row }) {
  return <><div className="staff-facts"><div><span>Saved outcome</span><Status value={row.status} /></div><div><span>Requested by</span><strong>{row.requested_by || 'Legacy record'}</strong></div><div><span>Worker event</span><Status value={row.processing_status || 'unavailable'} /></div></div>
    <p className="muted">Requested {timeMYT(row.requested_at)} · Completed {timeMYT(row.completed_at)} · Reference {row.request_id}</p>
    {row.processing_status === 'failed' ? <WorkerFailure p={p} error={row.processing_error} /> : row.status === 'pending' ? <div className="notice">Awaiting the separate worker. No outcome has been produced.</div> : row.status === 'failed' ? <div className="error">{row.failure_reason || 'The request failed; no outcome is available.'}</div> : <div className="notice">{department === 'pharmacy' ? `Inventory status ${row.status}. Stock at check: ${row.available_quantity == null ? 'Unknown' : row.available_quantity} units.` : row.result_reason || `Eligibility status: ${row.status}`}</div>}
    <History p={p} name="Status history" rows={rows(p, `${department}_history`).filter(h => h.request_id === row.request_id)} columns={['recorded_at', 'status', 'actor', 'reason']} />
    <Panel title="Saved HTTP attempts"><Records rows={rows(p, `${department}_attempts`).filter(a => a.request_id === row.request_id)} columns={['attempt_number', 'outcome', 'status_code', 'failure_code', 'received_at']} />{rows(p, `${department}_attempts`).filter(a => a.request_id === row.request_id && a.payload).map(a => <Evidence key={a.attempt_number} value={parse(a.payload)} title={`Attempt ${a.attempt_number} response`} />)}</Panel>
  </>;
}
function PharmacyCollectionRequest({ p }: { p: WorkspaceProps }) {
  const encounter = selectedActiveVisit(p);
  const key = 'pharmacy-collection-request';
  const [draft, setDraft] = useDraft(scoped(p, encounter ? encounterFormKey(key, encounter) : key), { medication_code: 'MED-DEMO-A', quantity: 1, authorisation_reference: '', authorised: false });
  const cmd = useOperation(p, key, 'create_pharmacy_collection', 'collection_id', encounter);
  return <Panel title="Authorised synthetic collection request"><ReadOnly p={p} roles={['admin', 'nurse', 'pharmacy']}>{encounter ? <CommandForm cmd={cmd} label="Submit collection request" newLabel="New collection request" onSubmit={() => cmd.submit({ patient_id: encounter.patient_id, encounter_id: encounter.encounter_id, ...draft })}>
    <div className="grid-2"><Field label="Fictional collection item"><select value={draft.medication_code} onChange={e => setDraft({ ...draft, medication_code: e.target.value })}>{['MED-DEMO-A', 'MED-DEMO-B', 'MED-DEMO-C'].map(code => <option key={code}>{code}</option>)}</select></Field><Field label="Collection units"><input required type="number" min="1" max="1000" step="1" value={draft.quantity} onChange={e => setDraft({ ...draft, quantity: Number(e.target.value) })} /></Field></div>
    <Field label="Synthetic authorisation reference"><input required maxLength={120} value={draft.authorisation_reference} onChange={e => setDraft({ ...draft, authorisation_reference: e.target.value })} /></Field><p className="muted">Use a unique demo reference for this encounter. Cancelled references remain in history. Use fictional details only.</p>
    <label className="check"><input required type="checkbox" checked={draft.authorised} onChange={e => setDraft({ ...draft, authorised: e.target.checked })} />I confirm staff authorisation for this synthetic request</label>
    <p className="muted">This records an administrative request. Pharmacy staff explicitly record each later stage. Inventory checks remain separate; no stock is reserved or reduced.</p>
  </CommandForm> : <VisitRequired visit={selectedFormEncounter(p)} />}</ReadOnly></Panel>;
}
function PharmacyCollectionDecision({ p, collection }: { p: WorkspaceProps; collection: Row }) {
  const manager = can(p, ['admin', 'pharmacy']);
  const open = active(p).some(e => e.encounter_id === collection.encounter_id);
  const terminal = ['collected', 'cancelled'].includes(collection.status);
  const choices: [string, string][] = [];
  if (manager && open) {
    if (collection.status === 'requested') choices.push(['prepare', 'Start preparation']);
    if (collection.status === 'preparing') choices.push(['ready', 'Mark ready for collection']);
    if (collection.status === 'ready') choices.push(['collect', 'Confirm collection']);
  }
  if (!terminal && (manager || (p.actor.role === 'nurse' && collection.requested_by === p.actor.username && collection.status === 'requested'))) choices.push(['cancel', 'Cancel collection request']);
  const key = `pharmacy-collection:${collection.collection_id}:${collection.revision}`;
  const [draft, setDraft] = useDraft(scoped(p, key), { action: choices[0]?.[0] || '', reason: '', collector_reference: '' });
  const cmd = useOperation(p, key, 'decide_pharmacy_collection', 'command_id');
  const action = choices.some(([value]) => value === draft.action) ? draft.action : choices[0]?.[0] || '';
  if (!choices.length) return <p className="muted">{terminal ? 'This collection record is closed. Its history is retained.' : !open ? 'The encounter is inactive or closed. Pharmacy staff can cancel the unfinished request.' : 'Pharmacy staff record preparation, readiness and collection. Nurses can cancel their own unprepared requests.'}</p>;
  return <CommandForm cmd={cmd} label="Save collection update" newLabel="New collection command" onSubmit={() => cmd.submit({ collection_id: collection.collection_id, revision: collection.revision, action, reason: draft.reason, collector_reference: action === 'collect' ? draft.collector_reference : null })}>
    <Field label="Collection action"><select value={action} onChange={e => setDraft({ ...draft, action: e.target.value })}>{choices.map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></Field>
    {action === 'collect' && <Field label="Synthetic collector reference"><input required maxLength={120} value={draft.collector_reference} onChange={e => setDraft({ ...draft, collector_reference: e.target.value })} /></Field>}
    <Reason value={draft.reason} onChange={reason => setDraft({ ...draft, reason })} />
    <p className="muted">Confirm the recorded staff action. Ready status remains outstanding until collection is explicitly confirmed.</p>
  </CommandForm>;
}
function PharmacyCollectionQueue({ p, collections }: { p: WorkspaceProps; collections: Row[] }) {
  return <Panel title="Synthetic collection status">
    <Records rows={collections} columns={['patient_id', 'medication_code', 'quantity', 'authorisation_reference', 'status', 'requested_by', 'updated_at']} />
    <RecordPicker p={p} name="pharmacy collection" data={collections} id="collection_id" label={r => `${r.patient_id} · ${r.authorisation_reference} · ${r.status}`}>
      {row => <><FrozenReview row={row} label="Pharmacy collection">{saved => <><p><strong>{saved.authorisation_reference}</strong> · <Status value={saved.status} /> · {saved.medication_code} · {saved.quantity} unit(s)</p><p className="muted">Requested by {saved.requested_by} · {timeMYT(saved.requested_at)}</p><div className="staff-facts">{[['Prepared', 'prepared'], ['Ready', 'ready'], ['Collected', 'collected'], ['Cancelled', 'cancelled']].map(([label, field]) => <div key={field}><span>{label}</span><strong>{saved[`${field}_by`] || 'Not recorded'}</strong><small>{saved[`${field}_at`] ? timeMYT(saved[`${field}_at`]) : 'No action recorded'}</small></div>)}</div>{saved.collector_reference && <p>Collector reference: <strong>{saved.collector_reference}</strong></p>}<details className="command-reference"><summary>Collection reference</summary><code>{saved.collection_id}</code></details><PharmacyCollectionDecision p={p} collection={saved} /></>}</FrozenReview>
      <History p={p} name="Collection history" rows={rows(p, 'pharmacy_collection_history').filter(h => h.collection_id === row.collection_id)} columns={['recorded_at', 'actor', 'action', 'reason']} />
      <Evidence value={rows(p, 'pharmacy_collection_history').filter(h => h.collection_id === row.collection_id).map(h => ({ ...h, previous_state: parse(h.previous_state, null), new_state: parse(h.new_state), command_payload: parse(h.command_payload) }))} title="Collection transition evidence" /></>}
    </RecordPicker>
  </Panel>;
}
function ClaimEligibility({ evidence }: { evidence: Row }) {
  return <div className="saved-sources"><h3>Captured eligibility context</h3><div className="staff-facts"><div><span>Fictional policy</span><strong>{evidence.policy_id || 'Not recorded'}</strong></div><div><span>Eligibility at capture</span><Status value={evidence.status} /></div><div><span>Completed</span><strong>{timeMYT(evidence.completed_at)}</strong></div></div><p>{evidence.result_reason || evidence.failure_reason || 'No reason recorded.'}</p><p className="muted">Eligibility is context for staff review. It does not determine a claim decision.</p><Evidence value={evidence} title="Complete captured eligibility evidence" /></div>;
}
function InsuranceRecordLinks({ p, kind, data }: { p: WorkspaceProps; kind: string; data: Row[] }) {
  if (!data.length) return null;
  const claim = kind === 'insurance_claims';
  return <ul>{data.map(row => {
    const id = claim ? row.claim_id : row.request_id;
    return id && <li key={id}><button type="button" className="text-button" onClick={() => selectSource(p, kind, id)}>
      Open {claim ? 'claim' : 'eligibility check'} · {row.claim_reference || row.policy_id} · {timeMYT(row.requested_at)}
    </button></li>;
  })}</ul>;
}

function InsuranceRecord({ p, kind, id }: { p: WorkspaceProps; kind: string; id: string }) {
  const isClaim = kind === 'insurance_claims';
  const record = rows(p, kind).find(row => isClaim ? row.claim_id === id && !row.case_id : row.request_id === id);
  if (!record) return <Panel><p className="empty">This historical record is unavailable.</p></Panel>;
  if (!isClaim) return <Panel title="Standalone eligibility check">
    <p>{record.patient_id} · {record.encounter_id} · {record.policy_id}</p>
    <DepartmentDetails p={p} department="insurance" row={record} />
  </Panel>;
  const history = rows(p, 'insurance_claim_history').filter(row => row.claim_id === id);
  return <Panel title="Standalone insurance claim">
    <p>{record.patient_id} · {record.encounter_id} · {record.claim_reference} · <Status value={record.status} /></p>
    <p>{formatClaimAmount(record.amount_sen)} · {record.purpose}</p>
    <dl className="insurance-facts">
      {[['Requested', 'requested'], ['Submitted', 'submitted'], ['Decision', 'decided'], ['Cancelled', 'cancelled']].map(([title, field]) =>
        <div key={field}><dt>{title}</dt><dd>{record[field + '_by'] || 'Not recorded'} · {timeMYT(record[field + '_at'])}</dd></div>)}
    </dl>
    <ClaimEligibility evidence={parse(record.eligibility_snapshot)} />
    {record.eligibility_request_id && <button className="button secondary" type="button"
      onClick={() => selectSource(p, 'insurance_checks', record.eligibility_request_id)}>Open linked eligibility check</button>}
    <History p={p} name="Claim history" rows={history} columns={['recorded_at', 'actor', 'action', 'reason']} />
    <Evidence title="Claim transition evidence" value={history.map(row => ({
      ...row, previous_state: parse(row.previous_state, null), new_state: parse(row.new_state), command_payload: parse(row.command_payload),
    }))} />
  </Panel>;
}

function Insurance(p: WorkspaceProps) {
  const [kind, id] = (p.insuranceRecord || '').split(':', 2);
  const historical = id && ['insurance_checks', 'insurance_claims'].includes(kind);
  return <InsuranceCases p={p} historicalRecord={historical ? <InsuranceRecord key={p.insuranceRecord} p={p} kind={kind} id={id} /> : undefined} />;
}

function Pharmacy(p: WorkspaceProps) {
  const { showAll, setAll, filter } = useVisitScope(p);
  return <><p className="muted">Availability checks do not reserve stock.</p>
    <Tabs p={p} name="pharmacy" choices={['Collection status', 'Authorised request', 'Results & history', 'Request availability', 'Demo fixtures']}
      actions={tab => p.encounterId && (tab === 'Collection status' || tab === 'Results & history')
        ? <VisitScope showAll={showAll} setAll={setAll} /> : null}>{tab => {
      if (tab === 'Collection status') return <PharmacyCollectionQueue p={p} collections={filter(rows(p, 'pharmacy_collections'))} />;
      if (tab === 'Authorised request') return <PharmacyCollectionRequest key={selectedActiveVisit(p)?.encounter_id} p={p} />;
      if (tab === 'Demo fixtures') return <Panel title="Demo inventory"><Records rows={[{ medication_code: 'MED-DEMO-A', units: 24 }, { medication_code: 'MED-DEMO-B', units: 0 }, { medication_code: 'MED-DEMO-C', units: 5 }]} /></Panel>;
      if (tab !== 'Results & history') return <PharmacyAvailabilityRequest key={selectedActiveVisit(p)?.encounter_id} p={p} />;
      return <Panel title="Saved inventory checks">
        <DateFilter storageKey={scoped(p, 'dates:pharmacy:results')} rows={filter(rows(p, 'pharmacy_checks'))} fields={['requested_at', 'completed_at', 'updated_at']}>
          {dated => <><Records rows={dated} columns={['patient_id', 'medication_code', 'quantity', 'status', 'available_quantity', 'completed_at']} />
            <RecordPicker p={p} name="pharmacy check" data={dated} id="request_id"
              label={r => `${r.patient_id} · ${r.medication_code} · ${r.request_id.slice(0, 8)}`}>
              {row => <DepartmentDetails p={p} department="pharmacy" row={row} />}
            </RecordPicker>
          </>}
        </DateFilter>
      </Panel>;
    }}</Tabs></>;
}
function Laboratory(p: WorkspaceProps) {
  const { showAll, setAll, filter } = useVisitScope(p);
  const visit = selectedActiveVisit(p);
  return <><p className="muted">Synthetic laboratory workflow and demonstration thresholds.</p>
    <Tabs p={p} name="labs" choices={['Requests', 'Request lab test']}>{tab => tab === 'Request lab test'
      ? visit ? <LabPanelRequest key={visit.encounter_id} p={p} visit={visit} onOpen={id => selectSource(p, 'lab_results', id)} />
        : <Panel title="Request a laboratory panel"><ReadOnly p={p} roles={['admin', 'nurse']}><VisitRequired visit={selectedFormEncounter(p)} /></ReadOnly></Panel>
      : <LabRequests p={p} data={filter(rows(p, 'labs'))} openReview={review => openLaboratoryReview(p, review)}>
        {p.encounterId && <VisitScope showAll={showAll} setAll={setAll} />}
      </LabRequests>}</Tabs></>;
}

function SavedSources({ p, context, work }: { p: WorkspaceProps; context: Row; work?: Row[] }) {
  return <div className="saved-sources"><p className="muted">Saved source snapshot captured {timeMYT(context.captured_at)}. Current records may differ.</p>
    <details><summary>Review source records and capture time</summary><p>Exact capture: <code>{context.captured_at || 'Not recorded'}</code></p>{Object.entries({ alerts: 'Reviews', decisions: 'Saved staff reviews', appointments: 'Appointments', labs: 'Simulated labs', pharmacy_checks: 'Mock pharmacy checks', pharmacy_collections: 'Synthetic pharmacy collections', insurance_checks: 'Mock insurance checks', insurance_claims: 'Synthetic insurance claims', events: 'Worker events', priority_proposals: 'Priority proposals', handovers: 'Previous handovers', handover_tasks: 'Previous tasks' }).map(([key, title]) => <div className="source-group" key={key}><h4>{title}</h4><Records rows={context[key] || []} columns={Object.keys(context[key]?.[0] || {})} />{p.canOpenWorkspace(SOURCE_PAGES[key]) && (['insurance_checks', 'insurance_claims'].includes(key)
      ? <InsuranceRecordLinks p={p} kind={key} data={context[key] || []} />
      : key === 'labs' ? (context.labs || []).map((entry: Row) => <button key={entry.result_id} className="button secondary" type="button" onClick={() => {
        if (context.encounter?.encounter_id) p.onEncounter(context.encounter.encounter_id);
        selectSource(p, 'lab_results', entry.result_id);
      }}>Open {entry.test_name} request · {entry.result_id.slice(0, 8)}</button>)
      : <button className="button secondary" type="button" onClick={() => {
        if (context.encounter?.encounter_id) p.onEncounter(context.encounter.encounter_id);
        p.onNavigate(SOURCE_PAGES[key]);
      }}>Open current {title.toLowerCase()}</button>)}</div>)}{work && <><h4>Outstanding work at capture</h4><Records rows={work} /></>}
      {context.insurance_cases?.map((entry: Row) => <button key={entry.case_id} type="button" className="button secondary" onClick={() => selectSource(p, 'insurance_cases', entry.case_id)}>Open insurance case · {entry.patient_name}</button>)}</details>
  </div>;
}
function DraftEditor({ p, draft, activeVisit, onSelect }: { p: WorkspaceProps; draft: Row; activeVisit: boolean; onSelect: (id: string) => void }) {
  const context = parse(draft.source_snapshot);
  const requiredReviews = (context.alerts || []).filter((alert: Row) => context.alert_ref_purposes?.[alert.alert_id] === 'requires_review');
  const receivers = rows(p, 'handover_staff').filter(r => r.username !== p.actor.username);
  const [fields, setFields] = useDraft(scoped(p, `draft-review:${draft.draft_id}`), { summary: draft.generated_summary as string, tasks: (parse(draft.generated_tasks, []) as string[]).join('\n'), receiving_owner: receivers[0]?.username || '', reviewed: false });
  const submit = useOperation(p, `draft-submit:${draft.draft_id}`, 'create_handover', 'handover_id');
  const replacement = useOperation(p, `draft-replace:${draft.draft_id}`, 'prepare_handover', 'draft_id');
  const submitted = rows(p, 'handovers').find(h => h.source_draft_id === draft.draft_id);
  return <>{requiredReviews.length > 0 && <section><h3>Required reviews at capture</h3>
    <ul>{requiredReviews.map((a: Row) => <li key={a.alert_id}>{a.urgency ? `Current urgency · ${a.urgency}` : 'Review without assigning priority'} · {a.owner || 'Nurse / Admin queue'} · {timeMYT(a.created_at)}</li>)}</ul>
  </section>}<SavedSources p={p} context={context} work={parse(draft.outstanding_work, [])} />
    {submitted ? <><p>This draft was submitted to {submitted.receiving_owner}: <Status value={submitted.status} /></p><p className="handover-summary">{submitted.summary}</p></> : !activeVisit ? <><p className="handover-summary">{draft.generated_summary}</p><ul>{(parse(draft.generated_tasks, []) as string[]).map((task, index) => <li key={index}>{task}</li>)}</ul></> : <>
    <CommandForm cmd={submit} label="Submit reviewed handover" newLabel="New submission command" disabled={!receivers.length} onSubmit={() => submit.submit({ patient_id: draft.patient_id, encounter_id: draft.encounter_id, receiving_owner: fields.receiving_owner, summary: fields.summary, tasks: fields.tasks.split('\n').map(line => line.trim()).filter(Boolean), draft_id: draft.draft_id, reviewed: fields.reviewed })}>
      <Field label="Review draft summary"><textarea required maxLength={2000} rows={9} value={fields.summary} onChange={e => setFields({ ...fields, summary: e.target.value })} /></Field><Field label="Administrative tasks (one per line)"><textarea maxLength={10020} rows={6} value={fields.tasks} onChange={e => setFields({ ...fields, tasks: e.target.value })} /></Field><Field label="Receiving staff member"><select required value={fields.receiving_owner} onChange={e => setFields({ ...fields, receiving_owner: e.target.value })}>{receivers.map(r => <option key={r.username} value={r.username}>{r.username} · {r.role}</option>)}</select></Field>
      <label className="check"><input type="checkbox" required checked={fields.reviewed} onChange={e => setFields({ ...fields, reviewed: e.target.checked })} />I reviewed the source records, summary and administrative tasks</label><p className="muted">Add up to 20 manual tasks. Linked reviews follow their source.</p>
    </CommandForm>{!receivers.length && <div className="notice">Another active nurse or administrator is required as receiver. Provision staff through the existing management CLI.</div>}
    <details><summary>Prepare a replacement after source changes</summary><CommandForm cmd={replacement} label="Prepare replacement draft" onSubmit={() => replacement.submit({ patient_id: draft.patient_id, encounter_id: draft.encounter_id }, result => onSelect(result.draft_id))}><p className="muted">Creates a fresh source snapshot. Review its saved facts again before submitting.</p></CommandForm></details></>}
  </>;
}
function HandoverDrafts(p: WorkspaceProps) {
  const encounter = selectedFormEncounter(p);
  if (!encounter) return <Panel title="Prepare an administrative handover draft"><VisitRequired /></Panel>;
  return <HandoverDraftsForVisit key={encounter.encounter_id} p={p} encounter={encounter} />;
}
function HandoverDraftsForVisit({ p, encounter }: { p: WorkspaceProps; encounter: Row }) {
  const owned = rows(p, 'handover_drafts').filter(d =>
    d.prepared_by === p.actor.username && d.encounter_id === encounter.encounter_id && d.patient_id === encounter.patient_id);
  const [selected, setSelected] = useDraft(scoped(p, encounterFormKey('selection:draft', encounter)), '');
  const cmd = useOperation(p, 'prepare-handover', 'prepare_handover', 'draft_id', encounter);
  const existing = rows(p, 'handovers').some(h => h.encounter_id === encounter.encounter_id && h.workflow_version === 1 && ['pending', 'acknowledged'].includes(h.status));
  const draft = owned.find(d => d.draft_id === selected) || owned[0];
  return <div className="staff-stack"><Panel title="Prepare an administrative handover draft">{encounterIsActive(encounter) ? <CommandForm cmd={cmd} label="Prepare new handover draft" disabled={existing} onSubmit={() => cmd.submit({ patient_id: encounter.patient_id, encounter_id: encounter.encounter_id }, result => setSelected(result.draft_id))}>
    <p className="muted">Preparing a draft does not transfer responsibility.</p></CommandForm> : <VisitRequired visit={encounter} />}{existing && <div className="notice">This encounter has an open handover. Complete or cancel it before preparing another.</div>}</Panel>
    <Panel title="Review prepared draft">{draft ? <><Field label="Saved draft"><select value={draft.draft_id} onChange={e => setSelected(e.target.value)}>{owned.map(d => <option key={d.draft_id} value={d.draft_id}>{d.encounter_id} · {timeMYT(d.captured_at)} · {d.draft_id.slice(0, 8)}{d.is_simulation ? ' · Simulation' : ''}</option>)}</select></Field><p className="muted">Patient {draft.patient_id} · Encounter {draft.encounter_id} · Prepared by {draft.prepared_by} · Generator {draft.generator_version}</p><DraftEditor key={draft.draft_id} p={p} draft={draft} activeVisit={encounterIsActive(encounter)} onSelect={setSelected} /></> : <div className="notice">No saved drafts for this visit.</div>}</Panel></div>;
}
function ManualHandover(p: WorkspaceProps) {
  const encounter = selectedFormEncounter(p);
  return <Panel title="Create a manual handover">
    {encounter ? <ManualHandoverForm key={scoped(p, encounterFormKey('manual-handover', encounter))} p={p} encounter={encounter} />
      : <VisitRequired />}
  </Panel>;
}

function ManualHandoverForm({ p, encounter }: { p: WorkspaceProps; encounter: Row }) {
  const key = 'manual-handover';
  const receivers = rows(p, 'handover_staff').filter(r => r.username !== p.actor.username);
  const [draft, setDraft] = useDraft(scoped(p, encounterFormKey(key, encounter)), { receiving_owner: receivers[0]?.username || '', summary: '', tasks: '' });
  const cmd = useOperation(p, key, 'create_handover', 'handover_id', encounter);
  const isActive = encounterIsActive(encounter);
  return <><CommandForm cmd={cmd} label="Create handover" newLabel="New handover" disabled={!cmd.locked && (!isActive || !receivers.length)} onSubmit={() => {
    if (cmd.locked) { void cmd.submit({}); return; }
    if (!isActive || !receivers.length) return;
    void cmd.submit({ patient_id: encounter.patient_id, encounter_id: encounter.encounter_id, receiving_owner: draft.receiving_owner, summary: draft.summary, tasks: draft.tasks.split('\n').map(line => line.trim()).filter(Boolean) });
  }}>
    <Field label="Receiving staff member"><select required value={draft.receiving_owner} onChange={e => setDraft({ ...draft, receiving_owner: e.target.value })}>{receivers.map(r => <option value={r.username} key={r.username}>{r.username} · {r.role}</option>)}</select></Field><Field label="Handover summary"><textarea required maxLength={2000} rows={5} value={draft.summary} onChange={e => setDraft({ ...draft, summary: e.target.value })} /></Field><Field label="Administrative tasks (one per line)"><textarea maxLength={10020} rows={5} value={draft.tasks} onChange={e => setDraft({ ...draft, tasks: e.target.value })} /></Field><p className="muted">Add up to 20 manual tasks, each up to 500 characters.</p>
  </CommandForm>{!isActive && <VisitRequired visit={encounter} />}{!receivers.length && <div className="notice">Create another active nurse or administrator through the existing management CLI.</div>}</>;
}
function HandoverDecision({ p, handover, selectedTaskId }: { p: WorkspaceProps; handover: Row; selectedTaskId?: string }) {
  const refs = rows(p, 'handover_alert_refs').filter(r => r.handover_id === handover.handover_id);
  const matches = rows(p, 'handover_legacy_matches').filter(r => r.handover_id === handover.handover_id);
  const blocked = matches.length > 0 || refs.some(r => r.blocks_completion);
  const tasks: Row[] = handover._tasks ?? rows(p, 'handover_tasks').filter(t => t.handover_id === handover.handover_id);
  const pending = tasks.filter(t => t.status === 'pending' && !refs.some(r => r.legacy_task_id === t.task_id) && !matches.some(m => m.task_id === t.task_id));
  const receiver = handover.receiving_owner === p.actor.username;
  const owner = handover.status === 'pending' ? handover.outgoing_owner : handover.receiving_owner;
  let choices: [string, string][] = [];
  if (receiver && handover.status === 'pending') {
    choices.push(['acknowledge', 'Acknowledge handover receipt']);
    if (!pending.length && !blocked) choices.push(['receive_and_finish', 'Receive and finish handover']);
  }
  if (receiver && handover.status === 'acknowledged') {
    if (pending.length) choices.push(['complete_task', 'Complete selected task']);
    if (!blocked && pending.length === 1) choices.push(['complete_task_and_finish', 'Complete selected task and finish handover']);
    if (!blocked && !pending.length) choices.push(['complete', 'Complete handover']);
  }
  if (['pending', 'acknowledged'].includes(handover.status) && (owner === p.actor.username || p.actor.role === 'admin')) {
    if (matches.length) choices.unshift(['reconcile_refs', 'Link verified checklist copies to reviews']);
    choices.push(['cancel', 'Cancel handover']);
  }
  const targetKey = scoped(p, `handover-task:${handover.handover_id}`);
  if (selectedTaskId) choices = choices.filter(([v]) => v === 'complete_task' || v === 'complete_task_and_finish');
  const target = selectedTaskId || parse(sessionStorage.getItem(`hwa:draft:${targetKey}`), '') as string;
  const [draft, setDraft] = useDraft(scoped(p, `handover-decision:${handover.handover_id}:${handover.revision}:${target}`), { action: choices[0]?.[0] === 'cancel' ? '' : choices[0]?.[0] || '', task_id: target || pending[0]?.task_id || '', reason: '' });
  const cmd = useOperation(p, `handover-decision:${handover.handover_id}:${handover.revision}:${target}`, 'decide_handover', 'command_id');
  if (!can(p, ['admin', 'nurse']) || handover.workflow_version !== 1 || !choices.length) return <p className="muted">Only the named receiver can acknowledge or complete work. The current owner or administrator can cancel an unfinished handover.</p>;
  const action = choices.some(([v]) => v === draft.action) ? draft.action : '';
  const needsTask = action === 'complete_task' || action === 'complete_task_and_finish';
  const task = pending.find(t => t.task_id === (selectedTaskId || draft.task_id));
  return <><CommandForm cmd={cmd} label="Save handover decision" newLabel="New handover command" submitDisabled={!cmd.locked && (!action || (needsTask && !task))} onSubmit={() => cmd.submit({ handover_id: handover.handover_id, revision: handover.revision, action, reason: draft.reason, task_id: needsTask ? task?.task_id : null })}><Field label="Handover action"><select required value={action} onChange={e => setDraft({ ...draft, action: e.target.value })}>{!action && <option value="">Select action</option>}{choices.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></Field>
    {needsTask && <Field label="Pending task"><select required disabled={Boolean(selectedTaskId)} value={task?.task_id || ''} onChange={e => setDraft({ ...draft, task_id: e.target.value })}>{!task && <option value="">Select a pending task</option>}{pending.map(t => <option value={t.task_id} key={t.task_id}>{t.description}</option>)}</select></Field>}
    {action === 'reconcile_refs' && <ul>{matches.map(m => <li key={m.task_id}>{tasks.find(t => t.task_id === m.task_id)?.description} → {rows(p, 'alerts').find(a => a.alert_id === m.alert_id)?.indicator}</li>)}</ul>}
    <Reason value={draft.reason} onChange={reason => setDraft({ ...draft, reason })} /></CommandForm>{blocked && <p className="notice">A linked review still requires attention before this handover can finish.</p>}</>;
}
function HandoverDetails({ p, handover }: { p: WorkspaceProps; handover: Row }) {
  const refs = rows(p, 'handover_alert_refs').filter(r => r.handover_id === handover.handover_id);
  const sources = new Map<string, Row[]>();
  for (const ref of refs) {
    const id = ref.effective_alert_id || ref.alert_id;
    if (!sources.has(id)) sources.set(id, []);
    sources.get(id)!.push(ref);
  }
  const tasks = (handover._tasks || []).filter((t: Row) => !refs.some(r => r.legacy_task_id === t.task_id));
  const draft = rows(p, 'handover_drafts').find(d => d.draft_id === handover.source_draft_id);
  return <><div className="staff-facts"><div><span>Status</span><Status value={handover.status} /></div><div><span>Outgoing owner</span><strong>{handover.outgoing_owner || 'Legacy record'}</strong></div><div><span>Receiving owner</span><strong>{handover.receiving_owner || 'Legacy record'}</strong></div><div><span>Task progress</span><strong>{tasks.filter((t: Row) => t.status === 'completed').length}/{tasks.length}</strong></div></div>
    <p className="handover-summary">{handover.summary}</p>
    {!!refs.length && <section><h3>Linked reviews</h3><ul>{Array.from(sources, ([id, linked]) => {
      const source = rows(p, 'alerts').find(a => a.alert_id === id);
      const required = linked.some(r => r.purpose === 'requires_review');
      return <li key={id}><div className="linked-review-row"><span>{source?.indicator || 'Source unavailable'} · {required ? 'Required review' : 'Context'} · {linked[0].status}
        {linked.some(r => r.after_capture) && <small> · Raised after handover capture</small>}
        {linked.length > 1 && <small> · {linked.length} captured sources</small>}
        </span>{source && <button type="button" className="button secondary" onClick={() => {
          if (source.lab_review_kind) openLaboratoryReview(p, source);
          else { p.onEncounter(handover.encounter_id); selectSource(p, 'alerts', id); }
        }}>Inspect review</button>}</div></li>;
    })}</ul></section>}<Records rows={tasks} columns={['description', 'status', 'completed_by', 'completed_at', 'completion_note']} /><p className="muted">Created {timeMYT(handover.created_at)} · Source draft {handover.source_draft_id || 'Manual handover'}</p><SavedSources p={p} context={parse(handover.context_snapshot)} work={draft ? parse(draft.outstanding_work, []) : undefined} /><HandoverDecision p={p} handover={handover} /><History p={p} name="Handover history" rows={rows(p, 'handover_history').filter(h => h.handover_id === handover.handover_id)} columns={['recorded_at', 'actor', 'action', 'reason']} />
  </>;
}
function HandoverQueue({ p, handovers }: { p: WorkspaceProps; handovers: Row[] }) {
  const [queue, setQueue] = useDraft(scoped(p, 'handover-queue'), 'Incoming');
  useEffect(() => { const update = () => { const saved = sessionStorage.getItem(`hwa:draft:${scoped(p, 'handover-queue')}`); if (saved) setQueue(parse(saved, 'Incoming')); }; window.addEventListener('hwa:source-selection', update); return () => window.removeEventListener('hwa:source-selection', update); }, [p.actor.username]);
  const data = handovers.filter(h => queue === 'All handovers' || (queue === 'Incoming' ? h.receiving_owner : h.outgoing_owner) === p.actor.username).map(h => ({ ...h, _tasks: rows(p, 'handover_tasks').filter(t => t.handover_id === h.handover_id) }));
  return <Panel title="Handovers and task progress"><Field label="Responsibility queue"><select value={queue} onChange={e => setQueue(e.target.value)}>{['Incoming', 'Outgoing', 'All handovers'].map(v => <option key={v}>{v}</option>)}</select></Field><Records rows={data} columns={['handover_id', 'patient_id', 'status', 'outgoing_owner', 'receiving_owner', 'updated_at']} /><RecordPicker p={p} name="handover" data={data} id="handover_id" label={h => `${h.encounter_id} · ${h.status} · ${h.receiving_owner || 'Legacy'} · ${h.handover_id.slice(0, 8)}`}>{h => <FrozenReview row={h} label="Handover">{saved => <HandoverDetails p={p} handover={saved} />}</FrozenReview>}</RecordPicker></Panel>;
}
function Handovers(p: WorkspaceProps) {
  const { showAll, setAll, filter } = useVisitScope(p);
  return <><p className="muted">Transfer responsibility explicitly, acknowledge receipt and track outstanding administrative work.</p>
    <Tabs p={p} name="Handovers" choices={['Review prepared draft', 'Handovers & progress', 'Create handover']}
      actions={tab => p.encounterId && tab === 'Handovers & progress' ? <VisitScope showAll={showAll} setAll={setAll} /> : null}>
      {tab => tab === 'Handovers & progress' ? <HandoverQueue p={p} handovers={filter(rows(p, 'handovers'))} />
        : <ReadOnly p={p} roles={['admin', 'nurse']}>{tab === 'Create handover' ? <ManualHandover {...p} /> : <HandoverDrafts {...p} />}</ReadOnly>}
    </Tabs></>;
}

const FORECAST_REASONS: Record<string, string> = { no_as_of_observations: 'No observations were available at this prediction time.', need_four_timepoints_spanning_15_minutes: 'At least four reading sets spanning 15 minutes are required.', history_gap_exceeds_10_minutes: 'The history has a gap longer than ten minutes.', current_snapshot_not_ready: 'The latest readings are incomplete, invalid, stale or outside simulation scope.', current_snapshot_older_than_5_minutes: 'The latest reading set was over five minutes old.', current_measurement_older_than_5_minutes: 'At least one measurement was over five minutes old.', already_high_or_critical: 'Current reference urgency was already high or critical. Use the current assessment.', prior_high_or_critical_in_supplied_history: 'A high or critical state was already recorded; this model predicts the first event only.', conflicting_latest_snapshots: 'The latest reading sets conflict; review the saved readings.', conflicting_measurements_at_same_time: 'Different readings share the same measurement time.' };
function ForecastHeading({ p, row, visit, card = false, compact = false }: { p: WorkspaceProps; row: Row; visit: string; card?: boolean; compact?: boolean }) {
  const ready = row.prediction_status === 'ready' && row.probability != null;
  const end = ready ? forecastWindowEnd(row.prediction_as_of, row.horizon_minutes) : null;
  const ended = useForecastWindowEnded(end, forecastSimulationTime(rows(p, 'encounters'), row));
  const evidence = parse(row.evidence) || {};
  const reason = ageIssueMessage(evidence.reference) || FORECAST_REASONS[evidence.reason] || 'No score was produced. See the saved evidence for details.';
  const windowState = !end || ended === null ? 'Forecast expiry is unknown.' : ended ? 'Historical forecast · Window ended' : 'Window active';
  if (compact) return <>
    <span className="record-row-title"><strong>{timeMYT(row.prediction_as_of)}</strong>
      {ready && <b>{forecastScore(row.probability)}</b>}</span>
    <span>{ready ? windowState : reason}</span>{visit && <span>{visit}</span>}
  </>;
  if (card) return <>
    <h3>{forecastStatus(row.prediction_status)}</h3><p>{visit} · {timeMYT(row.prediction_as_of)}</p>
    <p className="review-card-next">{ready ? windowState : reason}</p>
  </>;
  return <>
    <span className="history-report-identity"><strong>{forecastStatus(row.prediction_status)}</strong>
      <span>{visit} · {timeMYT(row.prediction_as_of)}</span></span>
    <span className="history-report-result">{ready ? <>
      <strong>Forecast score <span>{forecastScore(row.probability)}</span></strong>
      <span>{windowState}</span>
    </> : <span>{reason}</span>}</span>
  </>;
}

function ForecastMetrics({ row }: { row: Row }) {
  const evidence = parse(row.evidence) || {};
  const ready = row.prediction_status === 'ready' && row.probability != null;
  return <section className="card-model-output"><h4>Future forecast</h4>
    <dl className="forecast-metrics">
      <div><dt>Forecast score</dt><dd>{ready ? forecastScore(row.probability) : 'Unavailable'}</dd></div>
      <div><dt>Forecast window</dt><dd>{row.horizon_minutes ? `${row.horizon_minutes} min` : 'Unavailable'}</dd></div>
      <div><dt>Reference urgency</dt><dd>{evidence.reference?.urgency_label || row.reference?.urgency_label || 'Incomplete'}</dd></div>
    </dl>
    {ready && row.threshold != null && <p>{row.probability >= row.threshold ? 'Reached' : 'Below'} the {forecastThreshold(row.threshold)} simulation review threshold.</p>}
  </section>;
}

function ForecastDetails({ p, row, card = false }: { p: WorkspaceProps; row: Row; card?: boolean }) {
  const evidence = parse(row.evidence) || {};
  const ready = row.prediction_status === 'ready' && row.probability != null;
  const end = forecastWindowEnd(row.prediction_as_of, row.horizon_minutes);
  const linkedReview = rows(p, 'alerts').find(alert => alert.forecast_prediction_id === row.forecast_prediction_id && alert.encounter_id === row.encounter_id && alert.patient_id === row.patient_id);
  return <>
    {!card && <p>Reference urgency at prediction <strong>{evidence.reference?.urgency_label || 'Incomplete'}</strong></p>}
    {ready && <>
      <p>Prediction window {timeMYT(row.prediction_as_of)} to {timeMYT(end)}</p>
      {!card && row.threshold != null && <p className="notice">{row.probability >= row.threshold ? 'Reached' : 'Below'} the {forecastThreshold(row.threshold)} simulation review threshold.</p>}
    </>}
    <Evidence title="Technical details" value={{ ...row, evidence }} />
    {linkedReview && p.canOpenWorkspace('observations') && <button type="button" className="button secondary" onClick={() => { p.onEncounter(row.encounter_id); selectSource(p, 'alerts', linkedReview.alert_id); }}>Open staff review queue</button>}
  </>;
}
function Forecasts(p: WorkspaceProps) {
  const { showAll, setAll, filter } = useVisitScope(p);
  const forecasts = filter(rows(p, 'forecasts'));
  return <><p className="muted">The forecast flags a possible first High or Critical reference state within 30 minutes. It uses synthetic data and has not been clinically validated.</p>
    <Panel>
      <div className="forecast-queue-heading">
        <h2>Future warning forecasts</h2>
        {p.encounterId && <VisitScope showAll={showAll} setAll={setAll} />}
      </div>
      {latestForecastRequests(filter(rows(p, 'forecast_requests')), forecasts).map(request => <ForecastRequestNotice key={request.event_id} request={request} onInspect={p.canOpenWorkspace('activity') ? () => selectSource(p, 'events', request.event_id) : undefined} />)}
      <RecordBrowser p={p} name="forecast" data={forecasts}
        summary={(row, visit) => <ForecastHeading p={p} row={row} visit={visit} compact />}
        id="forecast_prediction_id" showAll={showAll}
        heading={(row, visit) => <ForecastHeading p={p} row={row} visit={visit} card />}
        overview={row => <ForecastMetrics row={row} />}>
        {row => <ForecastDetails p={p} row={row} card />}
      </RecordBrowser>
    </Panel></>;
}

function outstanding(p: WorkspaceProps, encounter: Row): Row[] {
  const filter = (key: string) => rows(p, key).filter(r => r.encounter_id === encounter.encounter_id && r.patient_id === encounter.patient_id);
  const work: Row[] = [];
  const add = (action: string, owner: string, state: string, page: string, table: string, id: string) => work.push({ work: action, owner, state, workspace: page, source_table: table, source_id: id });
  const alerts = filter('alerts');
  alerts.filter(a => !a.lab_review_kind && a.status !== 'resolved').forEach(a => add('Review advisory alert', a.owner || 'Nurse/admin review queue', a.status, 'observations', 'alerts', a.alert_id));
  filter('appointments').forEach(a => { const action: Record<string, string> = { pending: 'Await Scheduler Agent assessment', proposed: 'Review and confirm appointment proposal', unavailable: 'Review unavailable request; cancel before replacing', confirmed: 'Track appointment; record completion after slot ends' }; if (action[a.status]) add(action[a.status], a.owner || a.requested_by || 'Scheduling staff', a.status, 'scheduling', 'appointments', a.appointment_id); });
  filter('labs').forEach(lab => {
    const workByStage: Record<string, [string, string]> = {
      pending: ['Await simulated lab result', lab.requested_by || 'Nursing'], failed: ['Inspect failed lab request', lab.requested_by || 'Nursing'],
      requested: ['Collect specimen', 'Nursing'], specimen_collected: ['Accept or reject specimen', 'Laboratory'],
      specimen_received: ['Start processing', 'Laboratory'], processing: ['Enter results for verification', 'Laboratory'],
      pending_verification: ['Verify and release results', 'Laboratory'], rejected: ['Recollect specimen', 'Nursing'],
    };
    const next = workByStage[lab.status];
    const activeRecollection = lab.status === 'rejected' && alerts.some(alert => alert.lab_result_id === lab.result_id
      && alert.lab_review_kind === 'recollection' && alert.status !== 'resolved');
    if (next && !activeRecollection) add(next[0], next[1], lab.status, 'labs', 'lab_results', lab.result_id);
  });
  filter('pharmacy_collections').forEach(c => { const action: Record<string, string> = { requested: 'Pharmacy staff to review the authorised synthetic collection request', preparing: 'Pharmacy staff to update synthetic preparation status', ready: 'Confirm synthetic collection explicitly with pharmacy staff' }; if (action[c.status]) add(action[c.status], 'Pharmacy staff', c.status, 'pharmacy', 'pharmacy_collections', c.collection_id); });
  filter('pharmacy_checks').forEach(c => { const action: Record<string, string> = { pending: 'Await pharmacy check', failed: 'Inspect pharmacy failure; submit a new check if needed', unavailable: 'Review unavailable mock inventory', unknown: 'Review unknown mock inventory' }; if (action[c.status]) add(action[c.status], c.requested_by, c.status, 'pharmacy', 'pharmacy_checks', c.request_id); });
  filter('insurance_cases').forEach(c => { if (c.next_action) add(c.next_action.label, c.next_action.owner, c.stage, 'insurance', 'insurance_cases', c.case_id); });
  filter('insurance_checks').forEach(c => { const action: Record<string, string> = { pending: 'Await eligibility check', failed: 'Inspect insurance service failure', ineligible: 'Review ineligible mock policy', unknown: 'Review unknown eligibility' }; if (action[c.status]) add(action[c.status], c.requested_by, c.status, 'insurance', 'insurance_checks', c.request_id); });
  filter('insurance_claims').forEach(c => { const action: Record<string, string> = { requested: 'Insurance staff to record simulated claim submission', submitted: 'Insurance staff to record a simulated claim decision' }; if (action[c.status]) add(action[c.status], 'Insurance staff', c.status, 'insurance', 'insurance_claims', c.claim_id); });
  filter('handovers').filter(h => h.workflow_version === 1 && ['pending', 'acknowledged'].includes(h.status)).forEach(h => {
    if (h.status === 'pending') add('Acknowledge handover receipt', h.receiving_owner, h.status, 'handovers', 'handovers', h.handover_id);
    const pending = rows(p, 'handover_tasks').filter(t => t.handover_id === h.handover_id && t.status === 'pending');
    pending.forEach(t => add(t.description, h.status === 'pending' ? h.outgoing_owner : h.receiving_owner, 'pending handover task', 'handovers', 'handover_tasks', t.task_id));
    if (h.status === 'acknowledged' && !pending.length) add('Complete acknowledged handover', h.receiving_owner, h.status, 'handovers', 'handovers', h.handover_id);
  });
  filter('events').forEach(e => {
    if (e.processing_status === 'failed') add(p.canOpenWorkspace('activity') ? 'Inspect failed worker event' : 'An administrator can inspect the failed event', 'Administrator', 'failed', 'activity', 'workflow_events', e.event_id);
    else if (e.processing_status === 'pending' && !['lab.requested', 'schedule.requested', 'pharmacy.requested', 'insurance.requested'].includes(e.event_type)) add('Track pending worker processing', 'Worker / administrator', 'pending', 'activity', 'workflow_events', e.event_id);
  });
  const appointments = new Set(filter('appointments').map(a => a.appointment_id));
  rows(p, 'schedule_priority_proposals').filter(q => appointments.has(q.appointment_id) && q.status === 'pending').forEach(q => add('Review pending queue priority proposal', 'Nurse/admin/scheduler', q.status, 'scheduling', 'schedule_priority_proposals', q.proposal_id));
  if (!p.canOpenWorkspace('inbox') || !p.state.review_inbox) return work;
  const projection = filter('review_inbox');
  const represented = new Set(projection.map(r => JSON.stringify([r.source_table, r.source_id])));
  const departmentWork = work.filter(r => !['alerts', 'handovers', 'handover_tasks'].includes(r.source_table)
    && !represented.has(JSON.stringify([r.source_table, r.source_id])));
  const inboxWork = projection.filter(inboxNeedsAttention).map(item => ({
    work: item.title, owner: item.owner || (item.source_table === 'alerts' ? 'Nurse / Admin queue' : ''), state: item.status,
    workspace: 'inbox', source_table: item.source_table, source_id: item.source_id, item,
  }));
  return [...inboxWork, ...departmentWork];
}

function openInboxSource(p: WorkspaceProps, item: Row) {
  if (!p.canOpenWorkspace('inbox')) return;
  p.onEncounter(item.encounter_id);
  const prefix = scoped(p, 'inbox');
  sessionStorage.setItem(prefix + ':target', inboxSourceKey(item));
  sessionStorage.setItem('hwa:draft:' + prefix + ':scope', JSON.stringify('all'));
  sessionStorage.setItem('hwa:draft:' + prefix + ':origin', JSON.stringify('all'));
  sessionStorage.setItem('hwa:draft:' + prefix + ':tab', JSON.stringify(inboxNeedsAttention(item) ? 'work' : 'history'));
  p.onNavigate('inbox');
}
function openLaboratoryReview(p: WorkspaceProps, review: Row) {
  const item = rows(p, 'review_inbox').find(row => row.source_table === 'alerts' && row.source_id === review.alert_id);
  if (item && p.canOpenWorkspace('inbox')) openInboxSource(p, item);
  else if (p.canOpenWorkspace('labs')) {
    p.onEncounter(review.encounter_id);
    selectSource(p, 'lab_results', review.lab_result_id);
  }
}
const WORKFLOW_DEPARTMENTS = [
  { name: 'Advisory alerts', table: 'alerts', page: 'observations', columns: ['kind', 'status', 'owner', 'staff_urgency'] },
  { name: 'Appointments', table: 'appointments', page: 'scheduling', columns: ['status', 'requested_by', 'owner', 'source_alert_id'] },
  { name: 'Labs', table: 'labs', page: 'labs', columns: ['test_name', 'status', 'requested_by'] },
  { name: 'Pharmacy availability', table: 'pharmacy_checks', page: 'pharmacy', columns: ['medication_code', 'status', 'requested_by'] },
  { name: 'Pharmacy collections', table: 'pharmacy_collections', page: 'pharmacy', columns: ['medication_code', 'status', 'requested_by'] },
  { name: 'Insurance eligibility', table: 'insurance_checks', page: 'insurance', columns: ['policy_id', 'status', 'requested_by', 'result_reason', 'failure_reason'] },
  { name: 'Insurance claims', table: 'insurance_claims', page: 'insurance', columns: ['claim_reference', 'amount', 'purpose', 'status', 'requested_by'] },
  { name: 'Handovers', table: 'handovers', page: 'handovers', columns: ['status', 'outgoing_owner', 'receiving_owner'] },
];
const WORKFLOW_DOMAINS: Record<WorkflowDomain, string> = { registration: 'Registration', observations: 'Observations', forecasts: 'Forecasts', labs: 'Laboratory', scheduling: 'Scheduling', handovers: 'Handovers', pharmacy: 'Pharmacy', insurance: 'Insurance' };
function JourneyDepartments({ p, encounterId, filter }: { p: WorkspaceProps; encounterId: string; filter: (key: string) => Row[] }) {
  const domains = p.workflowSummary?.find(summary => summary.encounter_id === encounterId)?.domains;
  const statuses = (Object.keys(WORKFLOW_DOMAINS) as WorkflowDomain[]).flatMap(domain => {
    const page = domain === 'registration' ? 'patients' : domain;
    return !p.canOpenWorkspace(page) && domains?.[domain] ? [{ department: WORKFLOW_DOMAINS[domain], status: domains[domain] }] : [];
  });
  return <div className="staff-stack">
    {!!statuses.length && <Panel title="Other department statuses"><Records rows={statuses} columns={['department', 'status']} /></Panel>}
    <div className="grid-2">{WORKFLOW_DEPARTMENTS.filter(department => p.canOpenWorkspace(department.page)).map(({ name, table, page, columns }) => {
      const data = filter(table).filter(row => table !== 'alerts' || !row.lab_review_kind);
      return <Panel title={name} key={table}>
        <Records rows={table === 'insurance_claims' ? data.map(row => ({ ...row, amount: formatClaimAmount(row.amount_sen) })) : data} columns={columns} />
        {page === 'insurance' ? <InsuranceRecordLinks p={p} kind={table} data={data} />
          : <button type="button" className="button secondary" onClick={() => p.onNavigate(page)}>Open {name.toLowerCase()}</button>}
      </Panel>;
    })}</div>
  </div>;
}
function Journey(p: WorkspaceProps) {
  const visit = selectedFormEncounter(p);
  if (!visit) return <div className="notice">{rows(p, 'encounters').length
    ? 'Select a visit above to view its workflow.'
    : 'Register a synthetic patient to view the patient workflow.'}</div>;
  return <JourneyForVisit key={visit.encounter_id} p={p} encounter={visit} />;
}

function JourneyForVisit({ p, encounter }: { p: WorkspaceProps; encounter: Row }) {
  const target = encounterIsActive(encounter) ? encounter : undefined;
  const cmd = useOperation(p, `journey-prepare:${encounter.encounter_id}`, 'prepare_handover', 'draft_id', target);
  const filter = (key: string) => rows(p, key).filter(r => r.encounter_id === encounter.encounter_id && r.patient_id === encounter.patient_id);
  const canReadReviews = p.canOpenWorkspace('observations');
  const work = outstanding(p, encounter).filter(item => p.canOpenWorkspace(item.workspace) || (canReadReviews && item.workspace === 'activity'));
  const linked = p.canOpenWorkspace('scheduling') ? filter('appointments').filter(a => a.source_alert_id) : [];
  const openHandover = filter('handovers').some(h => h.workflow_version === 1 && ['pending', 'acknowledged'].includes(h.status));
  const choices = ['Outstanding work', ...(p.canOpenWorkspace('scheduling') ? ['Review journey'] : []), 'Department status', ...(canReadReviews ? ['Activity'] : [])];
  const reviewColumns = ['status', 'reviewed_priority', ...(canReadReviews ? ['reviewed_by', 'review_reason'] : []), 'requested_by', 'owner', 'start_MYT', 'queue_priority'];
  const events = filter('events');
  return <div className="staff-stack">
    <Panel title="Connected patient workflow">
      <div className="staff-facts">
        <div><span>Patient</span><strong>{encounter.patient_id}</strong><Status value={encounter.patient_status} /></div>
        <div><span>Encounter</span><strong>{encounter.encounter_id}</strong><Status value={encounter.status} /></div>
        {p.canOpenWorkspace('inbox') && p.state.review_inbox ? <div><span>Actionable in your inbox</span><strong>{actionableCount(filter('review_inbox'))}</strong></div> : <div><span>Outstanding work</span><strong>{work.length}</strong></div>}
        {p.canOpenWorkspace('scheduling') && <div><span>Linked review appointments</span><strong>{linked.length}</strong></div>}
      </div>
      {can(p, ['admin', 'nurse']) && <CommandForm cmd={cmd} label="Prepare handover" disabled={openHandover || !target} onSubmit={() => target && cmd.submit({ patient_id: encounter.patient_id, encounter_id: encounter.encounter_id }, draft => { sessionStorage.setItem(`hwa:draft:${scoped(p, encounterFormKey('selection:draft', encounter))}`, JSON.stringify(draft.draft_id)); sessionStorage.setItem(`hwa:draft:${scoped(p, 'tab:Handovers')}`, JSON.stringify('Review prepared draft')); p.onNavigate('handovers'); })} />}
      {target && p.canOpenWorkspace('insurance') && can(p, ['admin', 'nurse', 'insurance']) &&
        <button className="button secondary" type="button" onClick={() => p.onNavigate('insurance', `new:${target.encounter_id}`)}>Open insurance case</button>}
      {openHandover && <p className="muted">Continue this encounter’s open handover before preparing another.</p>}
      {!target && can(p, ['admin', 'nurse']) && <VisitRequired visit={encounter} />}
    </Panel>
    <Tabs p={p} name="Patient workflow" choices={choices}>{tab => {
      if (tab === 'Department status') return <JourneyDepartments p={p} encounterId={encounter.encounter_id} filter={filter} />;
      if (tab === 'Activity') return <div className="staff-stack">
        {p.canOpenWorkspace('labs') && <LabTimeline p={p} visit={encounter} openRequest={id => selectSource(p, 'lab_results', id)}
          openReview={review => openLaboratoryReview(p, review)} />}
        <History p={p} name="Workflow events" rows={events} columns={['event_type', 'processing_status', 'source_agent', 'correlation_id', 'causation_id', 'received_at']} />
        <History p={p} name="Agent actions" rows={rows(p, 'actions').filter(a => events.some(e => e.event_id === a.event_id))} />
      </div>;
      if (tab === 'Review journey') return <Panel title="Staff-reviewed appointment journey">
        <Records rows={linked.map(a => ({ ...a, queue_priority: priority(a.priority), start_MYT: timeMYT(a.slot) }))} columns={reviewColumns} />
        <Evidence value={linked.map(a => ({ appointment_id: a.appointment_id, source_alert_id: a.source_alert_id, source_alert_revision: a.source_alert_revision, ...(canReadReviews && { source_decision_id: a.source_decision_id }) }))} title="Review and appointment source links" />
        <p className="muted">Each appointment retains its original reviewed priority. Later staff-approved queue changes remain in scheduling history.</p>
        {canReadReviews && <button type="button" className="button secondary" onClick={() => p.onNavigate('observations')}>Open staff reviews</button>}
      </Panel>;
      return <Panel title="Outstanding work">
        {work.length ? <div className="work-list">{work.map((item, i) => <div className="work-item" key={`${item.source_id}:${i}`}>
          <div><strong>{item.work}</strong><p>Owner: {item.owner || 'Unassigned staff queue'} · <Status value={item.state} /></p>
            <details><summary>Source reference</summary><code>{item.source_table}:{item.source_id}</code></details></div>
          {p.canOpenWorkspace(item.workspace) && <button type="button" className="button secondary" onClick={() => item.item ? openInboxSource(p, item.item) : selectSource(p, item.source_table, item.source_id)}>{item.item ? 'Open in review inbox' : 'Open workspace'}</button>}
        </div>)}</div> : <div className="notice">No outstanding items in the tracked workflows. This does not establish discharge or clinical readiness.</div>}
        {p.canOpenWorkspace('handovers') && <p className="muted">An acknowledged handover changes handover responsibility only. Linked departmental records keep their own owners and states.</p>}
      </Panel>;
    }}</Tabs>
  </div>;
}
function WorkerRecovery(p: WorkspaceProps) {
  const [expanded, setExpanded] = useState(false);
  const [page, setPage] = useState(1);
  const recovery = useQuery({
    queryKey: ['activity', scoped(p, 'audit'), 'recovery', page],
    queryFn: ({ signal }) => request<{ events: Row[]; has_more: boolean }>(`/activity/recovery?page=${page}`, undefined, { signal }),
    enabled: expanded, retry: false,
  });
  const eligible = recovery.data?.events || [];
  const [selected, setSelected] = useDraft(scoped(p, 'retry-event'), '');
  const event = eligible.find(e => e.event_id === selected) || eligible[0];
  const cmd = useOperation(p, `retry:${event?.event_id}:${event?.retry_count}`, 'retry_event');
  return <details className="panel audit-recovery" onToggle={e => setExpanded(e.currentTarget.open)}>
    <summary>Worker recovery</summary>
    {expanded && (recovery.isError ? <div className="error" role="alert">
      <p>{recovery.error.message}</p><button className="button secondary" onClick={() => void recovery.refetch()}>Try again</button>
    </div> : recovery.isPending ? <p role="status">Loading failed worker events…</p>
      : event ? <CommandForm cmd={cmd} label="Retry selected failed event" newLabel="New retry command"
        onSubmit={() => cmd.submit({ event_id: event.event_id })}>
        <Field label="Failed event with retries remaining">
          <select value={event.event_id} onChange={e => setSelected(e.target.value)}>
            {eligible.map(e => <option key={e.event_id} value={e.event_id}>
              {e.event_type} · {e.event_id} · {e.retry_count}/3 retries
            </option>)}
          </select>
        </Field>
        {event.last_error && <p className="error">{event.last_error}</p>}
      </CommandForm> : <p className="empty">No failed worker events with retries remaining.</p>)}
    {expanded && (page > 1 || recovery.data?.has_more) && <div className="audit-tools" aria-label="Worker recovery pages">
      <button type="button" className="button secondary" disabled={page === 1} onClick={() => setPage(page - 1)}>
        Previous failures
      </button>
      <button type="button" className="button secondary" disabled={!recovery.data?.has_more} onClick={() => setPage(page + 1)}>
        More failures
      </button>
    </div>}
  </details>;
}

function Activity(p: WorkspaceProps) {
  const [localRecord, setLocalRecord] = useState('');
  return <ActivityLog session={scoped(p, 'audit')} record={p.activityRecord ?? localRecord}
    openInsuranceRecord={p.canOpenWorkspace('insurance') ? record => p.onNavigate('insurance', record) : undefined}
    onRecord={p.onActivityRecord ?? setLocalRecord}
    recovery={p.actor.role === 'admin' && <WorkerRecovery {...p} />} />;
}

export function Workspaces(p: WorkspaceProps) {
  switch (p.page) {
    case 'inbox': return <ReviewInbox p={p} detail={item => <InboxDetail p={p} item={item} />} />;
    case 'patients': return <Patients {...p} />;
    case 'journey': return <Journey {...p} />;
    case 'observations': return <Observations {...p} />;
    case 'forecasts': return <Forecasts {...p} />;
    case 'scheduling': return <Scheduling key={selectedFormEncounter(p)?.encounter_id || ''} {...p} />;
    case 'labs': return <Laboratory key="labs" {...p} />;
    case 'pharmacy': return <><CoverageNotices p={p} /><Pharmacy key="pharmacy" {...p} /></>;
    case 'insurance': return <Insurance {...p} />;
    case 'handovers': return <Handovers {...p} />;
    case 'activity': return <Activity {...p} />;
    default: return <div className="notice">Select a department to open its workspace.</div>;
  }
}

