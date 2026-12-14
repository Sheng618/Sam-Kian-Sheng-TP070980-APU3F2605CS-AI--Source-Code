export type Row = Record<string, any>;
export type Actor = { username: string; role: string };
export type WorkspaceAccess = (workspace: string) => boolean;
export type WorkflowSummary = { encounter_id: string; domains: Partial<Record<WorkflowDomain, string>> };
export type WorkflowDomain = 'registration' | 'observations' | 'forecasts' | 'labs' | 'scheduling' | 'handovers' | 'pharmacy' | 'insurance';
export type WorkerStatusSnapshot = {
  state: 'unknown' | 'running' | 'stale' | 'stopped';
  profile: 'legacy' | 'spline-v6' | null;
  model_version: string | null;
  threshold: number | null;
  heartbeat_at: string | null;
  last_completed_at: string | null;
  oldest_pending_at: string | null;
  oldest_pending_seconds: number | null;
  lanes?: Partial<Record<'current' | 'background', {
    state: 'idle' | 'starting' | 'running';
    event_id: string | null;
    event_type: string | null;
    started_at: string | null;
    deadline_at: string | null;
  }>>;
};
export type Snapshot = {
  actor: Actor;
  workspaces: string[];
  state: Record<string, Row[]>;
  workflow_summary: WorkflowSummary[];
  worker_status?: WorkerStatusSnapshot | null;
  simulation_enabled?: boolean;
};
export type TraceStep = {
  id: string; occurred_at: string; title: string; actor: string; department: string;
  event_id: string | null; correlation_id: string | null; causation_id: string | null;
  kind: string; status: string; evidence: any;
  event_type?: string | null; source_agent?: string | null;
};
export type Trace = { encounter: Row; steps: TraceStep[]; provenance?: Row };
export const pages = [
  { id: 'hospital', title: 'Hospital overview', short: 'Hospital' },
  { id: 'inbox', title: 'Review inbox', short: 'Review inbox' },
  { id: 'patients', title: 'Patients & registration', short: 'Patients' },
  { id: 'journey', title: 'Patient workflow', short: 'Patient workflow' },
  { id: 'observations', title: 'Observations & alerts', short: 'Observations' },
  { id: 'forecasts', title: 'Future forecasts', short: 'Forecasts' },
  { id: 'labs', title: 'Laboratory', short: 'Laboratory' },
  { id: 'scheduling', title: 'Scheduling', short: 'Scheduling' },
  { id: 'handovers', title: 'Staff handovers', short: 'Handovers' },
  { id: 'pharmacy', title: 'Pharmacy', short: 'Pharmacy' },
  { id: 'insurance', title: 'Insurance', short: 'Insurance' },
  { id: 'activity', title: 'Activity & Audit Log', short: 'Activity log' },
  { id: 'models', title: 'ML process', short: 'ML process' },
] as const;
