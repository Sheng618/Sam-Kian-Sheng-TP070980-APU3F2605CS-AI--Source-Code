import { useEffect, useRef, useState, type FormEvent } from 'react';
import { request, decode, localTime } from './api';
import { Evidence, Field, Panel, Status } from './UI';
import { forecastScore, forecastStatus } from './forecastPresentation';
import type { Actor, Row } from './types';
import './LiveSimulation.css';

export type SimulationRun = {
  run_id: string; patient_id: string; encounter_id: string; age_years?: number;
  destination: 'low' | 'medium' | 'high' | 'critical'; pattern: 'gradual' | 'sudden';
  speed: 1 | 10; seed: number | string; generator_version: string; anchor_at: string;
  status: string; current_tick: number; duration_seconds: number; error?: string | null;
};
export type SimulationSample = {
  tick: number; clinical_at: string; snapshot: Row; result: Row;
  reference_label: string | null; batch_event_id?: string | null;
};
type RunList = { runs: SimulationRun[]; active_run_id: string | null };
type RunDetail = {
  run: SimulationRun; samples: SimulationSample[]; next_cursor: number;
  forecast: Row | null; warnings: Row[]; processing: { pending: number; failed: number };
  endpoint: { tick: number; clinical_at: string } | null;
};
type Props = {
  actor: Actor;
  onEncounter?: (encounterId: string) => void;
  onCreatedEncounter?: (encounterId: string) => Promise<void>;
  selectedRunId?: string;
  onReview?: () => void;
};
const terminal = new Set(['stopped', 'completed']);
const NUMBERS = [
  ['heart_rate_bpm', 'Heart rate', 'beats/min', '#6da493'],
  ['spo2_pct', 'SpO₂', '%', '#6f9fbc'],
  ['respiratory_rate_bpm', 'Respiratory rate', 'breaths/min', '#a18c52'],
  ['systolic_bp_mmhg', 'Systolic BP', 'mmHg', '#9b83ad'],
  ['temperature_c', 'Temperature', '°C', '#bc8b76'],
] as const;

function elapsed(seconds: number): string {
  const value = Math.max(0, Math.floor(seconds));
  return `${Math.floor(value / 60)}m ${String(value % 60).padStart(2, '0')}s`;
}
function label(value: unknown): string { return String(value ?? 'Unavailable').replaceAll('_', ' '); }
function clinicalForecastTime(forecast: Row): string | undefined {
  const evidence = decode(forecast.evidence) || {};
  return forecast.clinical_as_of || forecast.clinical_prediction_as_of || evidence.clinical_as_of || evidence.clinical_prediction_as_of;
}
function warningTick(warning: Row, run: SimulationRun): number | null {
  if (typeof warning.tick === 'number') return warning.tick;
  const at = warning.clinical_at || warning.clinical_as_of;
  const value = (Date.parse(at) - Date.parse(run.anchor_at)) / 1000;
  return Number.isFinite(value) ? value : null;
}

function Trend({ samples, field, color, name }: { samples: SimulationSample[]; field: string; color: string; name: string }) {
  const points = samples.filter(sample => typeof sample.snapshot[field] === 'number');
  if (points.length < 2) return <div className="simulation-trend-empty">Waiting for trend</div>;
  const values = points.map(sample => sample.snapshot[field] as number);
  const low = Math.min(...values), high = Math.max(...values);
  const start = points[0].tick, span = Math.max(1, points.at(-1)!.tick - start);
  const stride = Math.max(1, Math.floor(points.length / 180));
  const shown = points.filter((_, index) => index % stride === 0 || index === points.length - 1);
  const coordinates = shown.map(point => `${2 + (point.tick - start) / span * 196},${high === low ? 24 : 40 - (point.snapshot[field] - low) / (high - low) * 34}`).join(' ');
  return <svg className="simulation-trend" viewBox="0 0 200 46" role="img" aria-label={`${name} trend, ${elapsed(span)}`}>
    <title>{name}: {low} to {high} over {elapsed(span)}</title>
    <line x1="0" y1="44" x2="200" y2="44" stroke="currentColor" opacity=".12" />
    <polyline points={coordinates} fill="none" stroke={color} strokeWidth="2" vectorEffect="non-scaling-stroke" />
  </svg>;
}

