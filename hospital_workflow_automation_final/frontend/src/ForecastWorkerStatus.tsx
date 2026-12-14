import { localTime } from './api';
import { forecastThreshold } from './forecastPresentation';
import type { WorkerStatusSnapshot } from './types';

const workerState = {
  running: 'Worker running',
  stopped: 'Worker stopped',
  stale: 'Worker heartbeat overdue',
  unknown: 'No worker status received',
};

function ageLabel(seconds: number) {
  return seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
}

export function ForecastWorkerStatus({ status }: { status: WorkerStatusSnapshot }) {
  const active = status.state === 'running';
  const profile = status.profile === 'spline-v6' ? 'Spline V6' : 'Legacy';
  return <section className="notice forecast-worker-status" aria-label="Forecast worker status">
    <div>
      <strong>{workerState[status.state]}</strong>
      {status.profile && <span> · {active ? 'Forecast profile' : 'Last reported profile'} {profile}
        {status.threshold != null && ` · ${forecastThreshold(status.threshold)} review threshold`}
      </span>}
    </div>
    <details>
      <summary>Worker details</summary>
      <dl>
        {status.model_version && <><dt>Model version</dt><dd>{status.model_version}</dd></>}
        <dt>Last heartbeat</dt><dd>{status.heartbeat_at ? `${localTime(status.heartbeat_at)} MYT` : 'Unavailable'}</dd>
        <dt>Last completed event</dt><dd>{status.last_completed_at ? `${localTime(status.last_completed_at)} MYT` : 'No completed events'}</dd>
        {(['current', 'background'] as const).map(lane => {
          const task = status.lanes?.[lane];
          return task && <div key={lane}>
            <dt>{lane === 'current' ? 'Current assessments' : 'Background work'}</dt>
            <dd>{task.state === 'idle' ? 'Idle' : task.state === 'starting' ? 'Starting' : 'Processing'}
              {task.event_type && ` · ${task.event_type}`}
              {task.deadline_at && ` · deadline ${localTime(task.deadline_at)} MYT`}
            </dd>
          </div>;
        })}
        <dt>Oldest pending event</dt><dd>{status.oldest_pending_at && status.oldest_pending_seconds != null
          ? `${ageLabel(status.oldest_pending_seconds)} · received ${localTime(status.oldest_pending_at)} MYT`
          : 'No pending events'}</dd>
      </dl>
    </details>
  </section>;
}

export function WorkerProcessingNotice({ status }: { status: WorkerStatusSnapshot }) {
  if (status.state === 'running') return null;
  return <p className="notice" role="status"><strong>{workerState[status.state]}.</strong> New submissions may remain pending. Check ML process for details.</p>;
}
