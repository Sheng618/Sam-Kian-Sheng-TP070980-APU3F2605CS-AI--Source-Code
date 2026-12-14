import { Component, Suspense, lazy, useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import {
  ArrowUpRight, Bell, BrainCircuit, CalendarDays, ChevronRight, CircleHelp, ClipboardList, FlaskConical, HeartPulse,
  Layers3, Maximize, Minimize, PersonStanding, Pill, RefreshCw, RotateCcw, ShieldCheck, Users,
} from 'lucide-react';
import { localTime } from './api';
import { Playback, usePlayback } from './Playback';
import { actionableCount } from './ReviewInbox';
import { departments, departmentFor, workflowAgent } from './sceneModel';
import type { Row, WorkspaceAccess } from './types';

const Scene = lazy(() => import('./HospitalScene'));
const departmentIcons = { patients: Users, observations: HeartPulse, labs: FlaskConical, scheduling: CalendarDays, handovers: ClipboardList, pharmacy: Pill, insurance: ShieldCheck };
const agentIcons = { coordinator: Layers3, vitals_monitoring: HeartPulse, patient_risk: BrainCircuit, lab_results: FlaskConical, scheduler: CalendarDays, pharmacy: Pill, insurance: ShieldCheck };
type Navigation = { canOpenWorkspace: WorkspaceAccess; onNavigate: (page: string) => void };
export type WorkloadDestination = 'patients' | 'inbox' | 'scheduling' | 'handovers';
type SnapshotStatus = { stale: boolean; updatedAt: number; onRefresh: () => Promise<unknown> };

class SceneBoundary extends Component<{ children: ReactNode; onFailure: () => void }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  componentDidCatch() { this.props.onFailure(); }
  render() { return this.state.failed ? null : this.props.children; }
}

function useReducedMotion() {
  const [reduced, setReduced] = useState(() => window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  useEffect(() => {
    const media = window.matchMedia('(prefers-reduced-motion: reduce)');
    const update = () => setReduced(media.matches);
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, []);
  return [reduced, setReduced] as const;
}

function usePresentation() {
  const panel = useRef<HTMLDivElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const [native, setNative] = useState(false);
  const [expanded, setExpanded] = useState(false);
  useEffect(() => {
    const update = () => setNative(document.fullscreenElement === panel.current);
    document.addEventListener('fullscreenchange', update);
    return () => document.removeEventListener('fullscreenchange', update);
  }, []);
  useEffect(() => {
    const root = panel.current;
    if (!expanded || !root) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const blocked: HTMLElement[] = [];
    for (let element: HTMLElement | null = root; element?.parentElement && element !== document.body; element = element.parentElement) {
      for (const sibling of element.parentElement.children) {
        if (sibling !== element && sibling instanceof HTMLElement && !sibling.inert) {
          sibling.inert = true;
          blocked.push(sibling);
        }
      }
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        setExpanded(false);
      }
    };
    toggle.current?.focus({ preventScroll: true });
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      blocked.forEach(element => { element.inert = false; });
      document.body.style.overflow = previousOverflow;
      toggle.current?.focus({ preventScroll: true });
    };
  }, [expanded]);
  const togglePresentation = async () => {
    if (expanded) { setExpanded(false); return; }
    if (native) { await document.exitFullscreen(); return; }
    if (panel.current?.requestFullscreen && document.fullscreenEnabled) {
      try {
        await panel.current.requestFullscreen();
        return;
      } catch { /* Use the in-page presentation when the browser declines fullscreen. */ }
    }
    setExpanded(true);
  };
  return { panel, toggle, expanded, presenting: native || expanded, togglePresentation };
}