function waveValue(kind: number, time: number, heartRate: number, respiratoryRate: number): number {
  const phase = (time * (kind === 2 ? respiratoryRate : heartRate) / 60) % 1;
  if (kind === 2) return Math.sin(phase * Math.PI * 2) * .72;
  if (kind === 1) return Math.pow(Math.max(0, Math.sin(phase * Math.PI)), 3) * 1.1 - .35;
  const bump = (center: number, width: number, height: number) => height * Math.exp(-(((phase - center) / width) ** 2));
  return bump(.18, .035, .12) - bump(.38, .014, .2) + bump(.4, .008, 1.2) - bump(.43, .017, .35) + bump(.64, .07, .23);
}

/** These display-only traces never become observations or model inputs. */
function Waveforms({ sample, running }: { sample: SimulationSample | undefined; running: boolean }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const state = useRef({ sample, running });
  state.current = { sample, running };
  useEffect(() => {
    const element = canvas.current;
    if (!element) return;
    const context = element.getContext('2d');
    if (!context) return;
    const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    let frame = 0, previous = 0, clock = 8, remainder = 0;
    const initial = state.current.sample?.snapshot;
    const traces = [0, 1, 2].map(kind => Array.from({ length: 1000 }, (_, index) => waveValue(kind, index / 125, Number(initial?.heart_rate_bpm) || 80, Number(initial?.respiratory_rate_bpm) || 16)));
    const draw = (now: number) => {
      const { sample: current, running: playing } = state.current;
      const delta = previous ? Math.min(.1, (now - previous) / 1000) : 0;
      previous = now;
      if (playing && current && !reduced) {
        remainder += delta * 125;
        const count = Math.floor(remainder);
        remainder -= count;
        for (let index = 0; index < count; index++) {
          clock += 1 / 125;
          traces.forEach((trace, kind) => { trace.push(waveValue(kind, clock, Number(current.snapshot.heart_rate_bpm) || 80, Number(current.snapshot.respiratory_rate_bpm) || 16)); trace.shift(); });
        }
      }
      context.fillStyle = '#17363c'; context.fillRect(0, 0, 1000, 222);
      context.strokeStyle = '#42625f'; context.lineWidth = .5;
      for (let x = 0; x < 1000; x += 25) { context.beginPath(); context.moveTo(x, 0); context.lineTo(x, 222); context.stroke(); }
      for (let y = 0; y < 222; y += 18.5) { context.beginPath(); context.moveTo(0, y); context.lineTo(1000, y); context.stroke(); }
      if (current) traces.forEach((trace, kind) => {
        context.strokeStyle = ['#a4d4b0', '#9cc9db', '#d9c38c'][kind]; context.lineWidth = 1.7;
        context.beginPath(); trace.forEach((value, index) => { const y = 39 + kind * 74 - value * 27; if (index === 0) context.moveTo(index, y); else context.lineTo(index, y); }); context.stroke();
      });
      frame = window.requestAnimationFrame(draw);
    };
    frame = window.requestAnimationFrame(draw);
    return () => window.cancelAnimationFrame(frame);
  }, []);
  return <div className="simulation-waveforms"><div className="simulation-wave-labels"><span>ECG</span><span>Pulse</span><span>Respiration</span></div><canvas ref={canvas} width="1000" height="222" role="img" aria-label="Illustrative ECG, pulse and respiratory waveforms" /><p>Illustrative waveforms · 8-second window at 1× · numeric readings drive the models</p></div>;
}

