import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { DateFilter } from './DateFilter';
import { Field, Panel, Status, useDraft } from './UI';
import { decode, localTime } from './api';
import type { Row } from './types';
import { CommandForm, encounterFormKey, scoped, useOperation } from './WorkspaceCommand';
import type { WorkspaceProps } from './Workspaces';
import './laboratory.css';

type Limits = {
  normal_low: number;
  normal_high: number;
  critical_low: number | null;
  critical_high: number;
};
type Parameter = Limits & { code: string; label: string; unit: string; sample_normal: number };
type PanelDefinition = { label: string; specimen_type: string; parameters: Parameter[] };
type Reading = Limits & { code: string; label: string; unit: string; value: number; classification: string; remarks?: string };
type Scenario = 'normal' | 'abnormal' | 'critical';
type Permission = 'request_lab' | 'collect_lab_specimen' | 'manage_lab';

const STAGES = {
  requested: 'Requested', specimen_collected: 'Collected', specimen_received: 'Received',
  processing: 'Processing', pending_verification: 'Verification', released: 'Released',
};
const STATUSES: Record<string, string> = {
  ...STAGES, specimen_collected: 'Specimen Collected', specimen_received: 'Specimen Received',
  pending_verification: 'Pending Verification', rejected: 'Rejected', cancelled: 'Cancelled',
  pending: 'Legacy pending', failed: 'Legacy failed',
};
const ACTIONS = {
  collect: 'Collect Specimen', accept: 'Accept Specimen', reject: 'Reject Specimen',
  start_processing: 'Start Processing', submit_results: 'Submit for Verification',
  return_for_correction: 'Return for Correction', verify_release: 'Verify & Release',
  recollect: 'Recollect Specimen', cancel: 'Cancel Request',
};
type Action = keyof typeof ACTIONS;
const HISTORY_LABELS: Record<string, string> = {
  request: 'Requested', collect: 'Specimen collected', accept: 'Specimen accepted', reject: 'Specimen rejected',
  recollect: 'Specimen recollected', start_processing: 'Processing started', submit_results: 'Results submitted',
  return_for_correction: 'Returned for correction', verify_release: 'Verified and released', cancel: 'Cancelled',
};
const CLASSIFICATIONS: Record<string, string> = {
  critical_low: 'Critical Low', critical_high: 'Critical High', low: 'Low', high: 'High', normal: 'Normal',
};
const SCENARIOS: Record<Scenario, string> = { normal: 'Normal Results', abnormal: 'Abnormal Results', critical: 'Critical Results' };
const OVERVIEW = [
  { label: 'Awaiting Collection', statuses: ['requested'], filter: 'requested' },
  { label: 'Awaiting Receipt', statuses: ['specimen_collected'], filter: 'specimen_collected' },
  { label: 'Processing', statuses: ['specimen_received', 'processing'], filter: 'processing_queue' },
  { label: 'Pending Verification', statuses: ['pending_verification'], filter: 'pending_verification' },
  { label: 'Released', statuses: ['released'], filter: 'released' },
  { label: 'Recollection Required', statuses: ['rejected'], filter: 'rejected' },
];
const PAGE_SIZE = 25;
const LIST_COLUMNS = ['Request ID', 'Patient ID', 'Test panel', 'Specimen', 'Priority', 'Status', 'Requested (MYT)', 'Released classification', 'Action'];
const RESULT_TASKS: Partial<Record<string, Action[]>> = {
  requested: ['collect'], specimen_collected: ['accept', 'reject'], specimen_received: ['start_processing'],
  processing: ['submit_results'], pending_verification: ['verify_release', 'return_for_correction'], rejected: ['recollect'],
};
const CANCEL_STAGES = new Set(['requested', 'specimen_collected', 'specimen_received', 'rejected']);

