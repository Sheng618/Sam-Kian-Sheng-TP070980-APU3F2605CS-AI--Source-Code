import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ArrowLeft, ArrowRight, ChevronLeft, ChevronRight, Filter, RefreshCw, Search, X } from 'lucide-react';
import { ApiError, localTime, request } from './api';
import { Evidence, Field, Panel, Status, useDraft } from './UI';
import { malaysiaDate } from './DateFilter';
import './activity-log.css';

const categories = [
  ['', 'All Activities'], ['workflow', 'Workflow Events'], ['agent', 'Agent Actions'], ['decision', 'Decision Logs'],
] as const;
const presets = [
  ['all', 'All Activities'], ['attention', 'Requires Attention'], ['agent-decisions', 'Agent Decisions'],
  ['overrides', 'Human Overrides'], ['failures', 'Failed Actions'], ['handovers', 'Workflow Handovers'],
] as const;
const choices = { agent: 'Agent', status: 'Status', event_type: 'Event type', action: 'Action type', initiator: 'Initiator type' };
const references = { patient: 'Patient ID', encounter: 'Encounter ID', correlation: 'Correlation ID' };
const initiators = [
  { value: 'system', label: 'System' }, { value: 'agent', label: 'Agent' }, { value: 'staff', label: 'Hospital staff' },
];
const emptyFilters = {
  category: '', preset: 'all', q: '', from: '', to: '', sort: 'newest',
  agent: [] as string[], status: [] as string[], event_type: [] as string[], action: [] as string[], initiator: [] as string[],
  patient: '', encounter: '', correlation: '',
};
type Filters = typeof emptyFilters;
type Option = { value: string; label: string };
type ChoiceKey = keyof typeof choices;
type ReferenceKey = keyof typeof references;
type Location = { page: number; position?: string };
type Identity = { source: string; source_id: string };
type Activity = Identity & {
  timestamp: string; title: string; category: string; status: string; actor: string;
  initiator: string; agent: string | null; agent_label?: string | null; patient_id: string | null; encounter_id: string | null;
  event_id: string | null; event_type: string | null; correlation_id: string | null;
  causation_id: string | null; severity: string | null; attention: boolean; owner: string | null;
  is_simulation: boolean; reason?: string | null;
  worker_status?: string | null;
};
type Saved = Record<string, any>;
type Detail = {
  item: Activity; event: Saved | null; evidence: Saved; review: Saved | null; related: Activity[];
  schedule?: { proposal: Saved | null; decisions: Saved[]; outcome: Saved } | null;
  matching_audits?: Saved[];
};
type Result = { rows: Activity[]; total: number; page: number; page_size: number; position: string; has_activity: boolean;
  options: Partial<Record<ChoiceKey, Option[]>> };

const ref = (row: Identity) => row.source + ':' + row.source_id;
const inspectId = (record: string) => 'audit-view-' + encodeURIComponent(record);
const paths = (value: string) => value.split(/:(.*)/s, 2).map(encodeURIComponent).join('/');
const display = (value: string) => value.replace(/[_.]/g, ' ');
const categoryLabel = (value: string) => categories.find(([key]) => key === value)?.[1];
const roleLabel = (value: string) => initiators.find(({ value: key }) => key === value)?.label ?? value;
const formatPercent = (value: number) => new Intl.NumberFormat('en-MY', { style: 'percent', maximumFractionDigits: 1 }).format(value);
const number = (value: number) => value.toLocaleString('en-MY');

function FilterChoices({ label, value, options, onChange }: {
  label: string; value: string[]; options: Option[]; onChange: (next: string[]) => void;
}) {
  const all = [...options, ...value.filter(key => !options.some(option => option.value === key))
    .map(key => ({ value: key, label: display(key) }))];
  return <details className="audit-choice">
    <summary><span>{label}</span><span>{value.length ? `${value.length} selected` : 'Any'}</span></summary>
    <fieldset>
      <legend className="audit-sr-only">{label}</legend>
      {all.length ? all.map(option => <label key={option.value}>
        <input type="checkbox" checked={value.includes(option.value)}
          onChange={event => onChange(event.target.checked ? [...value, option.value] : value.filter(key => key !== option.value))}
          disabled={value.length >= 25 && !value.includes(option.value)} />
        {option.label}
      </label>) : <span className="muted">No saved values</span>}
    </fieldset>
  </details>;
}

