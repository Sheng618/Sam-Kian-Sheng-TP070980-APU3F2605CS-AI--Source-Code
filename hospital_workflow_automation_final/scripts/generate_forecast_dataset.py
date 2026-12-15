"""Create a separate longitudinal synthetic forecasting pilot, never clinical outcomes.

Patient assignment precedes window creation. The reserved partition is materialised
for a later locked evaluation, never loaded by the development training command.
"""

import argparse
import hashlib
import json
import math
import random
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

from core.forecast_features import (
    ENDPOINT_VERSION,
    FEATURE_VERSION,
    HORIZON_MINUTES,
    LOOKBACK_MINUTES,
    NUMERIC_FEATURES,
    SNAPSHOT_FEATURES,
    TEMPORAL_FEATURES,
    build_window,
    parse_time,
)
from core.urgency_reference import NUMERIC_BOUNDS, score_snapshot

ROOT = Path(__file__).resolve().parents[1]
BASE = datetime(2026, 9, 1, 8, tzinfo=UTC)
DEFAULT_CONFIG = {
    "version": "forecast_v1",
    "seed": 20260919,
    "patients": 800,
    "reserved_fraction": 0.2,
    "duration_minutes": 180,
    "cadence_minutes": 5,
    "horizon_minutes": HORIZON_MINUTES,
    "lookback_minutes": LOOKBACK_MINUTES,
    "feature_version": FEATURE_VERSION,
    "endpoint_version": ENDPOINT_VERSION,
    "families": ["stable", "recovering", "fluctuating", "worsening", "sudden"],
    "family_weights": [0.25, 0.15, 0.2, 0.25, 0.15],
}


def validate_config(config):
    if set(config) != set(DEFAULT_CONFIG):
        raise ValueError("Unexpected or missing generation setting")
    for name in (
        "version",
        "cadence_minutes",
        "horizon_minutes",
        "lookback_minutes",
        "feature_version",
        "endpoint_version",
        "families",
    ):
        if config[name] != DEFAULT_CONFIG[name]:
            raise ValueError(f"Unsupported contract setting: {name}")
    for name, minimum in (("seed", 0), ("patients", 10), ("duration_minutes", 60)):
        if type(config[name]) is not int or config[name] < minimum:
            raise ValueError(f"Invalid setting: {name}")
    if config["duration_minutes"] % config["cadence_minutes"]:
        raise ValueError("Duration must be a multiple of cadence")
    if type(config["reserved_fraction"]) not in (int, float) or not 0 < config["reserved_fraction"] < 0.5:
        raise ValueError("Invalid reserved fraction")
    weights = config["family_weights"]
    if len(weights) != len(config["families"]) or any(
        type(w) not in (int, float) or not math.isfinite(w) or w <= 0 for w in weights
    ):
        raise ValueError("Family weights must be finite and positive")


