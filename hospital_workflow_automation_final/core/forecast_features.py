"""As-of features for a synthetic future reference-state forecasting experiment.

This contract deliberately excludes laboratory/workflow fields and reference scores.
It is shared by the offline experiment and advisory runtime to avoid training skew.
"""

import math
from datetime import datetime, timedelta
from itertools import pairwise

from core.urgency_reference import FEATURES, score_snapshot

FEATURE_VERSION = "physiology_history_30m_v1"
ENDPOINT_VERSION = "first_high_critical_within_30m_v1"
HORIZON_MINUTES = 30
LOOKBACK_MINUTES = 30
SNAPSHOT_FEATURES = FEATURES
NUMERIC_FEATURES = FEATURES[:5]
TEMPORAL_FEATURES = (
    *SNAPSHOT_FEATURES,
    *(f"{name}_{suffix}" for name in NUMERIC_FEATURES for suffix in ("slope_per_minute", "mean", "std")),
    "consciousness_changes",
    "supplemental_oxygen_changes",
)


def parse_time(value):
    """Accept aware datetime/ISO values; never infer a timezone."""
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Timezone-aware timestamp required")
    return parsed


def build_window(snapshots, *, as_of, patient_id, encounter_id):
    """Build a strict, complete physiological history using information available now.

    The latest as-of snapshot is authoritative even when incomplete. A valid older
    snapshot cannot hide missing or invalid current measurements. Future batches
    are ignored, while measurements not yet available in the current batch block
    prediction. Historical invalid/incomplete batches do not become training data.
    """
    result = {
        "prediction_status": "invalid_input",
        "reason": "invalid_prediction_context",
        "features": None,
        "prediction_as_of": as_of.isoformat() if isinstance(as_of, datetime) else as_of,
        "horizon_minutes": HORIZON_MINUTES,
        "lookback_minutes": LOOKBACK_MINUTES,
        "source_observation_ids": [],
        "source_timestamps": [],
        "reference": None,
        "feature_version": FEATURE_VERSION,
        "endpoint_version": ENDPOINT_VERSION,
    }

    def stop(status, reason):
        return {**result, "prediction_status": status, "reason": reason}

    try:
        now = parse_time(as_of)
    except TypeError, ValueError, AttributeError:
        return result
    result["prediction_as_of"] = now.isoformat()
    if not patient_id or not encounter_id or not isinstance(snapshots, (list, tuple)):
        return result
    selected = []
    for snapshot in snapshots:
        if not isinstance(snapshot, dict):
            return stop("invalid_input", "snapshot_not_an_object")
        if (snapshot.get("patient_id"), snapshot.get("encounter_id")) != (patient_id, encounter_id):
            continue
        try:
            # Runtime submission timestamps are authoritative: a newly submitted
            # incomplete batch cannot hide behind a backdated client timestamp.
            # Offline trajectories have no server receipt and use prediction_time.
            batch_time = parse_time(snapshot.get("submission_received_at", snapshot.get("prediction_time")))
        except TypeError, ValueError, AttributeError:
            return stop("invalid_input", "invalid_snapshot_timestamp")
        if batch_time <= now:
            selected.append((batch_time, snapshot))
    if not selected:
        return stop("insufficient_history", "no_as_of_observations")
    selected.sort(key=lambda item: item[0])
    latest_time, latest = selected[-1]
    latest_peers = [row for timestamp, row in selected if timestamp == latest_time]
    if any(
        any(row.get(name) != latest.get(name) for name in (*FEATURES, "observation_meta"))
        for row in latest_peers
    ):
        return stop("invalid_input", "conflicting_latest_snapshots")
    current = score_snapshot({**latest, "prediction_time": now.isoformat()})
    result["reference"] = current
    if current["prediction_status"] != "ready":
        return stop(current["prediction_status"], "current_snapshot_not_ready")
    if current["urgency_label"] in ("high", "critical"):
        return stop("not_at_risk", "already_high_or_critical")
    if any(
        score_snapshot(row)["urgency_label"] in ("high", "critical")
        and all(
            parse_time(row["observation_meta"][name][key]) <= now
            for name in FEATURES
            for key in ("observed_at", "available_at")
        )
        for _, row in selected
    ):
        return stop("not_at_risk", "prior_high_or_critical_in_supplied_history")
    if (now - latest_time).total_seconds() > 5 * 60:
        return stop("insufficient_data", "current_snapshot_older_than_5_minutes")
    for name in FEATURES:
        observed = parse_time(latest["observation_meta"][name]["observed_at"])
        if (now - observed).total_seconds() > 5 * 60:
            return stop("insufficient_data", "current_measurement_older_than_5_minutes")

    cutoff = now - timedelta(minutes=LOOKBACK_MINUTES)
    usable = []
    for batch_time, row in selected:
        if batch_time < cutoff:
            continue
        # Original readiness excludes fields collected only after the batch was
        # recorded; the as-of check independently excludes any future information.
        if score_snapshot(row)["prediction_status"] != "ready":
            continue
        if score_snapshot({**row, "prediction_time": now.isoformat()})["prediction_status"] != "ready":
            continue
        usable.append(row)
    features = {name: latest[name] for name in FEATURES}
    contributing = set()
    observation_times = set()
    for name in FEATURES:
        measurements = {}
        for index, row in enumerate(usable):
            metadata = row["observation_meta"][name]
            observed = parse_time(metadata["observed_at"])
            available = parse_time(metadata["available_at"])
            if not cutoff <= observed <= now or available > now:
                continue
            if observed in measurements and measurements[observed] != row[name]:
                return stop("invalid_input", "conflicting_measurements_at_same_time")
            measurements[observed] = row[name]
            contributing.add(index)
            observation_times.add(observed.isoformat())
        points = sorted(measurements.items())
        if len(points) < 4 or (points[-1][0] - points[0][0]).total_seconds() < 15 * 60:
            return stop("insufficient_history", "need_four_timepoints_spanning_15_minutes")
        if any((right[0] - left[0]).total_seconds() > 10 * 60 for left, right in pairwise(points)):
            return stop("insufficient_history", "history_gap_exceeds_10_minutes")
        values = [value for _, value in points]
        if name in NUMERIC_FEATURES:
            times = [(timestamp - now).total_seconds() / 60 for timestamp, _ in points]
            mean = sum(values) / len(values)
            time_mean = sum(times) / len(times)
            denominator = sum((value - time_mean) ** 2 for value in times)
            slope = sum((time - time_mean) * (value - mean) for time, value in zip(times, values))
            features[f"{name}_slope_per_minute"] = slope / denominator
            features[f"{name}_mean"] = mean
            features[f"{name}_std"] = math.sqrt(sum((value - mean) ** 2 for value in values) / len(values))
        else:
            features[f"{name}_changes"] = sum(left != right for left, right in pairwise(values))
    result["source_observation_ids"] = list(
        dict.fromkeys(
            usable[index]["batch_event_id"]
            for index in sorted(contributing)
            if usable[index].get("batch_event_id")
        )
    )
    result["source_timestamps"] = sorted(observation_times)
    return {**result, "prediction_status": "ready", "reason": None, "features": features}