const manual = (row: Row) => !row.is_simulation;
function HospitalMetrics({ state, canOpenWorkspace, onOpen, stale }: {
  state: Record<string, Row[]>; canOpenWorkspace: WorkspaceAccess; onOpen: (target: WorkloadDestination) => void; stale: boolean;
}) {
  const metrics = [
    { label: 'Active patients', detail: 'Patient records', value: state.patients?.filter(row => manual(row) && row.status === 'active').length, icon: Users, target: 'patients' },
    { label: 'Actionable reviews', detail: 'In your review inbox', value: state.review_inbox && actionableCount(state.review_inbox.filter(manual)), icon: Bell, target: 'inbox' },
    { label: 'Appointment proposals', detail: 'Awaiting staff confirmation', value: state.appointments?.filter(row => manual(row) && row.status === 'proposed').length, icon: CalendarDays, target: 'scheduling' },
    { label: 'Open handovers', detail: 'Pending or acknowledged', value: state.handovers?.filter(row => manual(row) && ['pending', 'acknowledged'].includes(row.status)).length, icon: ClipboardList, target: 'handovers' },
  ] as const;
  const cards = metrics.filter(metric => canOpenWorkspace(metric.target));
  if (!cards.length) return null;
  return <section className="hospital-workload" aria-labelledby="hospital-workload-title">
    <div className="workload-heading"><h2 id="hospital-workload-title">Hospital workload</h2>
      <p>{stale ? 'Last saved counts. ' : ''}Excludes automated simulation visits.</p></div>
    <div className="hospital-metrics">{cards.map(({ label, detail, value, icon: Icon, target }) =>
      <button className="hospital-metric" key={target} onClick={() => onOpen(target)}>
        <span className="metric-icon" aria-hidden="true"><Icon size={18} /></span>
        <span className="metric-content"><span className="metric-title">{label}</span>
          <span className="metric-value">{value ?? <span aria-label="Unavailable">—</span>}</span><span className="metric-detail">{detail}</span></span>
        <ArrowUpRight className="metric-arrow" size={16} aria-hidden="true" />
      </button>)}</div>
  </section>;
}

function HospitalStatus({ events, status, showEvents, canOpenWorkspace, onNavigate }: Navigation & {
  events?: Row[]; status: SnapshotStatus; showEvents: boolean;
}) {
  const [retrying, setRetrying] = useState(false);
  const pending = events?.filter(row => manual(row) && row.processing_status === 'pending').length;
  const failed = events?.filter(row => manual(row) && row.processing_status === 'failed').length;
  const refresh = async () => {
    setRetrying(true);
    try { await status.onRefresh(); } finally { setRetrying(false); }
  };
  return <section className="hospital-status" aria-label="System status">
    <div className="hospital-status-row">
      <span className="hospital-indicator" data-tone={status.stale ? 'error' : retrying ? 'neutral' : 'ready'}>
        {retrying ? 'Refreshing saved state…' : status.stale ? 'Saved state connection interrupted' : 'Saved state connected'}</span>
      {showEvents && <div className="hospital-event-status">
        <span className="hospital-indicator" data-tone={pending ? 'pending' : 'neutral'}>{pending == null ? 'Queue count unavailable'
          : pending ? `${pending} queued request${pending === 1 ? '' : 's'}` : 'No queued requests'}</span>
        <span className="hospital-indicator" data-tone={failed ? 'error' : 'neutral'}>{failed == null ? 'Failed count unavailable'
          : failed ? `${failed} failed event${failed === 1 ? '' : 's'}` : 'No failed events'}</span>
      </div>}
      <div className="hospital-status-actions">
        {canOpenWorkspace('activity') && <button className="text-button" onClick={() => onNavigate('activity')}>Activity log<ArrowUpRight size={14} /></button>}
        <button className="text-button" disabled={retrying} onClick={() => void refresh()}><RefreshCw size={15} />{status.stale ? 'Retry saved state' : 'Refresh saved state'}</button>
      </div>
    </div>
    {status.stale && <p className="hospital-status-warning" role="alert">Showing the last saved snapshot from {localTime(status.updatedAt)} MYT. Workload and event counts may be out of date.</p>}
  </section>;
}

