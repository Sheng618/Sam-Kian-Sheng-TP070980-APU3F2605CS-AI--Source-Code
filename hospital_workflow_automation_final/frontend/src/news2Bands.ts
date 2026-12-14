import definition from './news2Scale1.v1.json';

type Band = { points: number } & (
  { value: boolean | string; text: string } |
  { min?: number; max?: number }
);
type Field = {
  key: string; label: string; unit: string; digits?: number;
  minimum?: number; maximum?: number; bands: Band[];
};

export const NEWS2_VERSION = definition.version;

function bandText(band: Band, field: Field) {
  if ('value' in band) return band.text;
  const low = band.min?.toFixed(field.digits);
  const high = band.max?.toFixed(field.digits);
  const range = low === undefined ? `≤${high}` : high === undefined ? `≥${low}` : `${low}–${high}`;
  return field.unit === '%' ? `${range}%` : `${range} ${field.unit}`;
}

export const NEWS2_FIELDS = definition.fields.map((field: Field) => ({
  ...field,
  bands: field.bands.map(band => ({ ...band, text: bandText(band, field) })),
}));

/** Explain a saved component only when its original reading can be matched to this version. */
export function matchedBand(key: string, value: unknown) {
  const field = NEWS2_FIELDS.find(item => item.key === key);
  if (!field) return undefined;
  if (field.digits !== undefined && (typeof value !== 'number' ||
    !Number.isInteger(value * 10 ** field.digits) ||
    value < (field.minimum ?? -Infinity) || value > (field.maximum ?? Infinity))) return undefined;
  return field.bands.find(band => {
    if ('value' in band) return band.value === value;
    return typeof value === 'number' && (band.min === undefined || value >= band.min) &&
      (band.max === undefined || value <= band.max);
  });
}
