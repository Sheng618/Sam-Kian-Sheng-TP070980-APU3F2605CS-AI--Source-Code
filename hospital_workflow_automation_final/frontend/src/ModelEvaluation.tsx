import { useQuery } from '@tanstack/react-query';
import { request } from './api';
import { forecastThreshold } from './forecastPresentation';
import { Evidence, Panel, Records } from './UI';
import type { Row } from './types';

type ComparisonArm = {
  model: string; threshold: number; detected: number; early: number; median_lead_minutes: number;
  false_warnings_per_100_eligible_patient_hours: number; warning_episodes: number;
};
type SplineEvidence = {
  model_version: string;
  development: { model: string; assigned_patients: number; eligible_windows: number; feature_count: number; endpoint: string };
  threshold_policy: {
    threshold: number; selection_data: string; cap_per_100_eligible_patient_hours: number;
    detected_at_least_15_minutes_early: number; false_warnings_per_100_eligible_patient_hours: number;
  };
  comparisons: {
    id: string; title: string; description: string; forecastable_events: number; arms: ComparisonArm[]; source: string;
  }[];
  provenance: Record<string, string>;
};

type ModelRun = { id: string; title: string; available: boolean; metadata: Row; model_card?: string; artifacts?: string[] };

function meanMetric(value: unknown) {
  const mean = value && typeof value === 'object' && 'mean' in value ? value.mean : value;
  return typeof mean === 'number' && Number.isFinite(mean) ? mean.toFixed(4) : 'Unavailable';
}

function RunEvidence({ run }: { run: ModelRun }) {
  const names = ['accuracy', 'macro_f1', 'average_precision', 'brier', 'event_sensitivity'];
  const candidates = Object.entries(run.metadata.metrics ?? {}).flatMap(([name, value]) => {
    const model = value as Row | null;
    const summary = model?.fold_summary ?? model?.summary;
    if (!summary) return [];
    return [{ model: name.replaceAll('_', ' '), ...Object.fromEntries(names.filter(metric => metric in summary)
      .map(metric => [metric, meanMetric(summary[metric])])) }];
  });
  return <>
    {candidates.length > 0 && <Records rows={candidates} />}
    <Evidence value={run.metadata} title="Full saved metrics, configuration and dataset provenance" />
    <details className="evidence"><summary>Saved model card</summary><pre>{run.model_card || 'Model card unavailable.'}</pre></details>
    <Evidence value={run.artifacts} title="Artifact inventory" />
  </>;
}

function SplineComparisons({ evidence }: { evidence: SplineEvidence }) {
  return evidence.comparisons.map(comparison => <section key={comparison.id}>
    <h3>{comparison.title}</h3>
    <p>{comparison.description}</p>
    <Records rows={comparison.arms.map(arm => ({
      model: arm.model, threshold: forecastThreshold(arm.threshold),
      detected: `${arm.detected} / ${comparison.forecastable_events.toLocaleString('en-MY')}`,
      detected_15_min_early: arm.early, median_lead_minutes: arm.median_lead_minutes,
      false_warnings_per_100_eligible_patient_hours: arm.false_warnings_per_100_eligible_patient_hours.toFixed(3),
      warning_episodes: arm.warning_episodes,
    }))} />
    <Evidence value={comparison.source} title="Saved comparison source" />
  </section>);
}