function DepartmentNavigation({ canOpenWorkspace, onNavigate, active }: Navigation & { active: string }) {
  const rooms = departments.filter(room => canOpenWorkspace(room.id));
  if (!rooms.length) return null;
  return <nav className="hospital-departments" aria-label="Department shortcuts">{rooms.map(room => {
    const Icon = departmentIcons[room.id as keyof typeof departmentIcons];
    return <button key={room.id} className="department-button" data-active={room.id === active || undefined} onClick={() => onNavigate(room.id)}>
      <span className="department-icon" style={{ background: room.color }} aria-hidden="true"><Icon size={17} /></span>
      <strong>{room.name}</strong><ArrowUpRight size={13} aria-hidden="true" />
    </button>;
  })}</nav>;
}

function AgentDirectory({ agents, selected, canOpenWorkspace, onNavigate, configError, onRetry }: Navigation & {
  agents?: Row[]; selected?: string; configError: boolean; onRetry: () => void;
}) {
  return <section className="panel hospital-agents" aria-label="Multi-agent system">
    <details className="hospital-agent-directory">
      <summary><Layers3 size={19} aria-hidden="true" /><span>Multi-agent system</span>{agents && <small>{agents.length} agents</small>}</summary>
      {configError ? <div className="agent-config-message"><p role="alert">The agent directory could not be loaded.</p>
        <button className="text-button" onClick={onRetry}>Try again</button></div>
        : !agents ? <p className="agent-config-message" role="status">Loading agent responsibilities…</p>
        : <div className="hospital-agent-list">{agents.map(agent => {
          const Icon = agentIcons[agent.id as keyof typeof agentIcons] ?? Layers3;
          const active = agent.id === selected;
          return <article key={agent.id} className="hospital-agent" data-active={active || undefined}>
            <span className="agent-directory-icon"><Icon size={18} aria-hidden="true" /></span>
            <div><div className="agent-directory-title"><h3>{agent.title}</h3>{active && <span>Selected workflow agent</span>}</div>
              <p>{agent.responsibility}</p>
              <details className="agent-details"><summary>Event details</summary>
                <dl><dt>Input events</dt><dd>{agent.inputs?.join(', ')}</dd><dt>Output events and records</dt><dd>{agent.outputs}</dd></dl>
              </details>
            </div>
          </article>;
        })}</div>}
    </details>
    {canOpenWorkspace('models') && <button className="text-button" onClick={() => onNavigate('models')}>ML process<ArrowUpRight size={14} /></button>}
  </section>;
}

