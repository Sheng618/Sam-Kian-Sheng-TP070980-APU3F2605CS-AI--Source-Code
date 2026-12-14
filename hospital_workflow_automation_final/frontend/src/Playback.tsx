import { useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { BookOpen, Pause, Play, Radio, RotateCcw, SkipBack, SkipForward } from 'lucide-react';
import { request, localTime } from './api';
import { Panel, Status } from './UI';
import { LiveTracker, freezeTrace, seekStep, uniqueSteps } from './replay';
import { departments, departmentFor, sceneCue, software, softwareDetail, workflowAgent } from './sceneModel';
import type { Row, Trace, TraceStep } from './types';

type CaseIndex = { cases: { id: string; title: string; description: string; file: string }[]; unavailable?: string };

export function usePlayback(encounterId: string, reduced: boolean, sessionKey?: string) {
  const [mode, setMode] = useState<'replay' | 'live'>('replay');
  const [caseId, setCaseId] = useState('');
  const [frozen, setFrozen] = useState<{ key: string; trace: Trace }>();
  const [index, setIndex] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [liveStep, setLiveStep] = useState<TraceStep>();
  const [liveNew, setLiveNew] = useState<ReadonlySet<string>>(new Set());
  const [liveReady, setLiveReady] = useState(false);
  const tracker = useRef(new LiveTracker());
  const readingBaseline = useRef(false);
  const queue = useRef<TraceStep[]>([]);
  const cases = useQuery({ queryKey: ['cases'], queryFn: () => request<CaseIndex>('/cases'), retry: false });
  const selectedCase = cases.data?.cases.find(c => c.id === caseId);
  const live = useQuery({
    queryKey: sessionKey ? ['trace', encounterId, sessionKey] : ['trace', encounterId],
    queryFn: () => request<Trace>(`/encounters/${encodeURIComponent(encounterId)}/trace`),
    enabled: !!encounterId, refetchInterval: mode === 'live' ? 2000 : false, refetchIntervalInBackground: false, retry: false,
  });
  const recorded = useQuery({
    queryKey: ['recorded', selectedCase?.file],
    queryFn: async () => {
      const response = await fetch(selectedCase!.file);
      if (!response.ok) throw new Error('The selected case file could not be read.');
      return await response.json() as Trace;
    },
    enabled: !!selectedCase, retry: false,
  });
  useEffect(() => {
    if (!caseId && cases.data?.cases.length && !encounterId) setCaseId(cases.data.cases[0].id);
  }, [cases.data, caseId, encounterId]);

  const sourceKey = caseId ? `case:${caseId}` : `encounter:${encounterId}`;
  const selection = useRef({ key: sourceKey });
  useEffect(() => {
    selection.current = { key: sourceKey };
    setIndex(0);
    setPlaying(false);
    setFrozen(undefined);
  }, [sourceKey]);
  const source = caseId ? recorded.data : live.data;
  useEffect(() => {
    if (source) setFrozen(current => current?.key === sourceKey ? current : { key: sourceKey, trace: freezeTrace(source) });
  }, [source, sourceKey]);

  const trace = mode === 'live' ? live.data : frozen?.key === sourceKey ? frozen.trace : undefined;
  const steps = uniqueSteps(trace?.steps || []);
  const position = seekStep(index, steps.length);
  const atEnd = steps.length > 0 && position === steps.length - 1;
  const { refetch: readLive } = live;
  useEffect(() => {
    queue.current = [];
    tracker.current = new LiveTracker();
    setLiveStep(undefined);
    setLiveNew(new Set());
    setLiveReady(false);
    if (mode !== 'live' || !encounterId) return;
    let current = true;
    readingBaseline.current = true;
    // The cached replay trace may predate opening Live by several minutes.
    void readLive({ cancelRefetch: false }).then(result => {
      if (!current) return;
      readingBaseline.current = false;
      if (result.isSuccess) {
        tracker.current.observe(encounterId, result.data.steps);
        setLiveReady(true);
      }
    });
    return () => { current = false; };
  }, [encounterId, mode, readLive]);
  useEffect(() => {
    if (mode !== 'live' || readingBaseline.current || !live.data || live.isError) return;
    const fresh = tracker.current.observe(encounterId, live.data.steps);
    queue.current.push(...fresh);
    setLiveReady(true);
    if (fresh.length) setLiveNew(current => new Set([...current, ...fresh.map(step => step.id)]));
  }, [live.data, live.isError, mode, encounterId]);
  useEffect(() => {
    if (mode !== 'live') return;
    const timer = window.setInterval(() => {
      const next = queue.current.shift();
      if (next) setLiveStep(next);
    }, reduced ? 600 : 1600);
    return () => window.clearInterval(timer);
  }, [mode, reduced]);
  useEffect(() => {
    if (atEnd) setPlaying(false);
  }, [atEnd]);
  useEffect(() => {
    if (!playing || atEnd || mode !== 'replay' || steps.length < 2) return;
    const timer = window.setTimeout(() => setIndex(position + 1), 1800 / speed);
    return () => window.clearTimeout(timer);
  }, [playing, atEnd, mode, position, speed, steps.length]);

  const loadLatest = async () => {
    if (!caseId && !encounterId) return;
    setPlaying(false);
    const requested = selection.current;
    const result = await (caseId ? recorded.refetch() : live.refetch());
    if (result.isSuccess && requested === selection.current) {
      setFrozen({ key: requested.key, trace: freezeTrace(result.data) });
      setIndex(0);
    }
  };
  const selectCase = (id: string) => { setPlaying(false); setCaseId(id); };
  const seek = (next: number) => { setPlaying(false); setIndex(seekStep(next, steps.length)); };
  const togglePlayback = () => {
    if (atEnd) setIndex(0);
    setPlaying(!playing);
  };
  return {
    mode, setMode, caseId, selectCase, cases, live, recorded, trace, steps, index: position, playing, atEnd, seek,
    setPlaying, togglePlayback, speed, setSpeed, loadLatest, step: mode === 'live' ? liveStep : steps[position],
    liveStep, liveNew, liveReady, selectedCase, reduced,
  };
}
export type PlaybackState = ReturnType<typeof usePlayback>;

function Retry({ message, fetching, onRetry, alert = true }: { message: string; fetching: boolean; onRetry: () => void; alert?: boolean }) {
  return <div className={alert ? 'playback-error' : 'playback-unavailable'}>
    <p role={alert ? 'alert' : undefined}>{message}</p>
    <button type="button" className="text-button" disabled={fetching} onClick={onRetry}>{fetching ? 'Retrying…' : 'Try again'}</button>
  </div>;
}
export function Playback({ playback: p, encounterId, recordedOnly = false, agents }: {
  playback: PlaybackState; encounterId: string; recordedOnly?: boolean; agents?: Row[];
}) {
  const replay = p.mode === 'replay';
  const selectedQuery = p.caseId ? p.recorded : p.live;
  const sourceLabel = p.caseId ? 'Packaged synthetic case' : 'Frozen visit snapshot';
  const sourceFailed = replay && Boolean(p.caseId || encounterId) && selectedQuery.isError;
  const sourceLoading = replay && Boolean(p.selectedCase || (!p.caseId && encounterId)) && selectedQuery.isPending;
  return <Panel className="playback-panel">
    <div className="playback-heading"><h2>Workflow playback</h2>
      <div className="segmented" role="group" aria-label="Playback mode">
        <button aria-pressed={replay} onClick={() => { p.setMode('replay'); p.setPlaying(false); }}><BookOpen size={15} />Recorded</button>
        {!recordedOnly && <button aria-pressed={!replay} onClick={() => { p.setMode('live'); p.setPlaying(false); }}><Radio size={15} />Live</button>}
      </div>
    </div>
    {replay ? <>
      <label className="playback-case"><span className="playback-case-label">Case to replay{p.trace && <small>{sourceLabel}</small>}</span><select aria-label="Case to replay" value={p.caseId} onChange={e => p.selectCase(e.target.value)}>
        <option value="" disabled={!encounterId}>{encounterId ? 'Selected visit · frozen trace' : 'Select a recorded case'}</option>
        {p.cases.data?.cases.map(c => <option value={c.id} key={c.id}>{c.title}</option>)}
      </select></label>
      <p className="playback-description">{p.selectedCase?.description || (encounterId
        ? 'Replay a frozen copy of the selected visit with its original timestamps.'
        : 'Explore saved synthetic cases and their original timestamps.')}</p>
      {p.cases.isError ? <Retry message={p.cases.data ? 'The case list could not be refreshed. Showing the last loaded list.' : 'The recorded case list could not be loaded.'}
        fetching={p.cases.isFetching} onRetry={() => void p.cases.refetch()} /> : p.cases.isPending
        ? <p className="playback-message" role="status">Loading the recorded case list…</p>
        : !p.cases.data?.cases.length && <Retry message={p.cases.data?.unavailable || 'No packaged cases are available.'}
          fetching={p.cases.isFetching} onRetry={() => void p.cases.refetch()} alert={false} />}
      {sourceFailed && <Retry message={p.trace ? 'The recorded snapshot could not be refreshed. The frozen copy is still available.'
        : p.caseId ? 'The selected recorded case could not be loaded.' : 'The selected visit’s trace could not be loaded.'}
        fetching={selectedQuery.isFetching} onRetry={() => void p.loadLatest()} />}
      {sourceLoading && <p className="playback-message" role="status">Loading saved steps…</p>}
      <div className="play-controls">
        <button className="button" disabled={p.steps.length < 2} onClick={p.togglePlayback}>{p.playing ? <Pause size={16} /> : <Play size={16} />}{p.playing ? 'Pause' : 'Play'}</button>
        <button className="icon-button" title="Previous step" aria-label="Previous recorded step" disabled={!p.index} onClick={() => p.seek(p.index - 1)}><SkipBack size={17} /></button>
        <button className="icon-button" title="Next step" aria-label="Next recorded step" disabled={p.index >= p.steps.length - 1} onClick={() => p.seek(p.index + 1)}><SkipForward size={17} /></button>
        <button className="icon-button" title="Restart playback" aria-label="Restart playback" disabled={!p.steps.length} onClick={() => p.seek(0)}><RotateCcw size={16} /></button>
        <select aria-label="Playback speed" value={p.speed} onChange={e => p.setSpeed(Number(e.target.value))}>{[.5, 1, 2].map(v => <option key={v} value={v}>{v}×</option>)}</select>
      </div>
      <label className="timeline-slider">
        <span><span>{p.steps.length ? `Step ${p.index + 1} of ${p.steps.length}` : 'No steps loaded'}</span>{p.atEnd && <strong>Complete</strong>}</span>
        <input aria-label="Seek recorded timeline" aria-valuetext={`Step ${p.steps.length ? p.index + 1 : 0} of ${p.steps.length}`}
          type="range" min={0} max={Math.max(0, p.steps.length - 1)} value={p.index} disabled={p.steps.length < 2} onChange={e => p.seek(Number(e.target.value))} />
      </label>
      {p.trace && !p.caseId && !sourceFailed && <div className="playback-source">
        <button className="text-button" disabled={selectedQuery.isFetching} onClick={() => void p.loadLatest()}>Reload recorded snapshot</button></div>}
      {p.trace && !p.steps.length && <p className="playback-message">This snapshot contains no saved steps.</p>}
    </> : <>
      <p className="playback-description">Checks for new saved records every two seconds while this tab is visible. Live activity shows when records appear in the trace. Agent processing times are unavailable here.</p>
      {!encounterId ? <p className="playback-message">Select a patient visit to follow its activity.</p>
        : p.live.isError ? <Retry message={p.trace ? 'Live activity could not be refreshed. Showing the last saved trace.' : 'Live activity could not be loaded.'}
          fetching={p.live.isFetching} onRetry={() => void p.live.refetch()} />
        : !p.liveReady ? <p className="playback-message" role="status">Loading saved activity…</p>
        : !p.steps.length ? <p className="playback-message">This visit has no saved activity yet.</p>
        : !p.step && <p className="playback-message">Waiting for new saved activity. Earlier records are listed below.</p>}
      {encounterId && <p className="playback-source">{p.trace?.encounter?.display_name || encounterId}</p>}
    </>}
    {p.step && <CurrentStep step={p.step} steps={p.steps} agents={agents} live={!replay} />}
    <TraceTimeline playback={p} agents={agents} />
  </Panel>;
}

const mapNodes = [...departments, ...software];
const readable = (value: string) => {
  const words = value.replace(/[._]/g, ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
};
function stepTitle(step: TraceStep) {
  const titles: Record<string, string> = {
    'patient.registered': 'Patient registration submitted',
    'visit.started': 'Return visit started',
    'observations.submitted': 'Observations submitted',
    'vitals.assessed': 'Observation assessment saved',
    'registration_recorded': 'Registration recorded',
    'advisory_routed': 'Advisory routed',
  };
  return titles[step.title] || readable(step.title);
}
function actorName(step: TraceStep, agents?: Row[]) {
  const id = workflowAgent(step);
  return id ? (agents?.find(agent => agent.id === id)?.title || readable(id)) : step.actor;
}
function stepDescription(step: TraceStep) {
  const descriptions: Record<string, string> = {
    event: 'The event was saved to the visit trace.',
    completion: 'The worker recorded completion of this event.',
    staff_action: 'A staff action was saved for this visit.',
    staff_decision: 'A staff decision was recorded with its saved outcome.',
    department_history: 'The department recorded an update for this visit.',
    agent_action: 'The agent recorded an action and its outcome.',
    review_request: 'The Coordinator requested a staff review.',
    transport_attempt: 'The outcome of an attempt to reach the synthetic service was saved.',
    processing_history: 'The event’s saved worker history records this outcome.',
  };
  if (step.kind === 'event' && sceneCue(step).staff) return 'A staff member submitted this request. Processing outcomes appear in later saved records.';
  if (step.evidence?.source_table === 'risk_predictions') return step.status === 'available'
    ? 'The Patient Risk Agent saved a current urgency assessment from the recorded observations.'
    : 'The Patient Risk Agent recorded an assessment without an available urgency result.';
  if (step.evidence?.source_table === 'forecast_predictions') return 'This record describes the forecast of future deterioration within the saved time window.';
  return descriptions[step.kind] || 'This entry comes from the saved visit trace.';
}
function CurrentStep({ step, steps, agents, live }: { step: TraceStep; steps: TraceStep[]; agents?: Row[]; live: boolean }) {
  const department = departmentFor(step);
  const cue = sceneCue(step);
  const name = (id: string) => mapNodes.find(node => node.id === id)?.name || readable(id);
  const advisory = softwareDetail('models', step).value;
  const evidence = step.evidence;
  const prediction = step.kind === 'prediction' && ['risk_predictions', 'forecast_predictions'].includes(evidence?.source_table);
  const forecast = prediction && evidence.source_table === 'forecast_predictions';
  const predictionIdField = forecast ? 'forecast_prediction_id' : 'prediction_id';
  const predictionId = prediction ? evidence[predictionIdField] : undefined;
  const review = predictionId ? steps.find(candidate =>
    candidate.kind === 'review_request' && candidate.evidence?.[predictionIdField] === predictionId) : undefined;
  const routing = department === 'coordinator';
  return <section className="current-step" aria-label={live ? 'Latest saved step' : 'Current workflow step'}>
    <div className="current-step-heading" aria-live="polite" aria-atomic="true"><h3>{stepTitle(step)}</h3><Status value={step.status} /></div>
    <p className="step-byline"><span>{actorName(step, agents)}{department && ` · ${name(department)}`}</span>
      <time dateTime={step.occurred_at}>{localTime(step.occurred_at)} MYT</time></p>
    <p>{stepDescription(step)}</p>
    {routing && <div className="step-facts">
      {step.event_type && <p>Saved event <strong>{step.event_type}</strong></p>}
      {cue.route && <p>Recorded route <strong>{name(cue.route[0])} → {name(cue.route[1])}</strong></p>}
      {typeof evidence?.required_action === 'string' && <p>{evidence.required_action}</p>}
      {typeof evidence?.reason === 'string' && <p>{evidence.reason}</p>}
    </div>}
    {prediction && <div className="step-facts">
      {advisory ? <p><strong>{advisory}</strong></p> : <p>{forecast ? 'Forecast score unavailable' : 'Advisory urgency unavailable'}</p>}
      {forecast && !advisory && typeof evidence.horizon_minutes === 'number' && <p>{evidence.horizon_minutes}-minute horizon</p>}
      {evidence.model_version && <p>Saved model <strong>{evidence.model_version}</strong></p>}
      {review && <p>Linked staff review request saved <time dateTime={review.occurred_at}>{localTime(review.occurred_at)} MYT</time>.</p>}
      <p>Advisory only. Staff retain final control.</p>
    </div>}
    <details className="evidence step-evidence">
      <summary>Inspect saved evidence</summary>
      <dl className="source-meta">
        <dt>Record</dt><dd>{step.id}</dd><dt>Event</dt><dd>{step.event_id || '—'}</dd>
        <dt>Correlation</dt><dd>{step.correlation_id || '—'}</dd><dt>Causation</dt><dd>{step.causation_id || '—'}</dd>
      </dl>
      <pre>{JSON.stringify(evidence, null, 2)}</pre>
    </details>
  </section>;
}
function TraceTimeline({ playback: p, agents }: { playback: PlaybackState; agents?: Row[] }) {
  const list = useRef<HTMLOListElement>(null);
  const selected = useRef<HTMLLIElement>(null);
  const replay = p.mode === 'replay';
  const active = p.step?.id;
  useEffect(() => {
    const container = list.current;
    const item = selected.current;
    if (!container || !item) return;
    const outer = container.getBoundingClientRect();
    const inner = item.getBoundingClientRect();
    const delta = inner.top < outer.top ? inner.top - outer.top : Math.max(0, inner.bottom - outer.bottom);
    if (delta) container.scrollTo({ top: container.scrollTop + delta, behavior: p.reduced ? 'instant' : 'smooth' });
  }, [active, p.reduced, replay, p.steps.length]);

  if (!p.steps.length) return null;
  return <section className="workflow-timeline" aria-label={replay ? 'Recorded workflow' : 'Live workflow activity'}>
    <h3>{replay ? 'Recorded workflow' : 'Live workflow activity'}</h3>
    <ol className="trace-list" ref={list} tabIndex={0} aria-label={replay ? 'Recorded steps' : 'Saved activity'}>
      {p.steps.map((step, i) => {
        const current = active === step.id;
        const position = current ? 'current' : replay && i < p.index ? 'passed' : 'upcoming';
        const contents = <>
          <span className="step-number">{i + 1}</span>
          <span className="trace-item-text"><strong>{stepTitle(step)}</strong>
            <small>{actorName(step, agents)} · <time dateTime={step.occurred_at}>{localTime(step.occurred_at)} MYT</time></small>
            {!replay && <small>{p.liveNew.has(step.id) ? 'New this Live session' : 'Earlier saved record'}</small>}
          </span>
          <Status value={step.status} />
        </>;
        return <li key={step.id} ref={current ? selected : undefined} data-position={position}>
          {replay ? <button type="button" aria-current={current ? 'step' : undefined} onClick={() => p.seek(i)}>{contents}</button>
            : <div className="trace-live-item" aria-current={current ? 'step' : undefined}>{contents}</div>}
        </li>;
      })}
    </ol>
  </section>;
}