export function ModelEvaluation({ sessionKey }: { sessionKey?: string }) {
  const runs = useQuery({ queryKey: sessionKey ? ['model-runs', sessionKey] : ['model-runs'],
    queryFn: () => request<{ runs: ModelRun[] }>('/model-runs'), staleTime: 5 * 60_000 });
  const randomForest = runs.data?.runs.find(run => run.id === 'pilot_v2_baseline_v1');
  const spline = runs.data?.runs.find(run => run.id === 'forecast_spline_v6');
  const selected = randomForest?.metadata.selected_model;
  const evidence = spline?.metadata.offline_evidence as SplineEvidence | undefined;
  const benchmark = evidence?.comparisons.find(comparison => comparison.id === 'v7_original_lr');
  const splineArm = benchmark?.arms.find(arm => arm.model === 'Spline V6');
  const history = runs.data?.runs.filter(run => run !== randomForest && run !== spline) ?? [];

  return <>
    <p className="muted models-evaluation-note">Saved synthetic evaluation results. Clinical performance has not been established.</p>
    {runs.isPending && <p className="notice" role="status">Loading saved evaluation results…</p>}
    {runs.isError && <p className="error" role="alert">Evaluation results could not be loaded. {runs.error.message} <button type="button"
      className="text-button" onClick={() => void runs.refetch()}>Retry</button></p>}
    <div className="grid-2 models-card-grid">
      <Panel title="Random Forest">
        <p>Classifies current urgency against the synthetic reference-rule target.</p>
        {selected ? <>
          <dl className="models-metrics">
            <div><dt>Mean fold macro-F1</dt><dd>{meanMetric(selected.selection_metrics?.macro_f1)}</dd></div>
            <div><dt>Mean fold accuracy</dt><dd>{meanMetric(selected.selection_metrics?.accuracy)}</dd></div>
          </dl>
          <p className="small muted">Synthetic development folds. {selected.reserved_test_used === false
            ? 'Reserved test data was excluded from model selection.' : 'See the saved selection evidence for the reserved test status.'}</p>
          <Evidence value={selected} title="Model selection and provenance" />
        </> : runs.isSuccess && <p className="empty">Saved Random Forest evidence is unavailable.</p>}
      </Panel>
      <Panel title="Spline V6">
        <p>Forecasts a first High or Critical reference state within 30 minutes.</p>
        {evidence ? <>
          <dl className="models-metrics">
            <div><dt>Frozen review threshold</dt><dd>{forecastThreshold(evidence.threshold_policy.threshold)}</dd></div>
            {benchmark && splineArm && <>
              <div><dt>Forecastable events detected</dt><dd>{splineArm.detected} / {benchmark.forecastable_events.toLocaleString('en-MY')}</dd></div>
              <div><dt>Detected at least 15 min early</dt><dd>{splineArm.early}</dd></div>
              <div><dt>False warnings per 100 eligible patient-hours</dt><dd>{splineArm.false_warnings_per_100_eligible_patient_hours.toFixed(3)}</dd></div>
            </>}
          </dl>
          {benchmark && <p className="small muted">Detection and warning rates come from the saved synthetic benchmark against the original app baseline.</p>}
          <details className="evidence"><summary>Development and freeze provenance</summary>
            <p>{evidence.development.model} with {evidence.development.feature_count} temporal features. Development included {evidence.development.assigned_patients.toLocaleString('en-MY')} synthetic patients and {evidence.development.eligible_windows.toLocaleString('en-MY')} eligible forecast windows.</p>
            <p>The threshold maximised detections at least 15 minutes early on held-out development predictions, with a cap of {evidence.threshold_policy.cap_per_100_eligible_patient_hours} false warnings per 100 eligible patient-hours.</p>
            <Evidence value={{ model_version: evidence.model_version, development: evidence.development,
              threshold_policy: evidence.threshold_policy, ...evidence.provenance }} title="Saved development and freeze details" />
          </details>
        </> : runs.isSuccess && <p className="empty">Saved Spline V6 evidence is unavailable.</p>}
      </Panel>
    </div>
    <Panel className="models-disclosure-panel">
      <details><summary>Historical experiments and model comparison</summary>
        {evidence && <SplineComparisons evidence={evidence} />}
        {randomForest?.available && <details className="evidence"><summary>Random Forest and other urgency candidates</summary>
          <RunEvidence run={randomForest} />
        </details>}
        {history.map(run => <details key={run.id} className="evidence"><summary>{run.title}</summary>
          {run.id === 'forecast_v1' && <p>Original forecast baseline. The worker launcher retains the explicit <code>--forecast-profile legacy</code> rollback profile.</p>}
          {run.available ? <RunEvidence run={run} /> : <p className="empty">Saved evidence is unavailable for this run.</p>}
        </details>)}
        <details className="evidence"><summary>V7 development experiments</summary>
          <p>A2, A3 and C1 did not meet the early detection requirements for nomination. Spline V6 was retained. V7P2S and V7P2T remain sealed.</p>
          <Records rows={[
            { study: 'Phase 3', model: 'Packaged V6', detected_15_min_early: '162 / 674', detected_within_30_min: '274 / 674' },
            { study: 'Phase 3', model: 'A2 · Current reference score', detected_15_min_early: '160 / 674', detected_within_30_min: '282 / 674' },
            { study: 'Phase 3', model: 'A3 · 15-minute reference score change', detected_15_min_early: '158 / 674', detected_within_30_min: '274 / 674' },
            { study: 'Phase 4C', model: 'Packaged V6', detected_15_min_early: '168 / 661', detected_within_30_min: '278 / 661' },
            { study: 'Phase 4C', model: 'C1 · Three-observation persistence', detected_15_min_early: '164 / 661', detected_within_30_min: '289 / 661' },
          ]} />
          <Evidence title="Research reports, provenance and earlier candidates" value={{
            final_review: 'research/forecast_v7/final_research_review.md',
            experiment_registry: 'research/forecast_v7/experiment_registry.md',
            phase_3_report: 'research/forecast_v7_phase03/development_report.md',
            phase_4c_report: 'outputs/evaluation/forecast_v7_phase04c_development_20261127/development_report.md',
          }} />
        </details>
      </details>
    </Panel>
    <Panel className="models-disclosure-panel"><details><summary>How the models were evaluated</summary>
      <p>Urgency models fitted preprocessing within each training fold and were compared on held-out synthetic development records. The selection used macro-F1, then critical recall and log loss.</p>
      <p>Spline V6 kept each synthetic patient in one development fold. Its review threshold was selected on held-out development forecasts, then the fitted package and threshold were frozen before comparison on separate cohorts.</p>
      <p className="small muted">Evaluation reads saved aggregate artifacts. This page does not train models or open reserved-test records.</p>
    </details></Panel>
  </>;
}