export function LiveSimulation({ actor, onEncounter, onCreatedEncounter, selectedRunId, onReview }: Props) {
  const canControl = actor.role === 'admin' || actor.role === 'nurse';
  const [runs, setRuns] = useState<SimulationRun[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [localRunId, setSelected] = useState('');
  const selected = selectedRunId ?? localRunId;
  const selectedRef = useRef(selected); selectedRef.current = selected;
  const [detail, setDetail] = useState<RunDetail | null>(null);
  const [samples, setSamples] = useState<SimulationSample[]>([]);
  const [destination, setDestination] = useState<SimulationRun['destination']>('high');
  const [pattern, setPattern] = useState<SimulationRun['pattern']>('gradual');
  const [speed, setSpeed] = useState<1 | 10>(10);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [listError, setListError] = useState('');
  const [pollError, setPollError] = useState('');
  const mounted = useRef(true);
  const onEncounterRef = useRef(onEncounter); onEncounterRef.current = onEncounter;

  async function refreshRuns(preferred?: string) {
    const runId = selectedRunId === undefined ? undefined : preferred ?? selectedRunId;
    const result = await request<RunList>(runId ? `/simulation/runs?selected=${encodeURIComponent(runId)}` : '/simulation/runs');
    if (!mounted.current) return;
    setRuns(result.runs); setActiveId(result.active_run_id);
    setSelected(current => preferred || current || result.active_run_id || result.runs[0]?.run_id || '');
  }
  useEffect(() => {
    mounted.current = true;
    let alive = true, timer: number;
    const load = async () => {
      try {
        const result = await request<RunList>(selectedRunId ? `/simulation/runs?selected=${encodeURIComponent(selectedRunId)}` : '/simulation/runs');
        if (!alive) return;
        setRuns(result.runs); setActiveId(result.active_run_id);
        setSelected(current => current || result.active_run_id || result.runs[0]?.run_id || '');
        setListError(''); setLoading(false);
      }
      catch (cause) { if (alive) { setListError((cause as Error).message); setLoading(false); } }
      if (alive) timer = window.setTimeout(load, 5000);
    };
    void load();
    return () => { alive = false; mounted.current = false; window.clearTimeout(timer); };
  }, [selectedRunId]);

  useEffect(() => {
    setDetail(null); setSamples([]); setPollError('');
    if (!selected) return;
    let alive = true, timer: number, cursor: number | undefined;
    const load = async () => {
      try {
        const result = await request<RunDetail>(`/simulation/runs/${encodeURIComponent(selected)}?limit=600${cursor == null ? '' : `&after=${cursor}`}`);
        if (!alive) return;
        if (result.samples.length > 0) cursor = result.next_cursor;
        setDetail(result); setPollError('');
        setSamples(previous => {
          const merged = new Map(previous.map(sample => [sample.tick, sample]));
          result.samples.forEach(sample => merged.set(sample.tick, sample));
          return [...merged.values()].sort((a, b) => a.tick - b.tick).slice(-600);
        });
        setRuns(previous => previous.map(run => run.run_id === result.run.run_id ? result.run : run));
        if (selectedRunId === undefined) onEncounterRef.current?.(result.run.encounter_id);
      } catch (cause) { if (alive) setPollError((cause as Error).message); }
      if (alive) timer = window.setTimeout(load, 1000);
    };
    void load();
    return () => { alive = false; window.clearTimeout(timer); };
  }, [selected, selectedRunId]);

  async function mutate(operation: () => Promise<void>) {
    if (busyRef.current) return;
    busyRef.current = true; setBusy(true); setError('');
    try { await operation(); }
    catch (cause) { if (mounted.current) setError((cause as Error).message); }
    finally { busyRef.current = false; if (mounted.current) setBusy(false); }
  }
  function start(event?: FormEvent, replay = false) {
    event?.preventDefault();
    void mutate(async () => {
      const selectedDestination = replay && detail ? detail.run.destination : destination;
      const selectedPattern = ['low', 'medium'].includes(selectedDestination) ? 'gradual' : replay && detail ? detail.run.pattern : pattern;
      const result = await request<{ run_id: string; encounter_id: string }>('/simulation/runs', { destination: selectedDestination, pattern: selectedPattern, speed, ...(replay && selected ? { replay_run_id: selected } : {}) });
      if (mounted.current && onCreatedEncounter) await onCreatedEncounter(result.encounter_id);
      await refreshRuns(selectedRunId === undefined ? result.run_id : undefined);
    });
  }
  function control(action: 'pause' | 'resume' | 'stop') {
    const controlledRun = selected;
    void mutate(async () => {
      await request(`/simulation/runs/${encodeURIComponent(controlledRun)}/control`, { action });
      await refreshRuns();
      const result = await request<RunDetail>(`/simulation/runs/${encodeURIComponent(controlledRun)}?after=${detail?.next_cursor ?? -1}&limit=600`);
      if (mounted.current && selectedRef.current === controlledRun) setDetail(result);
    });
  }
  const run = detail?.run.run_id === selected ? detail.run : undefined;
  const latest = samples.at(-1);
  const pending = detail?.processing.pending || 0, failed = detail?.processing.failed || 0;
  const running = run?.status === 'running' && (run.speed === 1 || !pending) && !failed && !pollError;
  const active = runs.find(item => item.run_id === activeId);
  const hasActive = !!active && !terminal.has(active.status);
  const forecast = detail?.forecast;
  const clinicalAsOf = forecast && clinicalForecastTime(forecast);
  const forecastAge = latest && clinicalAsOf ? (Date.parse(latest.clinical_at) - Date.parse(clinicalAsOf)) / 1000 : null;
  const endpoint = detail?.endpoint;
  const earlyWarnings = run && endpoint ? (detail?.warnings || []).filter(warning => !('outcome' in warning) || warning.outcome === 'detected').map(warning => warningTick(warning, run)).filter((tick): tick is number => tick != null && tick < endpoint.tick && endpoint.tick - tick <= 1800) : [];
  const lead = endpoint && earlyWarnings.length ? endpoint.tick - Math.min(...earlyWarnings) : null;

  return <div className="staff-stack live-simulation" data-fsv-run={run?.run_id}
    data-fsv-visit={run?.encounter_id} data-fsv-patient={run?.patient_id}>
    <Panel title="Live simulation">
      <p className="muted">Synthetic bedside-monitor demonstration. Forecasts are advisory and cannot anticipate every sudden event.</p>
      {canControl ? <form onSubmit={event => start(event)} className="simulation-setup">
        <fieldset disabled={busy || hasActive}><div className="grid-3">
          <Field label="Destination severity"><select value={destination} onChange={event => { const value = event.target.value as SimulationRun['destination']; setDestination(value); if (['low', 'medium'].includes(value)) setPattern('gradual'); }}>{['low', 'medium', 'high', 'critical'].map(value => <option key={value} value={value}>{value[0].toUpperCase() + value.slice(1)}</option>)}</select></Field>
          <Field label="Change pattern"><select value={pattern} disabled={['low', 'medium'].includes(destination)} onChange={event => setPattern(event.target.value as SimulationRun['pattern'])}><option value="gradual">Gradual change</option><option value="sudden">Sudden change</option></select></Field>
          <Field label="Playback speed"><select value={speed} onChange={event => setSpeed(Number(event.target.value) as 1 | 10)}><option value={1}>1× · real time</option><option value={10}>10× · accelerated</option></select></Field>
        </div></fieldset>
        <div className="staff-actions"><button className="button" type="submit" disabled={busy || hasActive}>{busy ? 'Saving…' : 'New random run'}</button>{run && <button className="button secondary" type="button" disabled={busy || hasActive} onClick={() => start(undefined, true)}>Replay same seed</button>}</div>
        {hasActive && <p className="small muted">Stop the active run before starting another.</p>}
      </form> : <p className="small muted">Nurse or administrator controls are required to start or change a run.</p>}
      {error && <div className="error" role="alert">{error}</div>}
      {listError && <div className="error" role="alert">Run history could not be refreshed. {listError}</div>}
      {loading ? <p role="status">Loading simulation runs…</p> : runs.length > 0 ? <Field label="Run history"><select value={selected} onChange={event => {
        const id = event.target.value;
        if (selectedRunId === undefined) setSelected(id);
        else { const visit = runs.find(item => item.run_id === id); if (visit) onEncounter?.(visit.encounter_id); }
      }}>{!runs.some(item => item.run_id === selected) && <option value={selected} disabled>Select a run</option>}{runs.map(item => <option value={item.run_id} key={item.run_id}>{label(item.destination)} · {label(item.pattern)} · {label(item.status)} · {localTime(item.anchor_at)}</option>)}</select></Field> : <p className="empty">No simulation runs yet.</p>}
    </Panel>
    {pollError && <div className="error" role="alert">Live updates unavailable. {pollError} Last received readings remain displayed.</div>}
    {selected && !detail && !pollError && <p role="status">Opening the selected run…</p>}
    {run && detail && <>
      <Panel className="simulation-monitor">
        <div className="simulation-monitor-head"><div><h2>{run.patient_id}</h2><span className="small muted">{run.encounter_id}{run.age_years != null && ` · Age ${run.age_years} years`}</span></div><div className="simulation-clock"><span>Simulation clock · {run.speed}×</span><strong>{elapsed(run.current_tick)}</strong><small>{latest ? localTime(latest.clinical_at) : localTime(run.anchor_at)}</small></div><Status value={run.status} /></div>
        <div className="staff-actions simulation-run-actions">{canControl && !terminal.has(run.status) && <><button className="button secondary" type="button" disabled={busy || (run.status === 'failed' && failed > 0) || !['running', 'paused', 'processing', 'failed'].includes(run.status)} onClick={() => control(['paused', 'failed'].includes(run.status) ? 'resume' : 'pause')}>{['paused', 'failed'].includes(run.status) ? 'Resume run' : 'Pause run'}</button><button className="button secondary" type="button" disabled={busy} onClick={() => control('stop')}>Stop run</button></>}{onReview && <button className="button secondary" type="button" onClick={onReview}>Review saved alerts</button>}</div>
        {pending > 0 && <div className="notice" role="status">Processing {pending} workflow {pending === 1 ? 'task' : 'tasks'} · {run.speed === 1 ? 'monitor continues' : 'simulation clock held'}</div>}
        {(failed > 0 || run.error) && <div className="error" role="alert">{run.error || `${failed} workflow task${failed === 1 ? '' : 's'} failed. The simulation is held for recovery.`}</div>}
        {run.status === 'failed' && failed > 0 && <p className="small muted">An administrator must retry the failed tasks before this run can resume. Stop the run to start another.</p>}
        <div className="simulation-numbers">{NUMBERS.map(([field, name, unit, color]) => <div className="simulation-number" key={field}><span>{name}</span><div><strong>{typeof latest?.snapshot[field] === 'number' ? field === 'temperature_c' ? latest.snapshot[field].toFixed(1) : latest.snapshot[field] : '—'}</strong><small>{unit}</small></div><Trend samples={samples} field={field} color={color} name={name} /></div>)}</div>
        <div className="simulation-reading-meta"><span>Consciousness <strong>{label(latest?.snapshot.consciousness)}</strong></span><span>Supplemental oxygen <strong>{latest?.snapshot.supplemental_oxygen == null ? 'Unavailable' : latest.snapshot.supplemental_oxygen ? 'Yes' : 'No'}</strong></span><span>Trends: latest {samples.length > 1 ? elapsed(samples.at(-1)!.tick - samples[0].tick) : 'readings'}</span></div>
        <Waveforms sample={latest} running={running} />
        <div className="simulation-assessments"><div><h3>Current model urgency</h3><Status value={latest?.result.urgency_label ?? latest?.result.prediction_status} /></div><div><h3>Current reference urgency</h3><Status value={latest?.reference_label} /></div><div><h3>Future High/Critical within 30 minutes</h3>{endpoint ? <p>First event observed · forecast no longer applicable</p> : forecast ? <><strong className="simulation-forecast-value">{forecast.prediction_status === 'ready' ? forecastScore(forecast.probability) : forecastStatus(forecast.prediction_status)}</strong>{forecast.prediction_status === 'ready' && <p>Review threshold {forecastScore(forecast.threshold)}{forecastAge != null && forecastAge >= 0 ? ` · ${elapsed(forecastAge)} old in simulation` : ''}</p>}</> : <p>Awaiting the first saved forecast</p>}</div></div>
      </Panel>
      <Panel title="Warning and event timeline">
        {endpoint && <div className={lead == null ? 'notice simulation-outcome' : 'notice simulation-outcome simulation-outcome-detected'}><strong>{lead == null ? 'No early warning recorded' : `Early warning recorded ${elapsed(lead)} before the event`}</strong><span>First reference High/Critical at {elapsed(endpoint.tick)} · {localTime(endpoint.clinical_at)}</span></div>}
        {!detail.warnings.length && !endpoint && <p className="empty">No forecast warnings or High/Critical event recorded yet.</p>}
        {detail.warnings.length > 0 && <ol className="simulation-timeline">{detail.warnings.map((warning, index) => { const tick = warningTick(warning, run); return <li key={warning.warning_id || warning.forecast_prediction_id || `${tick}-${index}`}><span className="simulation-timeline-dot" /><div><strong data-fsv-evidence="monitor-warning" data-fsv-prediction={warning.forecast_prediction_id}>Forecast review warning</strong><p>{tick == null ? 'Simulation time unavailable' : elapsed(tick)}{typeof warning.probability === 'number' ? ` · ${forecastScore(warning.probability)}` : ''}{typeof warning.threshold === 'number' ? ` at ${forecastScore(warning.threshold)} threshold` : ''}</p>{warning.outcome && <Status value={warning.outcome === 'pending' ? 'awaiting_outcome' : warning.outcome} />}</div></li>; })}</ol>}
        {!endpoint && terminal.has(run.status) && <p className="muted">No reference High/Critical event was observed during this run.</p>}
        <Evidence title={endpoint ? 'Run and historical forecast evidence' : 'Run and forecast evidence'} value={{ run, endpoint, ...(endpoint ? { historical_forecast: forecast } : { forecast }), warnings: detail.warnings, latest_sample: latest, processing: detail.processing }} />
      </Panel>
    </>}
  </div>;
}
