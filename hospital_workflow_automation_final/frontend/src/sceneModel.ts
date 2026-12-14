import type { TraceStep } from './types';

export const departments = [
  { id: 'patients', name: 'Registration', color: '#c7e4d8', x: -9, z: 7, w: 7.2, d: 6 },
  { id: 'observations', name: 'Observation ward', color: '#bcdce3', x: -9, z: -7, w: 7.2, d: 6.4 },
  { id: 'labs', name: 'Laboratory', color: '#e5d7ed', x: 0, z: -7, w: 7.2, d: 6.4 },
  { id: 'pharmacy', name: 'Pharmacy', color: '#d9e8c0', x: 9, z: -7, w: 7.2, d: 6.4 },
  { id: 'scheduling', name: 'Review rooms', color: '#efd6bb', x: 0, z: 7, w: 7.2, d: 6 },
  { id: 'insurance', name: 'Insurance', color: '#e6d1d4', x: 9, z: 7, w: 7.2, d: 6 },
  { id: 'handovers', name: 'Nurses’ station', color: '#ebdbac', x: 0, z: 0, w: 6.8, d: 4.4 },
];
export const software = [
  { id: 'coordinator', name: 'Coordinator', detail: 'Routing rules', target: 'activity', x: 18, z: -5, color: '#477b81' },
  { id: 'models', name: 'ML advisory', detail: 'Staff retain final control', target: 'models', x: 18, z: 4, color: '#9f8bb9' },
];
export type Point = [number, number, number];
export const anchors: Record<string, Point> = Object.fromEntries([
  ...departments.map(room => [room.id, [room.x, 1.8, room.z]]),
  ...software.map(node => [node.id, [node.x, 2.5, node.z]]),
]);
const aliases: Record<string, string> = {
  registration: 'patients', patient: 'patients', patients: 'patients', vitals: 'observations',
  vitals_monitoring: 'observations', observations: 'observations', patient_risk: 'models',
  risk: 'models', ml: 'models', models: 'models', forecast: 'models', coordinator: 'coordinator',
  lab: 'labs', laboratory: 'labs', lab_results: 'labs', labs: 'labs', scheduler: 'scheduling',
  scheduling: 'scheduling', handover: 'handovers', handovers: 'handovers', pharmacy: 'pharmacy', insurance: 'insurance',
};
export function departmentFor(step?: TraceStep): string {
  if (!step) return '';
  // An explicit unknown department must not be silently assigned to a familiar actor.
  return aliases[step.department] || (!step.department ? aliases[step.actor] : '') || '';
}
const agentEvents = new Set(['vitals.assessed', 'risk.assessed', 'forecast.requested', 'forecast.assessed', 'lab.released', 'lab.failed', 'lab.evaluated']);
export function workflowAgent(step?: TraceStep): string | undefined {
  if (step && (['agent_action', 'prediction', 'review_request'].includes(step.kind) ||
    (step.kind === 'event' && agentEvents.has(step.event_type || '')))) return step.actor;
}
const automated = new Set(['coordinator', 'patient_risk', 'vitals_monitoring', 'synthetic_monitor', 'lab_results', 'scheduler', 'pharmacy', 'insurance', 'worker']);
export function sceneCue(step?: TraceStep) {
  const department = departmentFor(step);
  if (!step || !anchors[department]) return { department: '', staff: false, route: undefined };
  const staff = !automated.has(step.actor) && (
    ['staff_action', 'staff_decision', 'department_history'].includes(step.kind) ||
    (step.kind === 'event' && ['patient.registered', 'visit.started', 'observations.submitted', 'lab.requested', 'schedule.requested', 'pharmacy.requested', 'insurance.requested'].includes(step.event_type || ''))
  ) && departments.some(room => room.id === department);
  let route: [string, string] | undefined;
  // Only receiving agent actions establish an information transfer; predictions and
  // completion records are not additional journeys or measured processing activity.
  if (step.kind === 'agent_action') {
    if (department === 'coordinator' && ['patient.registered', 'visit.started'].includes(step.event_type || '')) route = ['patients', 'coordinator'];
    if (department === 'coordinator' && ['risk.assessed', 'forecast.assessed'].includes(step.event_type || '')) route = ['models', 'coordinator'];
    if (department === 'coordinator' && step.event_type === 'lab.evaluated' && step.evidence?.action === 'lab_routing_evaluated') route = ['labs', 'coordinator'];
    if (department === 'models' && step.event_type === 'vitals.assessed') route = ['observations', 'models'];
  }
  if (step.kind === 'review_request' && department === 'coordinator') {
    route = ['coordinator', step.evidence?.lab_review_kind === 'recollection' ? 'handovers' : 'observations'];
  }
  return { department, staff, route };
}
export function softwareDetail(id: string, step?: TraceStep): { title: string; status: string; value?: string } {
  if (!step || departmentFor(step) !== id) return { title: 'No selected step for this component', status: 'Idle' };
  const result = { title: step.title, status: step.status, value: undefined as string | undefined };
  const evidence = step.evidence;
  if (id === 'models' && step.kind === 'prediction' && evidence) {
    if (evidence.source_table === 'risk_predictions' && step.status === 'available' && typeof evidence.urgency === 'string') result.value = `Advisory urgency: ${evidence.urgency}`;
    if (evidence.source_table === 'forecast_predictions' && evidence.prediction_status === 'ready' && typeof evidence.probability === 'number' && Number.isFinite(evidence.probability) && evidence.probability >= 0 && evidence.probability <= 1) {
      result.value = `Synthetic forecast: ${(evidence.probability * 100).toFixed(1)}%${typeof evidence.horizon_minutes === 'number' ? ` within ${evidence.horizon_minutes} min` : ''}`;
    }
  }
  return result;
}

export type LabelBox = { x: number; y: number; width: number; height: number };
/** Greedy bounded placement, prioritizing the station; hidden labels retain the 2D navigation alternative. */
export function placeLabel(desired: LabelBox, placed: LabelBox[], width: number, height: number): LabelBox | undefined {
  const padding = 8, top = padding, bottom = height - padding;
  if (desired.width > width - padding * 2 || desired.height > bottom - top) return;
  const x = Math.max(padding + desired.width / 2, Math.min(width - padding - desired.width / 2, desired.x));
  const y = Math.max(top + desired.height / 2, Math.min(bottom - desired.height / 2, desired.y));
  const candidates: LabelBox[] = [];
  for (let row = 0; row < Math.ceil(height / (desired.height + 8)); row++) {
    for (const direction of row ? [-1, 1] : [0]) {
      for (const shift of [0, -1, 1, -2, 2]) {
        const candidate = { ...desired, x: x + shift * (desired.width + 8), y: y + row * direction * (desired.height + 8) };
        if (candidate.x - candidate.width / 2 < padding || candidate.x + candidate.width / 2 > width - padding || candidate.y - candidate.height / 2 < top || candidate.y + candidate.height / 2 > bottom) continue;
        if (!placed.some(box => Math.abs(candidate.x - box.x) < (candidate.width + box.width) / 2 + 8 && Math.abs(candidate.y - box.y) < (candidate.height + box.height) / 2 + 8)) candidates.push(candidate);
      }
    }
    if (candidates.length) break;
  }
  return candidates.sort((a, b) => Math.hypot(a.x - desired.x, a.y - desired.y) - Math.hypot(b.x - desired.x, b.y - desired.y))[0];
}