const catalogue = (p: WorkspaceProps): Record<string, PanelDefinition> => p.config?.lab_panels || {};
const specimen = (row: Row): Row | undefined => decode(row.specimen) || undefined;
function savedReadings(value: unknown): Reading[] {
  const measurements = decode(value);
  return Array.isArray(measurements?.readings) ? measurements.readings : [];
}
function panelLabel(p: WorkspaceProps, row: Row) {
  return catalogue(p)[row.panel_code]?.label || row.test_name || 'Unknown test';
}
function permitted(p: WorkspaceProps, permission: Permission) {
  const configured = p.config?.permissions?.[p.actor.role];
  if (configured) return configured.includes(permission);
  return p.actor.role === 'admin' || (p.actor.role === 'nurse' && permission !== 'manage_lab');
}
function availableActions(p: WorkspaceProps, row: Row, visit?: Row): Action[] {
  if (!row.panel_code || visit?.status !== 'open' || visit.patient_status !== 'active') return [];
  const actions = (RESULT_TASKS[row.status] || []).filter(action =>
    permitted(p, action === 'collect' || action === 'recollect' ? 'collect_lab_specimen' : 'manage_lab'));
  if (permitted(p, 'request_lab') && CANCEL_STAGES.has(row.status)
      && (p.actor.role === 'admin' || row.requested_by === p.actor.username)) actions.push('cancel');
  return actions;
}
function releasedClasses(row: Row) {
  if (row.status !== 'released') return [];
  const readings = savedReadings(row.measurements);
  if (!readings.length) return [];
  const findings = new Set(readings.map(reading => reading.classification).filter(value => value !== 'normal'));
  return findings.size ? Object.keys(CLASSIFICATIONS).filter(value => findings.has(value)) : ['normal'];
}

function Classification({ value }: { value: string }) {
  return <span className={`lab-classification lab-classification-${value}`}>{CLASSIFICATIONS[value] || value}</span>;
}
function LabStatus({ value }: { value: string }) {
  return <span className={`status lab-status lab-status-${value}`}>{STATUSES[value] || value}</span>;
}

export function LabPanelRequest({ p, visit, onOpen }: { p: WorkspaceProps; visit: Row; onOpen: (id: string) => void }) {
  const panels = catalogue(p);
  const [draft, setDraft] = useDraft(scoped(p, encounterFormKey('lab-panel-request', visit)), { panel: '', priority: 'routine' });
  const command = useOperation(p, 'lab-panel-request', 'request_lab_panel', 'event_id', visit);
  const panelCode = panels[draft.panel] ? draft.panel : Object.keys(panels)[0] || '';
  return <Panel title="Request a laboratory panel">
    {!permitted(p, 'request_lab') ? <p className="notice">Read-only access.</p>
      : !panelCode ? <p className="notice">The synthetic test catalogue is unavailable. Refresh to try again.</p>
        : <><CommandForm cmd={command} label="Submit lab request" newLabel="New lab request" onSubmit={() => {
          void command.submit({ patient_id: visit.patient_id, encounter_id: visit.encounter_id, panel_code: panelCode, lab_priority: draft.priority });
        }}>
          <p className="muted">Patient {visit.patient_id} · Visit {visit.encounter_id}</p>
          <div className="grid-2"><Field label="Test panel"><select value={panelCode} onChange={e => setDraft({ ...draft, panel: e.target.value })}>
            {Object.entries(panels).map(([code, definition]) => <option key={code} value={code}>{definition.label}</option>)}
          </select></Field><Field label="Priority"><select value={draft.priority} onChange={e => setDraft({ ...draft, priority: e.target.value })}>
            <option value="routine">Routine</option><option value="urgent">Urgent</option>
          </select></Field></div>
          <p>Specimen · {panels[panelCode].specimen_type}</p>
        </CommandForm>{command.done && <button type="button" className="button secondary" onClick={() => onOpen(command.id)}>Open saved request</button>}</>}
  </Panel>;
}

function StageProgress({ status, previousStatus }: { status: string; previousStatus?: string }) {
  const stages = Object.entries(STAGES);
  const stage = status === 'cancelled' ? previousStatus : status;
  const index = stage === 'rejected' ? 1 : stages.findIndex(([value]) => value === stage);
  return <ol className="lab-progress" aria-label="Laboratory workflow progress">
    {stages.map(([value, label], position) => {
      const current = position === index && status !== 'cancelled' && stage !== 'rejected';
      const completed = position < index || ((status === 'cancelled' || stage === 'rejected') && position === index);
      return <li key={value} className={current ? 'current' : completed ? 'completed' : 'upcoming'} aria-current={current ? 'step' : undefined}>
        {label}<span className="lab-screen-reader">{current ? ' current' : completed ? ' completed' : ' upcoming'}</span>
      </li>;
    })}
  </ol>;
}