def make_trajectory(config, rng, index):
    """Generate stochastic correlated measurements without consulting target labels.

    Latent severity controls broad tendencies, with patient-specific sensitivity,
    autocorrelated noise, heterogeneous drift, random shocks and measurement noise.
    Scenario family and latent values are audit context only, never model features.
    """
    family = rng.choices(config["families"], weights=config["family_weights"], k=1)[0]
    patient_id, encounter_id = f"FC-P{index:06}", f"FC-E{index:06}"
    start = BASE + timedelta(days=index, minutes=rng.randrange(12) * 5)
    age = rng.randint(18, 90)
    severity = rng.uniform(0.0, 1.0) if family != "recovering" else rng.uniform(1.0, 3.0)
    drift = {"stable": 0.0, "recovering": -0.055, "fluctuating": 0.0, "worsening": 0.045, "sudden": 0.0}[
        family
    ]
    drift *= rng.uniform(0.6, 1.6)
    phase = rng.uniform(0, math.tau)
    amplitude = rng.uniform(0.2, 0.8)
    period = rng.uniform(7, 17)
    shock_step = rng.randint(6, config["duration_minutes"] // 5 - 3)
    shock_size = rng.uniform(1.0, 2.6)
    baselines = [
        rng.uniform(14, 19),
        rng.uniform(96, 99),
        rng.uniform(113, 137),
        rng.uniform(62, 86),
        rng.uniform(36.4, 37.2),
    ]
    responses = [
        rng.uniform(1.8, 3.2),
        -rng.uniform(0.7, 1.6),
        -rng.uniform(4, 9),
        rng.uniform(5, 11),
        rng.uniform(0.15, 0.35),
    ]
    measurement_noise = [0.7, 0.35, 2.0, 1.7, 0.08]
    latent_noise = 0.0
    rows = []
    for step in range(config["duration_minutes"] // config["cadence_minutes"] + 1):
        timestamp = start + timedelta(minutes=step * config["cadence_minutes"])
        latent_noise = 0.65 * latent_noise + rng.gauss(0, 0.10)
        severity += drift + rng.gauss(0, 0.035)
        severity += (-0.015 * severity) if family in ("stable", "fluctuating") else 0
        if family == "sudden" and step == shock_step:
            severity += shock_size
        if rng.random() < 0.012:
            severity += rng.uniform(-0.6, 0.6)
        level = max(-0.25, severity + latent_noise)
        if family == "fluctuating":
            level += amplitude * math.sin(step / period * math.tau + phase)
        snapshot = {
            "patient_id": patient_id,
            "encounter_id": encounter_id,
            "batch_event_id": f"{encounter_id}-V{step:03}",
            "prediction_time": timestamp.isoformat(),
            "synthetic": True,
            "age_years": age,
            "pregnancy_status": "not_pregnant",
            "spo2_scale": "scale_1",
            "generator_version": config["version"],
            "scenario_family": family,
        }
        for offset, name in enumerate(NUMERIC_FEATURES):
            value = baselines[offset] + responses[offset] * level + rng.gauss(0, measurement_noise[offset])
            low, high = NUMERIC_BOUNDS[name]
            value = max(low, min(high, value))
            snapshot[name] = round(value, 1) if name == "temperature_c" else round(value)
        snapshot["consciousness"] = "new_confusion" if level > 2.5 and rng.random() < 0.15 else "alert"
        snapshot["supplemental_oxygen"] = level > 2.0 and rng.random() < 0.18
        snapshot["observation_meta"] = {
            name: {
                "observed_at": timestamp.isoformat(),
                "available_at": timestamp.isoformat(),
                "status": "valid",
            }
            for name in SNAPSHOT_FEATURES
        }
        rows.append(snapshot)
    return rows


def make_windows(trajectory):
    """Label only incident events with complete follow-up in (as_of, as_of+30m].

    The first qualifying observed high/critical state ends that patient's at-risk
    period, even if they later recover. No observed future event is not equivalent
    to a negative label when the follow-up interval is incomplete.
    """
    if not trajectory:
        return []
    ordered = sorted(trajectory, key=lambda row: parse_time(row["prediction_time"]))
    identity = (ordered[0]["patient_id"], ordered[0]["encounter_id"])
    if any((row["patient_id"], row["encounter_id"]) != identity for row in ordered):
        raise ValueError("A trajectory must contain one patient and encounter")
    timestamps = [parse_time(row["prediction_time"]) for row in ordered]
    if len(set(timestamps)) != len(timestamps):
        raise ValueError("Repeated trajectory timestamp")
    references = [score_snapshot(row) for row in ordered]
    events = [
        timestamp
        for timestamp, reference in zip(timestamps, references)
        if reference["urgency_label"] in ("high", "critical")
    ]
    first_event = min(events) if events else None
    episode_id = f"{identity[0]}:{first_event.isoformat()}" if first_event else None
    windows = []
    for index, (as_of, snapshot) in enumerate(zip(timestamps, ordered)):
        if first_event is not None and as_of >= first_event:
            break
        until = as_of + timedelta(minutes=HORIZON_MINUTES)
        if timestamps[-1] < until:
            continue
        # Complete scheduled follow-up is required even for an observed positive,
        # avoiding unequal inclusion of censored negatives and early positives.
        future = [(time, ref) for time, ref in zip(timestamps, references) if as_of < time <= until]
        expected = [as_of + timedelta(minutes=step) for step in range(5, HORIZON_MINUTES + 1, 5)]
        if [time for time, _ in future] != expected or any(
            ref["prediction_status"] != "ready" for _, ref in future
        ):
            continue
        window = build_window(
            ordered[: index + 1], as_of=as_of, patient_id=identity[0], encounter_id=identity[1]
        )
        if window["prediction_status"] != "ready":
            continue
        target = int(first_event is not None and first_event <= until)
        windows.append(
            {
                "patient_id": identity[0],
                "encounter_id": identity[1],
                "prediction_as_of": as_of.isoformat(),
                "followup_end": timestamps[-1].isoformat(),
                "labelled_horizon_end": until.isoformat(),
                "feature_version": FEATURE_VERSION,
                "endpoint_version": ENDPOINT_VERSION,
                "features": window["features"],
                "source_observation_ids": window["source_observation_ids"],
                "source_timestamps": window["source_timestamps"],
                "target": target,
                "event_at": first_event.isoformat() if target else None,
                "reference_total": window["reference"]["reference_total"],
                "episode_id": episode_id if target else None,
            }
        )
    return windows


def _json_bytes(value):
    return (json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _jsonl_bytes(rows):
    return "".join(json.dumps(row, sort_keys=True, allow_nan=False) + "\n" for row in rows).encode("utf-8")


def generate(config, output):
    """Write a new immutable generation directory; never overwrite any existing one."""
    validate_config(config)
    output = Path(output)
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite forecasting data: {output}")
    indices = list(range(config["patients"]))
    random.Random(config["seed"]).shuffle(indices)
    reserved_count = max(1, round(config["patients"] * config["reserved_fraction"]))
    assignments = {
        index: "reserved_test" if offset < reserved_count else "development"
        for offset, index in enumerate(indices)
    }
    histories = {name: [] for name in ("development", "reserved_test")}
    windows = {name: [] for name in histories}
    families = {name: Counter() for name in histories}
    for index in range(config["patients"]):
        split = assignments[index]
        trajectory = make_trajectory(config, random.Random(config["seed"] + index * 104729), index)
        histories[split].extend(trajectory)
        windows[split].extend(make_windows(trajectory))
        families[split][trajectory[0]["scenario_family"]] += 1
    files = {"config_snapshot.json": _json_bytes(config)}
    for split, history in histories.items():
        files[f"{split}.jsonl"] = _jsonl_bytes(windows[split])
        files[f"{split}_histories.jsonl"] = _jsonl_bytes(history)
    manifest = {
        "dataset_version": config["version"],
        "synthetic_only": True,
        "clinical_validation": False,
        "feature_version": FEATURE_VERSION,
        "endpoint_version": ENDPOINT_VERSION,
        "horizon_minutes": HORIZON_MINUTES,
        "lookback_minutes": LOOKBACK_MINUTES,
        "snapshot_features": list(SNAPSHOT_FEATURES),
        "temporal_features": list(TEMPORAL_FEATURES),
        "endpoint": "First observed high/critical reference state within (t, t+30min]; before first event only; complete 5min follow-up required.",
        "split_policy": "Seeded random assignment of patients before trajectory windows; no outcome stratification or resampling.",
        "reserved_test_policy": "Locked; no training, threshold selection, model selection or development inspection.",
        "limitations": [
            "Simulator-defined threshold events, not clinical outcomes.",
            "No simulated interventions or clinical treatment effects.",
            "Random patient split is not temporal or external validation.",
        ],
        "source_sha256": {
            name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
            for name in (
                "core/forecast_features.py",
                "core/urgency_reference.py",
                "scripts/generate_forecast_dataset.py",
            )
        },
        "files": {name: hashlib.sha256(content).hexdigest() for name, content in files.items()},
        "patient_ids": {
            split: sorted({row["patient_id"] for row in histories[split]}) for split in histories
        },
        "development_summary": {
            "patients": len({row["patient_id"] for row in histories["development"]}),
            "windows": len(windows["development"]),
            "class_counts": dict(Counter(str(row["target"]) for row in windows["development"])),
            "positive_episodes": len({row["episode_id"] for row in windows["development"] if row["target"]}),
            "family_counts": dict(families["development"]),
        },
        "reserved_patient_count": reserved_count,
    }
    # Materialise only once all generation/validation succeeds.
    output.mkdir(parents=True, exist_ok=False)
    for name, content in files.items():
        (output / name).write_bytes(content)
    (output / "manifest.json").write_bytes(_json_bytes(manifest))
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "data/forecast_v1")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--patients", type=int)
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8")) if args.config else dict(DEFAULT_CONFIG)
    if args.patients is not None:
        config["patients"] = args.patients
    manifest = generate(config, args.output)
    print(
        json.dumps(
            {
                "output": str(args.output),
                "development_summary": manifest["development_summary"],
                "reserved_patient_count": manifest["reserved_patient_count"],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
