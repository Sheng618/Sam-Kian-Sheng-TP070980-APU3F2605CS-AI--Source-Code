import type { TraceStep } from './types';

export function uniqueSteps(steps: TraceStep[]): TraceStep[] {
  const seen = new Set<string>();
  return steps.filter(step => { if (seen.has(step.id)) return false; seen.add(step.id); return true; });
}
/** Observing a saved trace is read-only; IDs are scoped to one live encounter. */
export class LiveTracker {
  private seen = new Set<string>();
  private encounter = '';
  observe(encounter: string, steps: TraceStep[]): TraceStep[] {
    if (encounter !== this.encounter) {
      this.encounter = encounter;
      this.seen = new Set(steps.map(s => s.id));
      return [];
    }
    const fresh = uniqueSteps(steps).filter(s => !this.seen.has(s.id));
    steps.forEach(s => this.seen.add(s.id));
    return fresh;
  }
}
export function freezeTrace<T>(trace: T): T { return structuredClone(trace); }
export function seekStep(index: number, length: number): number { return Math.max(0, Math.min(index, Math.max(0, length - 1))); }
