import { decode } from './api';

type Row = Record<string, any>;

const READINGS = new Map([
  ['respiratory_rate_bpm', { label: 'Respiratory rate', unit: 'breaths/min' }],
  ['spo2_pct', { label: 'Oxygen saturation', unit: '%' }],
  ['systolic_bp_mmhg', { label: 'Systolic blood pressure', unit: 'mmHg' }],
  ['heart_rate_bpm', { label: 'Heart rate', unit: 'beats/min' }],
  ['temperature_c', { label: 'Temperature', unit: '°C' }],
  ['consciousness', { label: 'Consciousness', unit: '' }],
  ['supplemental_oxygen', { label: 'Supplemental oxygen', unit: '' }],
]);
export const READING_ORDER = [...READINGS.keys()];
const CONSCIOUSNESS = new Map([
  ['alert', 'Alert'], ['new_confusion', 'New confusion'], ['voice', 'Responds to voice'],
  ['pain', 'Responds to pain'], ['unresponsive', 'Unresponsive'],
]);
const CONTEXT_FIELDS = new Map([
  ['age_years', 'Age'], ['pregnancy_status', 'Pregnancy status'],
  ['spo2_scale', 'Oxygen saturation scale'], ['prediction_time', 'Assessment time'],
  ['snapshot', 'Submitted assessment'], ['observation_meta', 'Reading details'],
  ['synthetic', 'Simulation data'],
]);
export const ISSUE_TEXT = new Map([
  ['measurement_invalid', 'was marked invalid'], ['invalid_measurement_status', 'had an invalid measurement status'],
  ['invalid_type_precision_or_bound', 'had an invalid value, precision or range'],
  ['missing', 'was missing'], ['measurement_missing', 'was marked missing'],
  ['unknown_context', 'was unknown'], ['stale', 'was too old for this assessment'],
  ['not_available_at_prediction', 'was unavailable when the assessment ran'],
  ['outside_pilot_population', 'was outside the supported range for the simulation'],
  ['unsupported_population_or_scale', 'was outside the supported settings for the simulation'],
  ['synthetic_only', 'was required for this assessment'],
  ['missing_observation_metadata', 'had incomplete recording details'],
  ['invalid_observation_timestamp', 'had an invalid recording time'],
  ['available_before_observed', 'had inconsistent recording times'],
]);
export const URGENCIES = new Map([['low', 'Low'], ['medium', 'Medium'], ['high', 'High'], ['critical', 'Critical']]);

export function fieldLabel(kind: string) {
  return READINGS.get(kind)?.label ?? CONTEXT_FIELDS.get(kind) ?? 'Other reading';
}

export function readingValue(row: Row): unknown {
  return row.value ?? decode(row.value_json);
}

export function readingIssue(row: Row) {
  if (row.status === 'invalid') return 'Invalid';
  if (row.status === 'missing' || readingValue(row) == null) return 'Missing';
  return '';
}

export function formattedReading(row: Row) {
  const value = readingValue(row);
  if (row.status === 'missing' || value == null) return '—';
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (typeof value === 'number') {
    const unit = READINGS.get(row.kind)?.unit ?? row.unit;
    return unit === '%' ? `${value}%` : [value, unit].filter(part => part != null && part !== '').join(' ');
  }
  if (typeof value === 'string') return CONSCIOUSNESS.get(value) ?? value;
  return 'See record details';
}
