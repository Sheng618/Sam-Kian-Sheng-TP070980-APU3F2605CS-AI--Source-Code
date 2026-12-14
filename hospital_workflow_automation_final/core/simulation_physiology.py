"""Seeded, synthetic bedside physiology and a verified cached current predictor.

The scenario conditions a reference-state destination, never a model output.
This is demonstration tooling, independent of the frozen research generators.
"""

import hashlib
import json
import math
import os
import random
from pathlib import Path

from core.urgency_reference import FEATURES, LABELS

GENERATOR_VERSION = "bedside_physiology_v1"
ROOT = Path(__file__).resolve().parents[1]
_NUMERIC = FEATURES[:5]
_NORMAL_BANDS = ((13, 19), (97, 100), (114, 138), (63, 88), (36.3, 37.5))


def _rng(seed, stream):
    digest = hashlib.sha256(f"{GENERATOR_VERSION}\0{stream}\0{seed}".encode()).digest()
    return random.Random(int.from_bytes(digest, "big"))


def _rounded(name, value):
    return round(value, 1) if name == "temperature_c" else round(value)


def _smooth(value):
    value = max(0.0, min(1.0, value))
    return value * value * (3 - 2 * value)


def _target_band(name, score, rng):
    """Randomly choose within a known reference component band, without scoring ML."""
    if name == "consciousness":
        return rng.choice(("new_confusion", "voice", "pain"))
    if name == "supplemental_oxygen":
        return True
    if score == 2:
        return {
            "respiratory_rate_bpm": (21, 24),
            "spo2_pct": (92, 93),
            "systolic_bp_mmhg": (91, 100),
            "heart_rate_bpm": (111, 130),
            "temperature_c": (39.1, 40.1),
        }[name]
    return {
        "respiratory_rate_bpm": rng.choice(((5, 8), (25, 33))),
        "spo2_pct": (86, 91),
        "systolic_bp_mmhg": rng.choice(((76, 90), (220, 238))),
        "heart_rate_bpm": rng.choice(((32, 40), (131, 150))),
        "temperature_c": (34.2, 35.0),
    }[name]


def _plan(seed, destination):
    rng = _rng(seed, "scenario")
    destination_tick = rng.randint(1200, 2400)
    if destination == "low":
        return {}
    primary = rng.choice((*_NUMERIC, "consciousness"))
    secondary = rng.choice((*[name for name in _NUMERIC if name != primary], "supplemental_oxygen"))
    tertiary = rng.choice(
        [name for name in (*_NUMERIC, "supplemental_oxygen") if name not in (primary, secondary)]
    )
    if destination == "medium":
        stages = ((primary, 3, destination_tick),)
    elif destination == "high":
        stages = (
            (primary, 3, destination_tick - rng.randint(360, 600)),
            (secondary, 2, destination_tick),
        )
    else:
        stages = (
            (primary, 3, destination_tick - rng.randint(720, 960)),
            (secondary, 2, destination_tick - rng.randint(300, 420)),
            (tertiary, 2, destination_tick),
        )
    plan = {}
    for name, score, activation in stages:
        band = _target_band(name, score, rng)
        endpoint = _rounded(name, rng.uniform(*band)) if isinstance(band, tuple) else band
        plan[name] = {
            "band": band,
            "endpoint": endpoint,
            "activation": activation,
            "destination_tick": destination_tick,
            "settle": rng.randint(120, 300),
            "shape": rng.uniform(0.8, 1.4),
        }
    return plan


def _progressed(name, background, center, tick, stage, pattern):
    activation = stage["destination_tick"] if pattern == "sudden" else stage["activation"]
    if pattern == "sudden" and tick < activation:
        return background
    band, endpoint = stage["band"], stage["endpoint"]
    if not isinstance(band, tuple):
        return endpoint if tick >= activation else background
    low, high = band
    edge = high if high < center else low
    if pattern == "sudden":
        value = endpoint + (background - center) * 0.2
    elif tick < activation:
        fraction = _smooth(max(0, tick) / activation) ** stage["shape"]
        value = background + (edge - background) * fraction
        precision = 0.1 if name == "temperature_c" else 1
        value = max(edge + precision, value) if high < center else min(edge - precision, value)
        return _rounded(name, value)
    else:
        fraction = _smooth((tick - activation) / stage["settle"])
        value = edge + (endpoint - edge) * fraction + (background - center) * 0.2
    return _rounded(name, min(high, max(low, value)))