function LoadError({ error, retry }: { error: Error; retry: () => void }) {
  return <div className="audit-error error" role="alert">
    <span>{error.message}</span><button type="button" className="button secondary" onClick={retry}>Try again</button>
  </div>;
}
const denied = (error: unknown) => error instanceof ApiError && [401, 403].includes(error.status);

function AuditOutcome({ item }: { item: Activity }) {
  return <div className="audit-flags">
    <Status value={item.status} />
    {item.worker_status && <span title="Current worker status"><Status value={item.worker_status} /></span>}
    {item.severity && <Status value={item.severity} />}
    {item.attention && <span className="audit-attention">Requires attention</span>}
  </div>;
}

function AuditTable({ activities, open }: { activities: Activity[]; open: (item: Activity, button?: HTMLElement) => void }) {
  return <div className="table-wrap audit-table">
    <table aria-label="Saved activities">
      <thead><tr>
        <th scope="col">Timestamp (MYT)</th><th scope="col">Category</th><th scope="col">Agent / initiator</th>
        <th scope="col">Event / action</th><th scope="col">Patient / workflow</th>
        <th scope="col">Status / outcome</th><th scope="col">Details</th>
      </tr></thead>
      <tbody>{activities.map(item => <tr key={ref(item)}
        onClick={event => open(item, event.currentTarget.querySelector('button') ?? undefined)}>
        <td data-label="Timestamp"><time dateTime={item.timestamp}>{localTime(item.timestamp)}</time></td>
        <td data-label="Category">{categoryLabel(item.category)}</td>
        <td data-label="Initiator">{item.agent_label || item.actor}<small>{roleLabel(item.initiator)}</small></td>
        <td data-label="Activity" className="audit-action"><strong>{item.title}</strong></td>
        <td data-label="Patient / workflow">{item.patient_id || '—'}
          {item.encounter_id && <small title={item.encounter_id}>{item.encounter_id}</small>}
          {item.is_simulation && <small>Simulation</small>}
        </td>
        <td data-label="Outcome"><AuditOutcome item={item} /></td>
        <td className="audit-inspect"><button type="button" className="text-button" id={inspectId(ref(item))}
          aria-label={`View details · ${item.title} · ${item.patient_id || item.actor}`}
          onClick={event => { event.stopPropagation(); open(item, event.currentTarget); }}>
          View <ArrowRight size={14} aria-hidden />
        </button></td>
      </tr>)}</tbody>
    </table>
  </div>;
}

