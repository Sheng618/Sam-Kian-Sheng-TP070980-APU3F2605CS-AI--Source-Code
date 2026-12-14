import { useState } from 'react';
import { matchedBand, NEWS2_FIELDS, NEWS2_VERSION } from './news2Bands';
import { formattedReading, ISSUE_TEXT, readingValue, URGENCIES } from './observationReadings';
import './news2-breakdown.css';

type Row = Record<string, any>;

const QUEUE_RULES = [
  ['low', 'Total 0–4, with every reading below 3 points'],
  ['medium', 'Total 3–4, with a reading scoring 3 points'],
  ['high', 'Total 5–6'],
  ['critical', 'Total 7 or above'],
] as const;

export function AdvisoryExplanation({ model, reference, advisory }: { model?: string; reference?: string; advisory?: string }) {
  const suggestion = URGENCIES.get(model ?? '');
  const rule = URGENCIES.get(reference ?? '');
  const result = URGENCIES.get(advisory ?? '');
  return <p>Model suggestion <strong>{suggestion ?? 'Unavailable'}</strong> · Reference urgency <strong>{rule ?? 'Unavailable'}</strong>.
    {' '}{result && suggestion && rule && (
      suggestion === rule ? `Both agree with the ${result} advisory.`
        : `The alert used ${result}, the higher of the two.`
    )}{!result && 'Staff review required.'}</p>;
}

function ScoringGuide() {
  return <details className="news2-guide">
    <summary>View all scoring bands</summary>
    <dl className="news2-bands">{NEWS2_FIELDS.map(field => <div key={field.key}>
      <dt>{field.label}</dt>
      {[0, 1, 2, 3].map(points => {
        const conditions = field.bands.filter(band => band.points === points);
        return conditions.length > 0 && <dd key={points}>
          <strong>{points} {points === 1 ? 'point' : 'points'}</strong>
          <span>{conditions.map(band => band.text).join(' or ')}</span>
        </dd>;
      })}
    </div>)}</dl>
    <a href="https://www.rcp.ac.uk/media/alxev00t/news2-chart-1_the-news-scoring-system_0_0.pdf">Royal College of Physicians · NEWS2 scoring chart (PDF)</a>
  </details>;
}

type BreakdownProps = {
  reference: Row; observations: Row[]; assessment: Row; batchId?: string;
};

function ScoreDetails({ reference, observations, assessment, batchId }: BreakdownProps) {
  const source = new Map(observations.filter(row => batchId && row.batch_event_id === batchId &&
    row.patient_id === assessment.patient_id && row.encounter_id === assessment.encounter_id).map(row => [row.kind, row]));
  const versionMatches = reference.label_version === NEWS2_VERSION;
  const components = reference.component_scores ?? {};
  const issues: Row[] = Array.isArray(reference.issues) ? reference.issues : [];
  const referenceLabel = URGENCIES.get(reference.urgency_label);
  const complete = typeof reference.reference_total === 'number' && Boolean(referenceLabel);
  const total = complete ? reference.reference_total : reference.observed_score_subtotal;
  const terms = NEWS2_FIELDS.map(field => components[field.key]).filter(Number.isInteger);
  const showSum = terms.length > 0 && (!complete || terms.length === NEWS2_FIELDS.length) &&
    terms.reduce((sum, value) => sum + value, 0) === total;
  return <>
    <table className="news2-readings" aria-label="NEWS2 Scale 1 score by reading">
      <thead><tr><th scope="col">Reading</th><th scope="col">Recorded value</th><th scope="col">Scoring condition matched</th><th scope="col">Points</th></tr></thead>
      <tbody>{NEWS2_FIELDS.map(field => {
        const row = source.get(field.key);
        const points = components[field.key];
        const scored = Number.isInteger(points);
        const band = row && row.status === 'valid' && scored && versionMatches ? matchedBand(field.key, readingValue(row)) : undefined;
        const issue = issues.find(item => item?.field === field.key);
        let condition = 'Condition unavailable';
        if (band && band.points === points) condition = band.text;
        else if (issue) condition = `Reading ${ISSUE_TEXT.get(issue.reason) ?? 'had invalid or incomplete data'}`;
        else if (reference.missing_fields?.includes(field.key) || row?.status === 'missing') condition = 'Reading was missing';
        else if (row?.status === 'invalid') condition = 'Reading was marked invalid';
        return <tr key={field.key}><th scope="row">{field.label}</th>
          <td data-label="Recorded value">{row ? formattedReading(row) : 'Unavailable'}</td>
          <td data-label="Condition">{condition}</td>
          <td data-label="Points">{scored ? points : 'Unavailable'}</td></tr>;
      })}</tbody>
    </table>
    <p className="news2-sum"><strong>{complete ? 'Total' : typeof total === 'number' ? 'Partial subtotal' : 'Score'}</strong>{' '}
      {typeof total === 'number' ? <>{showSum && `${terms.join(' + ')} = `}{total} {total === 1 ? 'point' : 'points'}</> : 'Unavailable'}
    </p>
    <ScoringGuide />
    {versionMatches ? (
      <table className="news2-rules" aria-label="Project reference urgency rules">
        <thead><tr><th scope="col">Project reference urgency</th><th scope="col">Condition</th></tr></thead>
        <tbody>{QUEUE_RULES.map(([key, condition]) => {
          const applied = complete && reference.urgency_label === key;
          return <tr key={key} className={applied ? 'news2-applied' : undefined}>
            <th scope="row">{URGENCIES.get(key)}{applied && <small>Matched</small>}</th><td>{condition}</td>
          </tr>;
        })}</tbody>
      </table>
    ) : <p className="muted">The saved rule version could not be matched to this Scale 1 guide.</p>}
  </>;
}

export function News2Breakdown(props: BreakdownProps) {
  const [open, setOpen] = useState(false);
  return <details className="news2-breakdown" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>NEWS2 score breakdown</summary>
    {open && <ScoreDetails {...props} />}
  </details>;
}