def generate_trajectory(seed: str, destination: str, pattern: str) -> list[dict]:
    """Return 1 Hz values from a 30-minute warm-up through a 60-minute run.

    ``assessment_tick`` records explicit simulated rechecks of consciousness and
    oxygen context each minute and whenever either changes. Numerical sources
    represent continuous measurements at each row's tick. Waveforms should use
    their own seeded stream, rather than consuming this generator's RNG.
    """
    if not isinstance(seed, str) or not seed:
        raise ValueError("A non-empty string seed is required")
    if destination not in LABELS:
        raise ValueError("Destination must be low, medium, high or critical")
    if pattern not in ("gradual", "sudden"):
        raise ValueError("Pattern must be gradual or sudden")
    signal = _rng(seed, "background")
    centers = (
        signal.uniform(14, 17),
        signal.uniform(98, 99.5),
        signal.uniform(120, 132),
        signal.uniform(69, 82),
        signal.uniform(36.6, 37.2),
    )
    amplitudes = (0.65, 0.35, 2.5, 2.0, 0.08)
    phases = [signal.uniform(0, math.tau) for _ in _NUMERIC]
    periods = [signal.uniform(80, 180) for _ in _NUMERIC]
    noise, common = [0.0] * len(_NUMERIC), 0.0
    plan = _plan(seed, destination)
    rows, previous_context, assessment_tick = [], None, -1800
    for tick in range(-1800, 3601):
        common = common * 0.97 + signal.gauss(0, 0.10)
        values = {}
        for index, name in enumerate(_NUMERIC):
            noise[index] = noise[index] * 0.94 + signal.gauss(0, 0.12)
            movement = common + noise[index] + math.sin(tick / periods[index] + phases[index]) * 0.4
            low, high = _NORMAL_BANDS[index]
            value = _rounded(name, min(high, max(low, centers[index] + movement * amplitudes[index])))
            values[name] = (
                _progressed(name, value, centers[index], tick, plan[name], pattern)
                if name in plan and tick > 0
                else value
            )
        values.update(consciousness="alert", supplemental_oxygen=False)
        for name in FEATURES[5:]:
            if name in plan and tick > 0:
                values[name] = _progressed(name, values[name], None, tick, plan[name], pattern)
        context = tuple(values[name] for name in FEATURES[5:])
        if tick % 60 == 0 or context != previous_context:
            assessment_tick = tick
        previous_context = context
        rows.append(
            {
                "tick": tick,
                "values": values,
                "assessment_tick": assessment_tick,
                "observed_ticks": {name: tick if name in _NUMERIC else assessment_tick for name in FEATURES},
            }
        )
    return rows


def load_current_predictor(run_dir=None):
    """Verify the ordinary selected model once, then reuse its in-memory bundle.

    This repeats ``scripts.predict_risk.predict_from_run``'s selection/manifest
    checks. The unchanged model loader checks the reference contract and runtime
    environment, and the unchanged scorer handles each complete snapshot.
    """
    from core.ml_pipeline import LEARNED, digest, load_bundle, predict_snapshot

    run_dir = Path(
        run_dir or os.environ.get("HWA_MODEL_RUN", ROOT / "outputs/model_training/pilot_v2_baseline_v1")
    )
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    status = json.loads((run_dir / "run_status.json").read_text(encoding="utf-8"))
    if manifest.get("status") != "completed" or status.get("status") != "completed":
        raise ValueError("Model run is not complete")
    if digest(run_dir / "selected_model.json") != manifest["files"]["selected_model.json"]:
        raise ValueError("Selection metadata checksum mismatch")
    selected = json.loads((run_dir / "selected_model.json").read_text(encoding="utf-8"))
    if selected["name"] not in LEARNED or selected["relative_path"] != f"models/{selected['name']}.joblib":
        raise ValueError("Invalid selected model path")
    model_path = run_dir / selected["relative_path"]
    checksum = digest(model_path)
    if checksum != selected["model_sha256"] or checksum != manifest["files"][selected["relative_path"]]:
        raise ValueError("Model checksum mismatch")
    bundle = load_bundle(model_path)

    def predict(snapshot):
        return predict_snapshot(bundle, snapshot)

    return predict
