import { useEffect, useState, type ReactNode } from 'react';
import { Field, Panel, Status, useDraft } from './UI';
import { decode, localTime } from './api';
import type { Row } from './types';
import type { WorkspaceProps } from './Workspaces';

const categories: Record<string, string> = {
  current: 'Current urgency', forecast: 'Future warning', data_quality: 'Data quality',
  information: 'Forecast updates', task: 'Assigned work', handover: 'Handovers',
  lab_finding: 'Laboratory findings', lab_recollection: 'Specimen recollection', lab_update: 'Laboratory releases',
};
const severity: Record<string, number> = { critical: 0, high: 1, medium: 2, low: 3 };
export const inboxSourceKey = (row: Row) => JSON.stringify([row.patient_id, row.encounter_id, row.source_table, row.source_id]);
export const inboxNeedsAttention = (row: Row) => Boolean(row.actionable || row.attention);
export const actionableCount = (rows: Row[]) => rows.filter(row => row.actionable).length;

function groups(rows: Row[], keyOf: (row: Row) => string) {
  const grouped = new Map<string, Row[]>();
  for (const row of rows) {
    const key = keyOf(row);
    if (!grouped.has(key)) grouped.set(key, []);
    grouped.get(key)!.push(row);
  }
  return [...grouped];
}

function SourceGroup({ items, p, selected, choose, detail }: {
  items: Row[]; p: WorkspaceProps; selected: string | null;
  choose: (key: string | null) => void; detail: (row: Row) => ReactNode;
}) {
  const first = items[0];
  const updates = first.category === 'information';
  const listed = updates ? [...items].sort((a, b) => String(b.prediction_as_of || '').localeCompare(String(a.prediction_as_of || ''))) : items;
  function sourceRow(row: Row) {
    const key = inboxSourceKey(row);
    const isOpen = selected === key;
    const alert = row.source_table === 'alerts' ? p.state.alerts?.find(a => a.alert_id === row.source_id && a.encounter_id === row.encounter_id && a.patient_id === row.patient_id) : undefined;
    const savedForecast = row.source_table === 'forecast_predictions' ? p.state.forecasts?.find(f => f.forecast_prediction_id === row.source_id && f.encounter_id === row.encounter_id && f.patient_id === row.patient_id) : undefined;
    const evidence = decode(alert?.evidence) || {};
    const reference = evidence.reference_rule_explanation || {};
    const lab = row.category?.startsWith('lab_');
    const asOf = row.as_of || row.prediction_as_of || alert?.created_at;
    return <div key={key} className="inbox-row" data-fsv-patient={lab ? undefined : row.patient_id} data-fsv-visit={lab ? undefined : row.encounter_id}
      data-fsv-alert={lab ? undefined : alert?.alert_id} data-fsv-actionable={lab ? undefined : Boolean(row.actionable)}
      data-fsv-revision={lab ? undefined : row.revision ?? undefined} data-fsv-category={lab ? undefined : row.category}>
      <button type="button" aria-expanded={isOpen} className="inbox-row-button" onClick={() => choose(isOpen ? null : key)}>
        <span><strong data-fsv-evidence={lab ? undefined : alert?.forecast_prediction_id ? 'review-warning' : row.source_table === 'forecast_predictions' ? 'saved-update' : alert ? 'current-advisory' : undefined}
          data-fsv-prediction={alert?.forecast_prediction_id || (row.source_table === 'forecast_predictions' ? row.source_id : undefined)}
          data-fsv-source={lab ? undefined : alert ? evidence.source_event_id || alert.current_observation_id : savedForecast?.source_event_id}>{row.title}</strong>
          {lab && row.severity === 'critical' && !row.title?.toLowerCase().includes('urgent') && <span className="status status-critical">Urgent</span>}
          {!lab && row.severity && !row.title?.toLowerCase().includes(row.severity) && <Status value={row.severity} />} <Status value={row.status} /></span>
        <span>{row.owner || (row.source_table === 'alerts' ? 'Nurse / Admin queue' : '')}{row.freshness && row.freshness !== 'current' && ` · ${row.freshness}`}</span>
        {!lab && alert && !alert.forecast_prediction_id && <small>Model {evidence.urgency_label || 'unavailable'} · Reference {reference.urgency_label || 'unavailable'}{reference.observed_trigger && ` · ${reference.observed_trigger.replaceAll('_', ' ')}`}</small>}
        {asOf && <small>{localTime(asOf)} MYT</small>}
      </button>
      {isOpen && <div className="inbox-detail">{detail(row)}</div>}
    </div>;
  }
  return <div className="inbox-group">
    <h4>{categories[first.category] || first.category} · {String(first.producer || 'Staff').replaceAll('_', ' ')}
      {first.horizon_minutes && ` · ${first.horizon_minutes} min`}</h4>
    {updates && first.endpoint_version && <small>{first.endpoint_version}</small>}
    {updates ? <>{sourceRow(listed[0])}{listed.length > 1 && <details open={listed.slice(1).some(r => inboxSourceKey(r) === selected) || undefined}>
      <summary>Earlier forecast updates ({listed.length - 1})</summary>{listed.slice(1).map(sourceRow)}
    </details>}</> : listed.map(sourceRow)}
  </div>;
}