function LabSpecimen({ sample, reasons }: { sample: Row; reasons: Record<string, string> }) {
  return <dl className="lab-facts">
    <div><dt>Specimen ID</dt><dd><code>{sample.specimen_id}</code></dd></div>
    <div><dt>Specimen type</dt><dd>{sample.specimen_type}</dd></div>
    <div><dt>Collected</dt><dd>{localTime(sample.collected_at)} MYT · {sample.collected_by}</dd></div>
    {sample.received_at && <div><dt>Received</dt><dd>{localTime(sample.received_at)} MYT · {sample.received_by}</dd></div>}
    {sample.rejection_reason && <div><dt>Rejection</dt><dd>{reasons[sample.rejection_reason] || sample.rejection_reason}{sample.rejection_note && ` · ${sample.rejection_note}`}
      {sample.rejected_at && <><br />{localTime(sample.rejected_at)} MYT · {sample.rejected_by}</>}</dd></div>}
  </dl>;
}

function LabReadings({ readings, label = 'Laboratory measurements' }: { readings: Reading[]; label?: string }) {
  return readings.length > 0 && <div className="table-wrap lab-readings"><table aria-label={label}>
    <thead><tr><th>Parameter</th><th>Result</th><th>Demo reference range</th><th>Classification</th><th>Remarks</th></tr></thead>
    <tbody>{readings.map(reading => <tr key={reading.code}>
      <th scope="row">{reading.label}</th><td>{reading.value} {reading.unit}</td>
      <td>{reading.normal_low}–{reading.normal_high} {reading.unit}</td>
      <td><Classification value={reading.classification} /></td><td>{reading.remarks || '—'}</td>
    </tr>)}</tbody>
  </table></div>;
}

export function LabReviewEvidence({ p, alert }: { p: WorkspaceProps; alert: Row }) {
  const evidence = decode(alert.evidence) || {};
  return <div className="staff-stack"><p>{evidence.panel || catalogue(p)[evidence.panel_code]?.label || 'Laboratory panel'} · {alert.indicator}</p>
    {alert.lab_review_kind === 'recollection' && evidence.specimen
      ? <LabSpecimen sample={decode(evidence.specimen)} reasons={p.config?.lab_rejection_reasons || {}} />
      : <LabReadings readings={savedReadings(evidence.measurements)} label="Released synthetic measurements" />}
  </div>;
}

function TransitionForm({ p, row, action, children, details = {}, invalid = false }: {
  p: WorkspaceProps; row: Row; action: Action; children?: ReactNode; details?: Row; invalid?: boolean;
}) {
  const command = useOperation(p, `lab-transition:${row.result_id}:${row.revision}:${action}`, 'transition_lab_request', 'command_id', row);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!command.locked && invalid) return;
    void command.submit({ result_id: row.result_id, expected_revision: row.revision, action, details });
  };
  return <form className="staff-form lab-transition" onSubmit={submit}>
    {children && <fieldset disabled={command.busy || command.locked}>{children}</fieldset>}
    <div className="staff-actions">
      <button type="submit" className={'button' + (action === 'cancel' || action === 'reject' || action === 'return_for_correction' ? ' secondary' : '')}
        disabled={command.busy || command.done || (!command.locked && invalid)}>
        {command.busy ? 'Saving…' : command.done ? 'Saved' : command.locked ? 'Retry identical submission' : ACTIONS[action]}
      </button>
      {command.locked && !command.done && <button className="button secondary" type="button" disabled={command.busy} onClick={command.reset}>Reset submission</button>}
    </div>
    {command.error && <p className="error" role="alert">{command.error}</p>}
  </form>;
}

