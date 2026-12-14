import { useEffect, useState } from 'react';
import type { Row } from './types';

const STATUS: Record<string, string> = {
  ready: 'Forecast available',
  insufficient_history: 'More observation history needed',
  insufficient_data: 'Readings need review',
  invalid_input: 'Invalid readings',
  out_of_scope: 'Outside simulation scope',
  not_at_risk: 'First-event forecast not applicable',
  error: 'Forecast unavailable',
};
const THRESHOLD = new Intl.NumberFormat('en-MY', { style: 'percent', maximumFractionDigits: 1 });

export function forecastStatus(status: string): string {
  return STATUS[status] || status;
}

export function forecastScore(probability: number | null | undefined): string {
  return probability == null ? 'Unavailable' : `${(probability * 100).toFixed(1)}%`;
}

export function forecastThreshold(threshold: number): string {
  return THRESHOLD.format(threshold);
}

export function forecastWindowEnd(
  asOf: string | null | undefined,
  horizonMinutes: number | null | undefined,
): Date | null {
  if (!asOf || horizonMinutes == null || horizonMinutes <= 0) return null;
  const end = new Date(Date.parse(asOf) + horizonMinutes * 60_000);
  return Number.isFinite(end.getTime()) ? end : null;
}

/** A simulation without a saved clock cannot use the browser clock. */
export function forecastSimulationTime(
  encounters: Row[],
  source: Row,
): string | null | undefined {
  const encounter = encounters.find(row =>
    row.encounter_id === source.encounter_id && row.patient_id === source.patient_id,
  );
  if (!encounter?.is_simulation) return undefined;
  return encounter?.simulation_clinical_at ?? null;
}

export function useForecastWindowEnded(
  end: Date | null,
  simulationTime?: string | null,
): boolean | null {
  const deadline = end?.getTime();
  const [, refresh] = useState(0);
  useEffect(() => {
    if (simulationTime !== undefined || deadline == null || deadline <= Date.now()) return;
    const timer = window.setTimeout(() => refresh(value => value + 1), deadline - Date.now());
    return () => window.clearTimeout(timer);
  }, [deadline, simulationTime]);
  if (deadline == null) return false;
  const now = simulationTime === undefined ? Date.now() : Date.parse(simulationTime ?? '');
  return Number.isFinite(now) ? now >= deadline : null;
}