export function ReviewInbox({ p, detail }: { p: WorkspaceProps; detail: (row: Row) => ReactNode }) {
  const prefix = `staff:${p.actor.username}:${p.actor.role}:main:inbox`;
  const [scope, setScope] = useDraft(prefix + ':scope', p.actor.role === 'viewer' ? 'all' : 'mine');
  const [origin, setOrigin] = useDraft(prefix + ':origin', 'all');
  const [tab, setTab] = useDraft(prefix + ':tab', 'work');
  const [selected, setSelected] = useState<string | null>(() => sessionStorage.getItem(prefix + ':target'));
  useEffect(() => {
    const readTarget = () => setSelected(sessionStorage.getItem(prefix + ':target'));
    window.addEventListener('hwa:source-selection', readTarget);
    return () => window.removeEventListener('hwa:source-selection', readTarget);
  }, [prefix]);
  const choose = (key: string | null) => {
    if (key) sessionStorage.setItem(prefix + ':target', key);
    else sessionStorage.removeItem(prefix + ':target');
    setSelected(key);
  };
  const all = p.state.review_inbox || [];
  const visits = p.state.encounters || [];
  const visitScope = p.encounterExplicitlySelected === false ? '' : p.encounterId;
  const scopedRows = all.filter(row => {
    if (visitScope && row.encounter_id !== visitScope) return false;
    if (origin === 'manual' && row.is_simulation || origin === 'simulation' && !row.is_simulation) return false;
    if (scope === 'handovers') return row.received;
    return scope === 'all' || row.received || row.actionable || !row.owner || row.owner === p.actor.username;
  });
  const visible = scopedRows.filter(row => (tab === 'work') === inboxNeedsAttention(row));
  const activeSource = all.find(row => inboxSourceKey(row) === selected && (!visitScope || row.encounter_id === visitScope));
  if (activeSource && !visible.includes(activeSource)) visible.push(activeSource);
  visible.sort((a, b) => (severity[a.severity] ?? 4) - (severity[b.severity] ?? 4));
  const patients = groups(visible, row => row.patient_id);
  const hiddenTarget = selected && !visible.some(row => inboxSourceKey(row) === selected);
  return <div className="staff-stack review-inbox" data-fsv-actor={p.actor.username} data-fsv-role={p.actor.role}
    data-fsv-selected-visit={visitScope} data-fsv-tab={tab} data-fsv-scope={scope} data-fsv-origin={origin}>
    <div className="inbox-toolbar">
      <div className="tabs" role="tablist" aria-label="Review inbox views">
        {[['work', 'Work'], ['history', 'Updates and history']].map(([key, label]) => <button key={key} role="tab" aria-selected={tab === key} className={tab === key ? 'active' : ''} onClick={() => { choose(null); setTab(key); }}>{label}</button>)}
      </div>
      <Field label="Inbox scope"><select value={scope} onChange={e => { choose(null); setScope(e.target.value); }}>
        {p.actor.role !== 'viewer' && <option value="mine">My work and unassigned reviews</option>}
        {p.actor.role !== 'viewer' && <option value="handovers">My received handovers</option>}
        <option value="all">All permitted work</option>
      </select></Field>
      <Field label="Visit source"><select value={origin} onChange={e => { choose(null); setOrigin(e.target.value); }}>
        <option value="all">Manual and simulation</option><option value="manual">Manual only</option><option value="simulation">Simulation only</option>
      </select></Field>
    </div>
    <div role="tabpanel" className="staff-stack">
      {tab === 'work' && <p className="inbox-count"><strong>{actionableCount(scopedRows)}</strong> actionable for you · {visitScope ? 'Selected visit' : 'All visits'}</p>}
      {hiddenTarget && <p className="notice" role="status">The selected source is unavailable in this view.</p>}
      {!visible.length && <p className="empty">{tab === 'work' ? 'No work in this selection.' : 'No saved updates in this selection.'}</p>}
      {patients.map(([patient, patientRows]) => <Panel key={patient} title={visits.find(v => v.patient_id === patient)?.display_name || patient}>
        {groups(patientRows, row => row.encounter_id).map(([visitId, visitRows]) => {
          const visit = visits.find(v => v.patient_id === patient && v.encounter_id === visitId);
          return <section className="inbox-visit" key={visitId} aria-label={`Visit ${visitId}`}>
            <h3>{patient} · {visit?.started_at ? localTime(visit.started_at) : visitId}{Boolean(visit?.is_simulation) && ' · Simulation'}</h3>
            {groups(visitRows, row => JSON.stringify([row.category, row.producer, row.endpoint_version, row.horizon_minutes])).map(([key, items]) =>
              <SourceGroup key={key} items={items} p={p} selected={selected} choose={choose} detail={detail} />)}
          </section>;
        })}
      </Panel>)}
    </div>
  </div>;
}