export function HospitalHome({ state, encounterId, agents, configError, onRetryConfig, status, sessionKey, canOpenWorkspace, onNavigate, onOpenWorkload }: Navigation & {
  onOpenWorkload: (target: WorkloadDestination) => void; state: Record<string, Row[]>; encounterId: string; agents?: Row[];
  configError: boolean; onRetryConfig: () => void; status: SnapshotStatus; sessionKey: string;
}) {
  const [overlay, setOverlay] = useState(true);
  const [twoD, setTwoD] = useState(false);
  const [failed, setFailed] = useState(false);
  const [reduced, setReduced] = useReducedMotion();
  const resetScene = useRef<(() => void) | null>(null);
  const onSceneFailure = useCallback(() => setFailed(true), []);
  const view2D = twoD || failed;
  const canPlayEncounter = canOpenWorkspace('observations');
  const playbackEncounter = canPlayEncounter ? encounterId : '';
  const playback = usePlayback(playbackEncounter, reduced, sessionKey);
  const presentation = usePresentation();
  return <div className="hospital-home">
    <div className="page-intro hospital-intro">
      <div><h1>Hospital overview</h1><p>View hospital workload and follow saved activity through the synthetic hospital.</p></div>
      {canOpenWorkspace('journey') && <button className="button secondary" onClick={() => onNavigate('journey')}>Patient workflow<ChevronRight size={16} /></button>}
    </div>
    <HospitalMetrics state={state} canOpenWorkspace={canOpenWorkspace} onOpen={onOpenWorkload} stale={status.stale} />
    <HospitalStatus events={state.events} status={status} showEvents={canPlayEncounter} canOpenWorkspace={canOpenWorkspace} onNavigate={onNavigate} />
    <div className="hospital-layout" ref={presentation.panel} data-expanded={presentation.expanded || undefined}
      role={presentation.expanded ? 'dialog' : undefined} aria-modal={presentation.expanded || undefined} aria-label="Hospital and workflow playback">
      <section className="hospital-stage panel" aria-labelledby="hospital-map-title">
        <header className="stage-toolbar">
          <h2 id="hospital-map-title">Hospital map</h2>
          <div className="stage-controls">
            <div className="view-switch" role="group" aria-label="Hospital map view">
              <button aria-pressed={!view2D} onClick={() => { setTwoD(false); setFailed(false); }}>3D</button>
              <button aria-pressed={view2D} onClick={() => setTwoD(true)}>2D</button>
            </div>
            <button className="map-tool" type="button" aria-label="Agent overlay" aria-pressed={overlay && !view2D} disabled={view2D}
              title="Agent overlay" onClick={() => setOverlay(!overlay)}><Layers3 size={17} /><span>Agents</span></button>
            <button className="map-tool" type="button" aria-label="Reduced motion" aria-pressed={reduced}
              title="Reduced motion" onClick={() => setReduced(!reduced)}><PersonStanding size={17} /><span>Reduced motion</span></button>
            <button className="map-tool" type="button" aria-label="Reset view" title="Reset view" disabled={view2D}
              onClick={() => resetScene.current?.()}><RotateCcw size={17} /></button>
            <button className="map-tool" type="button" aria-label={presentation.presenting ? 'Exit fullscreen' : 'Fullscreen'}
              title={presentation.presenting ? 'Exit fullscreen' : 'Fullscreen'} ref={presentation.toggle}
              onClick={() => void presentation.togglePresentation()}>{presentation.presenting ? <Minimize size={18} /> : <Maximize size={18} />}</button>
          </div>
        </header>
        {view2D ? <div className="hospital-fallback">
          <h3>Department navigation</h3>
          {failed && <p role="status">3D is unavailable. Open a department here or select 3D to try again.</p>}
          <DepartmentNavigation canOpenWorkspace={canOpenWorkspace} onNavigate={onNavigate} active={departmentFor(playback.step)} />
        </div> : <>
          <SceneBoundary onFailure={onSceneFailure}>
            <Suspense fallback={<div className="scene-loading" role="status">Preparing the hospital view…</div>}>
              <Scene step={playback.step} overlay={overlay} reduced={reduced} resetView={resetScene} canOpenWorkspace={canOpenWorkspace} onNavigate={onNavigate} onFailure={onSceneFailure} />
            </Suspense>
          </SceneBoundary>
          <div className="stage-navigation">
            <div className="map-guide"><p>{presentation.presenting && 'Synthetic simulation · '}Drag to rotate · Scroll to zoom</p>
              <details className="map-legend"><summary><CircleHelp size={15} aria-hidden="true" />Map legend</summary>
                <dl>
                  <dt><i data-cue="active" />Active department</dt><dd>Highlighted room or label for the selected saved step.</dd>
                  <dt><i data-cue="staff" />Saved staff action</dt><dd>A ring marks the illustrated staff role.</dd>
                  <dt><i data-cue="route" />Recorded event transfer</dt><dd>An arrow shows a saved transfer between components.</dd>
                  <dt><i data-cue="coordinator" />Coordinator</dt><dd>The routing hub highlights on relevant saved steps.</dd>
                  <dt><i data-cue="advisory" />ML advisory</dt><dd>The display highlights advisory steps. The saved result appears in playback.</dd>
                </dl>
                <p>Illustrated staff and rooms represent the simulated system. Pulses follow saved information and do not track patient location.</p>
              </details>
            </div>
            <DepartmentNavigation canOpenWorkspace={canOpenWorkspace} onNavigate={onNavigate} active={departmentFor(playback.step)} />
          </div>
        </>}
      </section>
      <Playback playback={playback} encounterId={playbackEncounter} recordedOnly={!canPlayEncounter} agents={agents} />
    </div>
    <AgentDirectory agents={agents} selected={workflowAgent(playback.step)} configError={configError} onRetry={onRetryConfig}
      canOpenWorkspace={canOpenWorkspace} onNavigate={onNavigate} />
  </div>;
}