function DetailFields({ fields }: { fields: [string, ReactNode][] }) {
  const available = fields.filter(([, value]) => value !== null && value !== undefined && value !== '');
  if (!available.length) return null;
  return <dl className="audit-fields">{available.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>;
}

function Recommendation({ record }: { record: Saved }) {
  const reference = record.reference;
  const triggers: Record<string, string> = {
    aggregate_at_least_7: 'Reference score reached 7 or higher',
    aggregate_5_to_6: 'Reference score was 5 or 6',
    single_parameter_3: 'One reading contributed 3 points',
  };
  return <DetailFields fields={[
    ['Recorded', record.timestamp && localTime(record.timestamp)],
    ['Initiator', record.actor],
    ['Reason', record.reason],
    [record.laboratory ? 'Review priority' : 'Advisory urgency', record.severity && <Status value={record.severity} />],
    ['Laboratory request ID', record.lab_result_id],
    ['Test panel', record.panel],
    ['Specimen ID', record.specimen_id],
    ['Synthetic result classification', record.classification && <Status value={record.classification} />],
    ['Reference score', reference?.reference_total ?? (typeof reference?.observed_score_subtotal === 'number'
      ? `${reference.observed_score_subtotal} (incomplete)` : null)],
    ['Reference trigger', reference?.observed_trigger && triggers[reference.observed_trigger]],
    ['Forecast risk score', typeof record.forecast_probability === 'number' ? formatPercent(record.forecast_probability) : null],
    ['Alert threshold', typeof record.forecast_threshold === 'number' ? formatPercent(record.forecast_threshold) : null],
    ['Forecast horizon', record.horizon_minutes && `${record.horizon_minutes} minutes`],
    ['Model class probabilities', record.probabilities && typeof record.probabilities === 'object'
      ? Object.entries(record.probabilities).filter(([, value]) => typeof value === 'number')
        .map(([key, value]) => `${display(key)} ${formatPercent(value as number)}`).join(' · ') : null],
  ]} />;
}

function ReviewStages({ detail }: { detail: Detail }) {
  const { item, evidence, review, schedule } = detail;
  if (schedule) {
    const transition = (row: Saved) => <DetailFields key={row.history_id} fields={[
      ['Recorded', localTime(row.recorded_at)], ['Initiator', row.action === 'schedule_assessed' ? 'Scheduler Agent' : row.actor],
      ['Action', <Status value={row.action === 'schedule_assessed' ? row.new_state?.status : row.action} />],
      ['Reason', row.reason], ['Appointment status', row.new_state?.status],
      ['Appointment slot', row.new_state?.slot && localTime(row.new_state.slot)],
    ]} />;
    return <section>
      <h3>Automated recommendation</h3>
      {schedule.proposal ? transition(schedule.proposal) : <p className="muted">No automated recommendation recorded.</p>}
      <h3>Human decision</h3>
      {schedule.decisions.length ? schedule.decisions.map(transition) : <p className="muted">No decision recorded.</p>}
      <h3>Recorded workflow outcome</h3>{transition(schedule.outcome)}
    </section>;
  }
  if (!review && item.category !== 'decision') return null;
  if (!review) {
    if (['forecast_predictions', 'risk_predictions'].includes(item.source)) return <section>
      <h3>Automated recommendation</h3>
      <Recommendation record={{
        timestamp: item.timestamp, actor: item.agent_label || item.actor, severity: evidence.urgency,
        probabilities: evidence.probabilities, forecast_probability: evidence.probability,
        forecast_threshold: evidence.threshold, horizon_minutes: evidence.horizon_minutes,
        reason: evidence.explanation?.reason || evidence.evidence?.reason,
        reference: evidence.explanation?.reference_rule_explanation,
      }} />
      <h3>Human decision</h3><p className="muted">No linked decision recorded.</p>
      <h3>Recorded workflow outcome</h3><Status value={item.status} />
    </section>;
    return <section>
      <h3>{item.initiator === 'agent' ? 'Automated recommendation' : 'Human decision'}</h3>
      <DetailFields fields={[[ 'Recorded', localTime(item.timestamp)], ['Initiator', item.agent_label || item.actor]]} />
      <h3>Recorded workflow outcome</h3><Status value={item.status} />
    </section>;
  }
  const laboratory = review.recommendation.laboratory;
  return <>
    <section><h3>{laboratory ? 'Laboratory coordination' : 'Automated recommendation'}</h3><Recommendation record={review.recommendation} />
      {review.recommendation.reference && <Evidence value={review.recommendation.reference} title="Reference assessment" />}
    </section>
    <section><h3>Human decision</h3>
      {review.decisions.length ? review.decisions.map((decision: Saved) => <DetailFields key={decision.decision_id} fields={[
        ['Recorded', localTime(decision.created_at)], ['Reviewer', decision.actor],
        ['Decision', <Status value={laboratory ? 'resolved' : decision.decision} />], ['Reason', decision.reason],
        ['Advisory urgency', decision.previous_value], ['Staff urgency', decision.new_value],
      ]} />) : <p className="muted">No decision recorded.</p>}
      {(review.history.length > 0 || review.acknowledgement.timestamp) && <details className="audit-history">
        <summary>Review and acknowledgement history</summary>
        <ul>
          {review.acknowledgement.timestamp && !review.history.some((entry: Saved) => entry.action === 'acknowledge') &&
            <li><strong>Acknowledged</strong><small>{review.acknowledgement.actor} · {localTime(review.acknowledgement.timestamp)}</small></li>}
          {review.history.map((entry: Saved) => <li key={entry.command_id}>
            <strong>{{ acknowledge: 'Acknowledged', transfer: 'Ownership transferred', decide: 'Decision recorded' }[entry.action as string]}</strong>
            <small>{entry.actor} · {localTime(entry.recorded_at)}</small>
            {entry.action === 'transfer' && <p>{entry.previous_state?.owner} → {entry.new_state?.owner} · {entry.command_payload?.reason}</p>}
          </li>)}
        </ul>
      </details>}
    </section>
    <section><h3>Recorded workflow outcome</h3><DetailFields fields={[
      ['Review status', <Status value={review.outcome.status} />],
      ['Recorded', review.outcome.timestamp && localTime(review.outcome.timestamp)],
      ['Recorded by', review.outcome.actor],
      ['Staff urgency', review.outcome.staff_urgency],
      ['Review owner', review.outcome.owner],
    ]} /></section>
  </>;
}

function Drawer({ record, session, close, follow, back, trace, openInsuranceRecord }: {
  record: string; session: string; close: () => void; follow: (row: Identity) => void;
  back?: () => void; trace: (kind: ReferenceKey, value: string) => void;
  openInsuranceRecord?: (record: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useRef<HTMLHeadingElement>(null);
  const details = useQuery({
    queryKey: ['activity', session, 'detail', record], staleTime: 0, retry: false,
    queryFn: ({ signal }) => request<Detail>(`/activity/${paths(record)}`, undefined, { signal }),
  });
  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    if (typeof element.showModal === 'function') element.showModal();
    else element.setAttribute('open', '');
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => { element.close?.(); document.body.style.overflow = previous; };
  }, []);
  useEffect(() => {
    title.current?.focus();
    if (dialog.current) dialog.current.scrollTop = 0;
  }, [record]);
  const detail = denied(details.error) ? undefined : details.data;
  const item = detail?.item;
  const saved = detail?.evidence;
  const event = detail?.event;
  const previousStatus = saved?.previous_status || saved?.previous_state?.handover?.status || saved?.previous_state?.status;
  const newStatus = saved?.new_state?.handover?.status || saved?.new_state?.status || (previousStatus && saved?.status);
  const reason = item?.reason;
  const showReason = typeof reason === 'string' && reason.trim() && !reason.trimStart().startsWith('{');
  return <dialog ref={dialog} className="audit-drawer" aria-labelledby="audit-record-title"
    onCancel={e => { e.preventDefault(); close(); }}>
    <header>
      {back && <button type="button" className="text-button" onClick={back}><ArrowLeft size={14} aria-hidden />Previous activity</button>}
      <button type="button" className="icon-button" aria-label="Close activity details" onClick={close}><X size={18} aria-hidden /></button>
    </header>
    <div className="audit-drawer-content">
      <h2 id="audit-record-title" tabIndex={-1} ref={title}>{item?.title || 'Activity details'}</h2>
      {details.isPending && <p className="empty" role="status">Loading activity details…</p>}
      {details.error && <LoadError error={details.error} retry={() => void details.refetch()} />}
      {detail && item && <>
        <AuditOutcome item={item} />
        <DetailFields fields={[
          ['Timestamp (MYT)', localTime(item.timestamp)], ['Category', categoryLabel(item.category)],
          ['Initiator', item.agent_label || item.actor], ['Patient ID', item.patient_id], ['Encounter ID', item.encounter_id],
          ['Attention owner', item.owner], ['Previous status', previousStatus], ['Updated status', newStatus],
          ['Previous value', !detail.review ? saved?.previous_value : null],
          ['Updated value', !detail.review ? saved?.new_value : null],
          ['Reason', showReason ? reason : null], ['Current worker status', event?.processing_status && <Status value={event.processing_status} />],
          ['Worker completion (MYT)', event?.completed_at && localTime(event.completed_at)],
          ['Current worker error', event?.last_error],
        ]} />
        <ReviewStages detail={detail} />
        <details className="evidence">
          <summary>Record identifiers</summary>
          <DetailFields fields={[
            ['Source', item.source], ['Record ID', item.source_id], ['Event type', item.event_type],
            ['Event ID', item.event_id], ['Correlation ID', item.correlation_id], ['Causation ID', item.causation_id],
          ]} />
        </details>
        <Evidence value={saved} title="Saved source evidence" />
        {openInsuranceRecord && item.source === 'insurance_history' && saved?.request_id &&
          <button type="button" className="button secondary" onClick={() => openInsuranceRecord(`insurance_checks:${saved.request_id}`)}>
            Open eligibility check
          </button>}
        {openInsuranceRecord && item.source === 'insurance_claim_history' && saved?.claim_id &&
          <button type="button" className="button secondary" onClick={() => openInsuranceRecord(`insurance_claims:${saved.claim_id}`)}>
            Open standalone claim
          </button>}
        {Boolean(detail.matching_audits?.length) && <Evidence value={detail.matching_audits} title="Matching audit entries" />}
        {Boolean(detail.review?.history?.length) && <Evidence value={detail.review?.history} title="Saved review commands and state changes" />}
        {(item.correlation_id || item.encounter_id) && <section>
          <h3>Related activity</h3>
          {detail.related.length > 0 && <ul className="audit-linked">{detail.related.map(row => <li key={ref(row)}>
            <button type="button" className="text-button" onClick={() => follow(row)}>{row.title} <ArrowRight size={14} aria-hidden /></button>
            <small>{localTime(row.timestamp)} · {row.agent_label || row.actor}</small>
          </li>)}</ul>}
          <div className="audit-tools">
            {item.correlation_id && <button type="button" className="button secondary"
              onClick={() => trace('correlation', item.correlation_id!)}>Filter by correlation</button>}
            {item.encounter_id && <button type="button" className="button secondary"
              onClick={() => trace('encounter', item.encounter_id!)}>View encounter activity</button>}
          </div>
        </section>}
      </>}
    </div>
  </dialog>;
}

export function ActivityLog({ session, record, onRecord, recovery, openInsuranceRecord }: {
  session: string; record: string; onRecord: (record: string) => void; recovery?: ReactNode;
  openInsuranceRecord?: (record: string) => void;
}) {
  const [filters, setFilters] = useDraft(`${session}:activity-filters`, emptyFilters);
  const [location, setLocation] = useDraft<Location>(`${session}:activity-page`, { page: 1 });
  const [search, setSearch] = useState(filters.q);
  const [referenceDraft, setReferenceDraft] = useState<Pick<Filters, ReferenceKey>>(filters);
  const [drawerStack, setDrawerStack] = useState<string[]>([]);
  const [listOrigin, setListOrigin] = useState<{
    filters: Filters; location: Location; scroll: number; id: string; focusId: string;
  }>();
  const focus = useRef<HTMLElement | undefined>(undefined);
  const focusId = useRef(record ? inspectId(record) : '');
  const restoreFocus = useRef(false);
  const scrollBack = useRef<number | null>(null);
  const resultHeading = useRef<HTMLHeadingElement>(null);

  const params = new URLSearchParams({ options: '1', page: String(location.page) });
  if (location.position) params.set('position', location.position);
  Object.entries(filters).forEach(([key, value]) => {
    if (Array.isArray(value)) value.forEach(entry => params.append(key, entry));
    else if (value) params.set(key, value);
  });
  const valid = !filters.from || !filters.to || filters.from <= filters.to;
  const list = useQuery({
    queryKey: ['activity', session, 'list', params.toString()], enabled: valid, retry: false,
    queryFn: ({ signal }) => request<Result>(`/activity?${params}`, undefined, { signal }),
  });
  const data = denied(list.error) ? undefined : list.data;
  useEffect(() => {
    if (data && scrollBack.current !== null) {
      window.scrollTo(0, scrollBack.current);
      scrollBack.current = null;
    }
  }, [data]);
  useEffect(() => {
    if (record || !restoreFocus.current) return;
    restoreFocus.current = false;
    const target = focus.current?.isConnected ? focus.current
      : document.getElementById(focusId.current) || resultHeading.current;
    target?.focus({ preventScroll: true });
  }, [record]);

  function update(next: Partial<Filters>) {
    setLocation({ page: 1 });
    setFilters(current => ({ ...current, ...next }));
  }
  function clear() {
    setSearch('');
    setReferenceDraft({ patient: '', encounter: '', correlation: '' });
    update(emptyFilters);
  }
  function dates(days: number) {
    const now = new Date();
    update({ from: days ? malaysiaDate(new Date(now.getTime() - (days - 1) * 86400000).toISOString()) : '',
      to: days ? malaysiaDate(now.toISOString()) : '' });
  }
  function go(page: number) {
    setLocation({ page, position: data?.position });
    resultHeading.current?.focus();
  }
  function refresh() {
    if (location.page === 1 && location.position) setLocation({ page: 1 });
    else void list.refetch();
  }
  function open(item: Activity, button?: HTMLElement) {
    focus.current = button;
    focusId.current = inspectId(ref(item));
    onRecord(ref(item));
  }
  function close() {
    restoreFocus.current = true;
    onRecord('');
    setDrawerStack([]);
  }
  function trace(kind: ReferenceKey, value: string) {
    setListOrigin({ filters, location, scroll: window.scrollY, id: record, focusId: focusId.current });
    setSearch('');
    const scope = { patient: '', encounter: '', correlation: '', [kind]: value };
    setReferenceDraft(scope);
    update({ ...emptyFilters, ...scope });
    close();
  }
  function returnToResults() {
    if (!listOrigin) return;
    scrollBack.current = listOrigin.scroll;
    setSearch(listOrigin.filters.q);
    setReferenceDraft(listOrigin.filters);
    setFilters(listOrigin.filters);
    setLocation(listOrigin.location);
    focus.current = undefined;
    focusId.current = listOrigin.focusId;
    onRecord(listOrigin.id);
    setListOrigin(undefined);
  }

  const choicesFor = (name: ChoiceKey) => name === 'initiator' ? initiators : data?.options[name] ?? [];
  const choice = (name: ChoiceKey) => <FilterChoices key={name} label={choices[name]} value={filters[name]}
    onChange={values => update({ [name]: values })} options={choicesFor(name)} />;
  const chips: { key: string; name: string; remove: () => void }[] = [];
  function chip(key: string, name: string, remove: () => void) { chips.push({ key, name, remove }); }
  if (filters.category) chip('category', categoryLabel(filters.category)!, () => update({ category: '' }));
  if (filters.preset !== 'all') chip('preset', presets.find(([key]) => key === filters.preset)?.[1] || '',
    () => update({ preset: 'all' }));
  if (filters.q) chip('q', `Search · ${filters.q}`, () => { setSearch(''); update({ q: '' }); });
  if (filters.from || filters.to) chip('dates', `${filters.from || 'Any date'} to ${filters.to || 'Any date'}`,
    () => update({ from: '', to: '' }));
  (Object.keys(choices) as ChoiceKey[]).forEach(key => filters[key].forEach(value => chip(`${key}:${value}`,
    `${choices[key]} · ${choicesFor(key).find(entry => entry.value === value)?.label ?? display(value)}`,
    () => update({ [key]: filters[key].filter(item => item !== value) }))));
  (Object.keys(references) as ReferenceKey[]).forEach(key => {
    if (filters[key]) chip(key, `${references[key]} · ${filters[key]}`,
      () => { setReferenceDraft(current => ({ ...current, [key]: '' })); update({ [key]: '' }); });
  });
  const submitSearch = (event: FormEvent) => { event.preventDefault(); update({ q: search.trim() }); };
  const pageCount = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;
  return <>
    <Panel className="audit-panel">
      {listOrigin && <button type="button" className="text-button" onClick={returnToResults}><ArrowLeft size={14} aria-hidden />Back to previous results</button>}
      <div className="tabs audit-categories" role="group" aria-label="Activity category">
        {categories.map(([key, name]) => <button type="button" key={key} aria-pressed={filters.category === key}
          className={filters.category === key ? 'active' : ''} onClick={() => update({ category: key })}>{name}</button>)}
      </div>
      <form className="audit-search" role="search" aria-label="Search activity records" onSubmit={submitSearch}>
        <Field label="Search"><input type="search" placeholder="Action, patient ID or keyword" value={search} maxLength={180}
          onChange={e => setSearch(e.target.value)} /></Field>
        <button type="submit" className="button secondary"><Search size={15} aria-hidden />Search</button>
      </form>
      <div className="audit-primary">
        {choice('agent')}{choice('status')}
        <Field label="From date (MYT)"><input type="date" value={filters.from} max={filters.to || undefined}
          onChange={e => update({ from: e.target.value })} /></Field>
        <Field label="To date (MYT)"><input type="date" value={filters.to} min={filters.from || undefined}
          onChange={e => update({ to: e.target.value })} /></Field>
      </div>
      <div className="audit-tools audit-date-presets" aria-label="Date presets" role="group">
        <button type="button" className="text-button" onClick={() => dates(1)}>Today</button>
        <button type="button" className="text-button" onClick={() => dates(7)}>Last 7 days</button>
        <button type="button" className="text-button" onClick={() => dates(0)}>All dates</button>
      </div>
      <details className="audit-advanced"><summary><Filter size={14} aria-hidden /> Advanced filters</summary>
        <div className="audit-primary audit-advanced-choices">{choice('event_type')}{choice('action')}{choice('initiator')}</div>
        <form className="audit-primary" onSubmit={event => {
          event.preventDefault();
          update({ patient: referenceDraft.patient.trim(), encounter: referenceDraft.encounter.trim(), correlation: referenceDraft.correlation.trim() });
        }}>
          {(Object.keys(references) as ReferenceKey[]).map(key => <Field key={key} label={references[key]}>
            <input maxLength={180} value={referenceDraft[key]} onChange={e => setReferenceDraft(current => ({ ...current, [key]: e.target.value }))} />
          </Field>)}
          <button type="submit" className="button secondary">Apply IDs</button>
        </form>
      </details>
      <div className="audit-filters">
        <div className="audit-tools" aria-label="Quick filters" role="group">
          {presets.map(([key, name]) => <button type="button" key={key} aria-pressed={filters.preset === key}
            className="audit-pill" onClick={() => update({ preset: key, category: '' })}>{name}</button>)}
        </div>
        {chips.length > 0 && <div className="audit-tools" aria-label="Active filters">
          {chips.map(({ key, name, remove }) => <button type="button" key={key} className="audit-chip" onClick={remove}
            aria-label={`Remove ${name} filter`}>{name} <X size={13} aria-hidden /></button>)}
          <button type="button" className="text-button" onClick={clear}>Clear All Filters</button>
        </div>}
      </div>
    </Panel>
    <Panel className="audit-panel audit-results">
      <div className="audit-result-bar">
        <div><h2 ref={resultHeading} tabIndex={-1}>Activity records</h2>
          <span className="muted" role="status">{data ? `${number(data.total)} ${data.total === 1 ? 'result' : 'results'}` : ''}</span>
        </div>
        <div className="audit-tools">
          <Field label="Sort by"><select value={filters.sort} onChange={event => update({ sort: event.target.value })}>
            <option value="newest">Newest first</option><option value="oldest">Oldest first</option>
            <option value="severity">Severity</option><option value="category">Category</option>
          </select></Field>
          <button type="button" className="icon-button" aria-label="Refresh activity" title="Refresh activity"
            onClick={refresh} disabled={!valid || list.isFetching}><RefreshCw size={16} aria-hidden /></button>
        </div>
      </div>
      {!valid ? <p className="error" role="alert">From date must be on or before To date.</p> : <>
        {list.error && <LoadError error={list.error} retry={refresh} />}
        {list.isPending && <p className="empty" role="status">Loading activity records…</p>}
        {data && (data.rows.length ? <AuditTable activities={data.rows} open={open} />
          : <p className="empty">{data.has_activity ? 'No activities match these filters.' : 'No activities have been saved yet.'}</p>)}
        {data && data.total > 0 && <nav className="audit-pagination" aria-label="Activity pages">
          <span>{number((data.page - 1) * data.page_size + 1)}–{number((data.page - 1) * data.page_size + data.rows.length)} of {number(data.total)}</span>
          <div className="audit-tools">
            <button type="button" className="icon-button" aria-label="Previous activity page" disabled={data.page <= 1}
              onClick={() => go(data.page - 1)}><ChevronLeft size={16} aria-hidden /></button>
            <span>Page {data.page} of {pageCount}</span>
            <button type="button" className="icon-button" aria-label="Next activity page" disabled={data.page >= pageCount}
              onClick={() => go(data.page + 1)}><ChevronRight size={16} aria-hidden /></button>
          </div>
        </nav>}
      </>}
    </Panel>
    {recovery}
    {record && <Drawer record={record} session={session} close={close} trace={trace} openInsuranceRecord={openInsuranceRecord}
      follow={item => { setDrawerStack(current => [...current, record]); onRecord(ref(item)); }}
      back={drawerStack.length ? () => { onRecord(drawerStack.at(-1)!); setDrawerStack(current => current.slice(0, -1)); } : undefined} />}
  </>;
}