function ResultsEntry({ p, row, panel }: { p: WorkspaceProps; row: Row; panel: PanelDefinition }) {
  const [draft, setDraft] = useDraft(scoped(p, `lab-results:${row.result_id}:${row.revision}`), () => ({
    readings: Object.fromEntries(savedReadings(row.measurements).map(reading => [reading.code, { value: String(reading.value), remarks: reading.remarks || '' }])),
    sample: (row.sample_scenario || '') as Scenario | '',
  }));
  const [scenario, setScenario] = useState<Scenario>('normal');
  const update = (code: string, patch: Partial<{ value: string; remarks: string }>) => {
    const reading = draft.readings[code] || { value: '', remarks: '' };
    setDraft({ ...draft, readings: { ...draft.readings, [code]: { ...reading, ...patch } } });
  };
  const generate = () => {
    setDraft({ readings: Object.fromEntries(panel.parameters.map((parameter, index) => {
      const value = index > 0 || scenario === 'normal' ? parameter.sample_normal
        : scenario === 'critical' ? parameter.critical_high : (parameter.normal_high + parameter.critical_high) / 2;
      return [parameter.code, { value: String(value), remarks: draft.readings[parameter.code]?.remarks || '' }];
    })), sample: scenario });
  };
  const invalid = panel.parameters.some(({ code }) => {
    const value = draft.readings[code]?.value;
    return !value?.trim() || !Number.isFinite(Number(value)) || Number(value) < 0;
  });
  const details = {
    readings: Object.fromEntries(panel.parameters.map(({ code }) => [code, { value: Number(draft.readings[code]?.value), remarks: draft.readings[code]?.remarks || '' }])),
    ...(draft.sample && { sample_scenario: draft.sample }),
  };
  return <TransitionForm p={p} row={row} action="submit_results" details={details} invalid={invalid}>
    <div className="lab-sample"><Field label="Sample scenario"><select value={scenario} onChange={e => setScenario(e.target.value as Scenario)}>
      {Object.entries(SCENARIOS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
    </select></Field><button type="button" className="button secondary" onClick={generate}>Generate Sample Results</button></div>
    {draft.sample && <p className="muted" role="status">Synthetic sample · {SCENARIOS[draft.sample]} · Values can be edited before submission.</p>}
    <div className="lab-entry-grid">{panel.parameters.map(parameter => <div key={parameter.code} className="lab-entry-row">
      <Field label={`${parameter.label} (${parameter.unit})`}><input type="number" min="0" step="any" required value={draft.readings[parameter.code]?.value || ''}
        onChange={e => update(parameter.code, { value: e.target.value })} /></Field>
      <Field label={`${parameter.label} remarks (optional)`}><input maxLength={500} value={draft.readings[parameter.code]?.remarks || ''}
        onChange={e => update(parameter.code, { remarks: e.target.value })} /></Field>
      <small className="muted">Demo reference range {parameter.normal_low}–{parameter.normal_high} {parameter.unit}</small>
    </div>)}</div>
  </TransitionForm>;
}

function ReasonedTransition({ p, row, action }: { p: WorkspaceProps; row: Row; action: 'reject' | 'return_for_correction' | 'cancel' }) {
  const [reason, setReason] = useDraft(scoped(p, `lab-reason:${row.result_id}:${row.revision}:${action}`), '');
  const [note, setNote] = useDraft(scoped(p, `lab-rejection-note:${row.result_id}:${row.revision}`), '');
  const rejection = action === 'reject';
  const details = rejection ? { rejection_reason: reason, ...(note.trim() && { rejection_note: note.trim() }) } : { reason: reason.trim() };
  return <TransitionForm p={p} row={row} action={action} details={details} invalid={!reason.trim() || (rejection && reason === 'other' && !note.trim())}>
    {rejection ? <><Field label="Rejection reason"><select required value={reason} onChange={e => setReason(e.target.value)}>
      <option value="">Select a reason</option>{Object.entries(p.config?.lab_rejection_reasons || {}).map(([code, label]) => <option key={code} value={code}>{String(label)}</option>)}
    </select></Field><Field label={reason === 'other' ? 'Rejection note' : 'Rejection note (optional)'}>
      <textarea rows={2} required={reason === 'other'} maxLength={500} value={note} onChange={e => setNote(e.target.value)} />
    </Field></> : <Field label={action === 'cancel' ? 'Cancellation reason' : 'Correction reason'}>
      <textarea rows={2} required maxLength={500} value={reason} onChange={e => setReason(e.target.value)} />
    </Field>}
  </TransitionForm>;
}

function LabActions({ p, row, actions }: { p: WorkspaceProps; row: Row; actions: Action[] }) {
  const panel = catalogue(p)[row.panel_code];
  return actions.length > 0 && <div className="lab-actions">
    {actions.map(action => {
      if (action === 'submit_results') return panel ? <ResultsEntry key={action} p={p} row={row} panel={panel} />
        : <p key={action} className="notice">The test catalogue is unavailable. Refresh to enter results.</p>;
      if (action === 'reject' || action === 'return_for_correction' || action === 'cancel') return <details key={action}>
        <summary>{ACTIONS[action]}</summary><ReasonedTransition p={p} row={row} action={action} />
      </details>;
      return <TransitionForm key={action} p={p} row={row} action={action} />;
    })}
  </div>;
}

function LabHistory({ p, history, current }: { p: WorkspaceProps; history: Row[]; current?: Row }) {
  const previous = new Map<string, Row>();
  history.forEach(record => {
    const sample = specimen(record);
    if (sample && sample.specimen_id !== current?.specimen_id) previous.set(sample.specimen_id, sample);
  });
  return history.length > 0 && <div className="staff-stack">
    {previous.size > 0 && <details><summary>Previous specimen attempts ({previous.size})</summary>
      {[...previous.values()].map(sample => <LabSpecimen key={sample.specimen_id} sample={sample} reasons={p.config?.lab_rejection_reasons || {}} />)}
    </details>}
    <details><summary>Status history ({history.length})</summary><ol className="lab-history-list">
      {history.map(record => <li key={record.history_id || record.sequence}>
        <strong>{HISTORY_LABELS[record.action] || STATUSES[record.status] || record.status}</strong>
        <span>{localTime(record.recorded_at)} MYT · {record.actor}</span>{record.reason && <p>{record.reason}</p>}
        {record.action === 'submit_results' && <details><summary>Submitted measurements</summary>
          <LabReadings readings={savedReadings(record.measurements)} label="Previously submitted measurements" />
        </details>}
      </li>)}
    </ol></details>
  </div>;
}

const COORDINATION_ACTIONS: Record<string, string> = {
  lab_findings_evaluated: 'Lab findings evaluated', lab_specimen_rejection_evaluated: 'Specimen rejection evaluated',
  lab_routing_evaluated: 'Coordinator checked routing', lab_released: 'Legacy result released', lab_failed: 'Legacy simulation failed',
};
function LabCoordination({ p, row, openReview }: { p: WorkspaceProps; row: Row; openReview: (review: Row) => void }) {
  const reviews = (p.state.alerts || []).filter(alert => alert.lab_result_id === row.result_id && alert.encounter_id === row.encounter_id);
  const events = (p.state.events || []).filter(event => event.correlation_id === (row.request_event_id || row.result_id));
  const eventIds = new Set(events.map(event => event.event_id));
  const actions = (p.state.actions || []).filter(action => eventIds.has(action.event_id) && ['lab_results', 'coordinator'].includes(action.agent));
  const routing = events.filter(event => ['lab.specimen_rejected', 'lab.released', 'lab.evaluated'].includes(event.event_type)
    || (!row.panel_code && event.event_type === 'lab.requested'));
  const failed = routing.find(event => event.processing_status === 'failed');
  if (!actions.length && !reviews.length && !routing.length) return null;
  return <details><summary>Agent actions and reviews</summary>
    {failed && <div className="error">Worker processing failed for this request. {p.canOpenWorkspace('activity')
      ? <button type="button" className="button secondary" onClick={() => p.onNavigate('activity', `workflow_events:${failed.event_id}`)}>Open worker event</button>
      : 'An administrator can inspect the worker event.'}</div>}
    {routing.some(event => ['pending', 'processing'].includes(event.processing_status)) && <p className="notice">Agent processing is pending.</p>}
    {!!reviews.length && <ul className="lab-coordination-list">{reviews.map(review => <li key={review.alert_id}>
      <span>{review.lab_review_kind === 'recollection' ? 'Specimen recollection' : review.lab_severity === 'critical' ? 'Urgent laboratory review' : 'Laboratory review'}</span> <Status value={review.status} />
      {p.canOpenWorkspace('inbox') && <button type="button" className="button secondary" onClick={() => openReview(review)}>Open in review inbox</button>}
    </li>)}</ul>}
    {!!actions.length && <ul className="lab-coordination-list">{actions.map(action => <li key={action.action_id}>
      {COORDINATION_ACTIONS[action.action] || String(action.action).replaceAll('_', ' ')} · {localTime(action.created_at)} MYT
    </li>)}</ul>}
  </details>;
}

function LabDetails({ p, row, actions, onClose, openReview }: {
  p: WorkspaceProps; row: Row; actions: Action[]; onClose: () => void; openReview: (review: Row) => void;
}) {
  const history = (p.state.lab_history || []).filter(record => record.result_id === row.result_id);
  const sample = specimen(row);
  const readings = savedReadings(row.measurements);
  const details = useRef<HTMLDivElement>(null);
  useEffect(() => { details.current?.focus(); }, [row.result_id]);
  return <div className="lab-detail" tabIndex={-1} ref={details} role="region" aria-label="Lab request details">
    <Panel title={panelLabel(p, row)}>
      <div className="lab-detail-header"><LabStatus value={row.status} /><button className="button secondary" type="button" onClick={onClose}>Close request details</button></div>
      <dl className="lab-facts">
        <div><dt>Lab request ID</dt><dd><code>{row.result_id}</code></dd></div>
        <div><dt>Patient and visit</dt><dd>{row.patient_id} · {row.encounter_id}</dd></div>
        <div><dt>Requested</dt><dd>{localTime(row.requested_at)}{row.requested_at && ' MYT'}{row.requested_by && ` · ${row.requested_by}`}</dd></div>
        {row.lab_priority && <div><dt>Priority</dt><dd>{row.lab_priority === 'urgent' ? 'Urgent' : 'Routine'}</dd></div>}
      </dl>
      {row.panel_code ? <>
        <StageProgress status={row.status} previousStatus={history.at(-1)?.previous_status} />
        {sample ? <LabSpecimen sample={sample} reasons={p.config?.lab_rejection_reasons || {}} />
          : <p className="muted">{catalogue(p)[row.panel_code]?.specimen_type || 'Specimen'} · Awaiting collection</p>}
        {readings.length > 0 && row.status !== 'processing' && <div className="lab-saved-results">
          <h3>{row.status === 'released' ? 'Released results' : 'Submitted results'}</h3>
          {row.sample_scenario && <p className="muted">Synthetic sample · {SCENARIOS[row.sample_scenario as Scenario]}</p>}
          <LabReadings readings={readings} />
          {row.verified_by && <p>Verified by {row.verified_by} · {localTime(row.completed_at)} MYT</p>}
        </div>}
        <LabActions key={`${row.result_id}:${row.revision}`} p={p} row={row} actions={actions} />
      </> : <div className={row.status === 'failed' ? 'error' : 'notice'}>
        {row.status === 'released' ? `Legacy synthetic result · ${row.value == null ? 'Unavailable' : `${row.value} ${row.unit || ''}`}`
          : row.status === 'failed' ? row.failure_reason || 'Legacy request failed.'
            : row.processing_status === 'failed' ? 'The worker could not finish this legacy request.' : 'Legacy request awaiting the workflow worker.'}
      </div>}
      <LabHistory p={p} history={history} current={sample} />
      <LabCoordination p={p} row={row} openReview={openReview} />
    </Panel>
  </div>;
}

export function LabTimeline({ p, visit, openRequest, openReview }: {
  p: WorkspaceProps; visit: Row; openRequest: (id: string) => void; openReview: (review: Row) => void;
}) {
  const requests = new Map((p.state.labs || []).filter(row => row.encounter_id === visit.encounter_id && row.patient_id === visit.patient_id)
    .map(row => [row.result_id, row]));
  const timeline = [
    ...(p.state.lab_history || []).filter(row => requests.has(row.result_id)).map(row => ({
      id: row.history_id || row.sequence, at: row.recorded_at, actor: row.actor, resultId: row.result_id,
      name: HISTORY_LABELS[row.action] || STATUSES[row.status] || row.status, review: null,
    })),
    ...(p.state.alerts || []).filter(alert => alert.lab_review_kind && requests.has(alert.lab_result_id)).map(alert => ({
      id: alert.alert_id, at: alert.created_at, actor: 'Coordinator Agent', resultId: alert.lab_result_id,
      name: alert.lab_review_kind === 'recollection' ? 'Recollection task routed'
        : alert.lab_severity === 'critical' ? 'Urgent laboratory review routed' : 'Laboratory review routed', review: alert,
    })),
  ].sort((left, right) => String(right.at).localeCompare(String(left.at)));
  return timeline.length > 0 && <Panel title="Laboratory milestones">
    <ul className="lab-coordination-list">{timeline.map(step => <li key={step.id}>
      <strong>{step.name}</strong> · {panelLabel(p, requests.get(step.resultId)!)} · {localTime(step.at)} MYT · {step.actor}
      {step.review && p.canOpenWorkspace('inbox') ? <button type="button" className="button secondary" onClick={() => openReview(step.review!)}>Open review</button>
        : <button type="button" className="button secondary" onClick={() => openRequest(step.resultId)}>Open lab request</button>}
    </li>)}</ul>
  </Panel>;
}

type Filters = { patient: string; panel: string; status: string; priority: string; result: string };
const INITIAL_FILTERS: Filters = { patient: '', panel: '', status: '', priority: '', result: '' };

function LabRequestList({ p, list, selected, select, linked, openReview }: {
  p: WorkspaceProps; list: Row[]; selected: string; select: (id: string) => void; linked: boolean; openReview: (review: Row) => void;
}) {
  const [page, setPage] = useState(1);
  const pages = Math.max(1, Math.ceil(list.length / PAGE_SIZE));
  const currentPage = Math.min(page, pages);
  const visits = new Map((p.state.encounters || []).map(visit => [visit.encounter_id, visit]));
  const visible = list.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE);
  const row = list.find(request => request.result_id === selected);
  return <>
    {list.length ? <div className="table-wrap"><table className="lab-request-table" aria-label="Laboratory requests" role="table">
      <thead role="rowgroup"><tr role="row">{LIST_COLUMNS.map(column => <th role="columnheader" scope="col" key={column}>{column}</th>)}</tr></thead>
      <tbody role="rowgroup">{visible.map(request => {
        const actions = availableActions(p, request, visits.get(request.encounter_id));
        const action = actions[0];
        const label = action === 'submit_results' ? 'Enter Results' : action ? ACTIONS[action] : 'View Request';
        const classifications = releasedClasses(request);
        const cells = [
          <code>{request.result_id}</code>, request.patient_id, panelLabel(p, request),
          specimen(request)?.specimen_type || catalogue(p)[request.panel_code]?.specimen_type || '—',
          request.lab_priority === 'urgent' ? 'Urgent' : request.lab_priority === 'routine' ? 'Routine' : '—',
          <LabStatus value={request.status} />, localTime(request.requested_at),
          classifications.length ? <div className="lab-classifications">{classifications.map(value => <Classification key={value} value={value} />)}</div> : '—',
          <button type="button" className="button secondary" aria-label={`${label} for ${request.result_id}`} aria-expanded={row?.result_id === request.result_id}
            onClick={() => select(row?.result_id === request.result_id ? '' : request.result_id)}>{label}</button>,
        ];
        return <tr role="row" key={request.result_id} className={request.result_id === row?.result_id ? 'selected' : ''}>
          {cells.map((cell, index) => <td role="cell" key={LIST_COLUMNS[index]} data-label={LIST_COLUMNS[index]}>{cell}</td>)}
        </tr>;
      })}</tbody>
    </table></div> : <p className="empty">No saved lab requests match these filters.</p>}
    {pages > 1 && <div className="lab-pagination" role="group" aria-label="Laboratory request pages">
      <button type="button" className="button secondary" disabled={currentPage === 1} onClick={() => setPage(currentPage - 1)}>Previous page</button>
      <span>Page {currentPage} of {pages}</span>
      <button type="button" className="button secondary" disabled={currentPage === pages} onClick={() => setPage(currentPage + 1)}>Next page</button>
    </div>}
    {row && !linked && <LabDetails key={row.result_id} p={p} row={row} actions={availableActions(p, row, visits.get(row.encounter_id))}
      onClose={() => select('')} openReview={openReview} />}
  </>;
}

export function LabRequests({ p, data, children, openReview }: {
  p: WorkspaceProps; data: Row[]; children?: ReactNode; openReview: (review: Row) => void;
}) {
  const [filters, setFilters] = useDraft(scoped(p, 'lab-filters'), INITIAL_FILTERS);
  const [selected, setSelected] = useDraft(scoped(p, 'selection:lab request'), '');
  const target = scoped(p, 'source-target:lab request');
  const [pinned, setPinned] = useState(() => sessionStorage.getItem(target));
  useEffect(() => {
    const load = () => setPinned(sessionStorage.getItem(target));
    window.addEventListener('hwa:source-selection', load);
    return () => window.removeEventListener('hwa:source-selection', load);
  }, [target]);
  const select = (id: string) => {
    sessionStorage.removeItem(target);
    setPinned(null);
    setSelected(id);
  };
  const panels = catalogue(p);
  const patientIds = Array.from(new Set(data.map(row => row.patient_id))).sort();
  const matches = data.filter(row => (!filters.patient || row.patient_id === filters.patient)
    && (!filters.panel || (row.panel_code || 'legacy') === filters.panel)
    && (!filters.status || filters.status === row.status || (filters.status === 'processing_queue' && ['specimen_received', 'processing'].includes(row.status)))
    && (!filters.priority || filters.priority === row.lab_priority)
    && (!filters.result || releasedClasses(row).includes(filters.result)))
    .sort((a, b) => Number(b.lab_priority === 'urgent') - Number(a.lab_priority === 'urgent')
      || String(b.requested_at || b.updated_at).localeCompare(String(a.requested_at || a.updated_at))
      || String(a.result_id).localeCompare(String(b.result_id)));
  const linked = (p.state.labs || []).find(request => request.result_id === pinned);
  const selection = pinned || selected;
  const filter = (key: keyof Filters, value: string) => setFilters({ ...filters, [key]: value });
  return <div className="staff-stack">
    <div className="lab-overview" role="group" aria-label="Laboratory workload">
      {OVERVIEW.map(card => {
        const count = data.filter(row => card.statuses.includes(row.status)).length;
        return <button className="lab-workload-card" key={card.filter} type="button" aria-label={`${card.label} ${count}`}
          aria-pressed={filters.status === card.filter} onClick={() => filter('status', filters.status === card.filter ? '' : card.filter)}>
          <span>{card.label}</span><strong>{count}</strong>
          {card.filter === 'processing_queue' && <small>{data.filter(row => row.status === 'specimen_received').length} ready to start</small>}
        </button>;
      })}
    </div>
    <Panel title="Laboratory requests">
      {children}
      <div className="lab-filters">
        <Field label="Patient"><select value={filters.patient} onChange={e => filter('patient', e.target.value)}><option value="">All patients</option>
          {patientIds.map(id => <option key={id} value={id}>{id}</option>)}</select></Field>
        <Field label="Test panel"><select value={filters.panel} onChange={e => filter('panel', e.target.value)}><option value="">All panels</option>
          {Object.entries(panels).map(([key, panel]) => <option key={key} value={key}>{panel.label}</option>)}<option value="legacy">Legacy tests</option></select></Field>
        <Field label="Workflow status"><select value={filters.status} onChange={e => filter('status', e.target.value)}><option value="">All statuses</option>
          <option value="processing_queue">Processing queue</option>{Object.entries(STATUSES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></Field>
        <Field label="Priority"><select value={filters.priority} onChange={e => filter('priority', e.target.value)}><option value="">All priorities</option>
          <option value="routine">Routine</option><option value="urgent">Urgent</option></select></Field>
        <Field label="Result classification"><select value={filters.result} onChange={e => filter('result', e.target.value)}><option value="">All classifications</option>
          {Object.entries(CLASSIFICATIONS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></Field>
      </div>
      {pinned && !linked && <p className="notice">The linked lab request is unavailable.</p>}
      <DateFilter storageKey={scoped(p, 'dates:labs:request')} rows={matches} fields={['requested_at', 'updated_at']}>
        {dated => <LabRequestList key={JSON.stringify([filters, dated.map(row => row.result_id)])} p={p} list={dated} selected={selection}
          select={select} linked={Boolean(linked)} openReview={openReview} />}
      </DateFilter>
      {linked && <LabDetails key={linked.result_id} p={p} row={linked}
        actions={availableActions(p, linked, (p.state.encounters || []).find(visit => visit.encounter_id === linked.encounter_id))}
        onClose={() => select('')} openReview={openReview} />}
    </Panel>
  </div>;
}
