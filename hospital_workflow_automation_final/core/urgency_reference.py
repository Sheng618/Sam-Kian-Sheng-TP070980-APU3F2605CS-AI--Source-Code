"""Synthetic-only NEWS2 Scale 1 reference and a separate project queue mapping.

Source: RCP (2017), NEWS2 chart 1 and chart 2. See docs/label_specification.md.
This module is offline dataset tooling, not a deployed clinical decision service.
"""

import math
from datetime import datetime
from decimal import Decimal

LABEL_VERSION = "news2_scale1_queue_v1"
FEATURES = (
    "respiratory_rate_bpm",
    "spo2_pct",
    "systolic_bp_mmhg",
    "heart_rate_bpm",
    "temperature_c",
    "consciousness",
    "supplemental_oxygen",
)
LABELS = ("low", "medium", "high", "critical")
NUMERIC_BOUNDS = {
    "respiratory_rate_bpm": (1, 60),
    "spo2_pct": (50, 100),
    "systolic_bp_mmhg": (40, 300),
    "heart_rate_bpm": (20, 250),
    "temperature_c": (30, 43),
}
CONSCIOUSNESS = ("alert", "new_confusion", "voice", "pain", "unresponsive")
MAX_AGE_MINUTES = 30  # Project freshness policy, not an RCP threshold.


def _timestamp(value):
    if not isinstance(value, str):
        raise TypeError("Expected timezone-aware ISO timestamp")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Timezone required")
    return parsed


def _component(name, value):
    """Called only with validated, available measurements at the declared precision."""
    if name == "respiratory_rate_bpm":
        return 3 if value <= 8 or value >= 25 else 1 if value <= 11 else 0 if value <= 20 else 2
    if name == "spo2_pct":
        return 3 if value <= 91 else 2 if value <= 93 else 1 if value <= 95 else 0
    if name == "systolic_bp_mmhg":
        return 3 if value <= 90 or value >= 220 else 2 if value <= 100 else 1 if value <= 110 else 0
    if name == "heart_rate_bpm":
        return (
            3
            if value <= 40 or value >= 131
            else 1
            if value <= 50
            else 0
            if value <= 90
            else 1
            if value <= 110
            else 2
        )
    if name == "temperature_c":
        return 3 if value <= 35 else 1 if value <= 36 else 0 if value <= 38 else 1 if value <= 39 else 2
    if name == "consciousness":
        return 0 if value == "alert" else 3
    if name == "supplemental_oxygen":
        return 2 if value else 0
    raise ValueError(f"Unsupported feature: {name}")


def _trigger(components):
    subtotal = sum(components.values())
    if subtotal >= 7:
        return "aggregate_at_least_7"
    if subtotal >= 5:
        return "aggregate_5_to_6"
    if 3 in components.values():
        return "single_parameter_3"
    return None


def score_snapshot(snapshot):
    """Return a complete label only for eligible, valid, fresh synthetic snapshots.

    Unavailable inputs never receive zero points. A partial subtotal and known
    triggers remain visible, explicitly incomplete, when the context is eligible.
    Validation precedence: invalid_input, out_of_scope, insufficient_data, ready.
    """
    issues = []
    unavailable = []
    components = {}

    def issue(field, reason, status):
        issues.append({"field": field, "reason": reason, "status": status})
        if status == "insufficient_data":
            unavailable.append(field)

    if not isinstance(snapshot, dict):
        snapshot = {}
        issue("snapshot", "not_an_object", "invalid_input")
    if snapshot.get("synthetic") is not True:
        issue("synthetic", "synthetic_only", "out_of_scope")
    age = snapshot.get("age_years")
    if age is None:
        issue("age_years", "missing", "insufficient_data")
    elif type(age) is not int or age < 0:
        issue("age_years", "invalid_age", "invalid_input")
    elif not 18 <= age <= 90:
        issue("age_years", "outside_pilot_population", "out_of_scope")
    for field, allowed, excluded in (
        ("pregnancy_status", "not_pregnant", "pregnant"),
        ("spo2_scale", "scale_1", "scale_2"),
    ):
        value = snapshot.get(field)
        if value is None or value == "unknown":
            issue(field, "unknown_context", "insufficient_data")
        elif value == excluded:
            issue(field, "unsupported_population_or_scale", "out_of_scope")
        elif value != allowed:
            issue(field, "invalid_category", "invalid_input")
    context_valid = not issues
    try:
        prediction_time = _timestamp(snapshot.get("prediction_time"))
    except ValueError, TypeError:
        prediction_time = None
        issue("prediction_time", "invalid_timestamp", "invalid_input")
    metadata = snapshot.get("observation_meta", {})
    if not isinstance(metadata, dict):
        metadata = {}
        issue("observation_meta", "not_an_object", "invalid_input")

    for name in FEATURES:
        value = snapshot.get(name)
        if value is None:
            issue(name, "missing", "insufficient_data")
            continue
        if name in NUMERIC_BOUNDS:
            low, high = NUMERIC_BOUNDS[name]
            valid = type(value) in (int, float) and low <= value <= high and math.isfinite(value)
            if valid:
                valid = (
                    Decimal(str(value)) * 10 == (Decimal(str(value)) * 10).to_integral_value()
                    if name == "temperature_c"
                    else type(value) is int
                )
        elif name == "supplemental_oxygen":
            valid = type(value) is bool
        else:
            valid = isinstance(value, str) and value in CONSCIOUSNESS
        if not valid:
            issue(name, "invalid_type_precision_or_bound", "invalid_input")
            continue
        meta = metadata.get(name)
        if meta is None:
            issue(name, "missing_observation_metadata", "insufficient_data")
            continue
        if not isinstance(meta, dict) or meta.get("status") not in ("valid", "missing", "invalid"):
            issue(name, "invalid_measurement_status", "invalid_input")
            continue
        if meta["status"] != "valid":
            issue(name, "measurement_" + meta["status"], "invalid_input")
            continue
        try:
            observed = _timestamp(meta.get("observed_at"))
            available = _timestamp(meta.get("available_at"))
        except ValueError, TypeError:
            issue(name, "invalid_observation_timestamp", "invalid_input")
            continue
        if available < observed:
            issue(name, "available_before_observed", "invalid_input")
            continue
        if prediction_time is None:
            continue
        if available > prediction_time or observed > prediction_time:
            issue(name, "not_available_at_prediction", "insufficient_data")
            continue
        if (prediction_time - observed).total_seconds() > MAX_AGE_MINUTES * 60:
            issue(name, "stale", "insufficient_data")
            continue
        if context_valid:
            components[name] = _component(name, value)

    statuses = {item["status"] for item in issues}
    status = next(
        (s for s in ("invalid_input", "out_of_scope", "insufficient_data") if s in statuses), "ready"
    )
    complete = status == "ready"
    total = sum(components.values()) if complete else None
    known_trigger = _trigger(components) if components else None
    label = None
    if complete:
        label = {
            "aggregate_at_least_7": "critical",
            "aggregate_5_to_6": "high",
            "single_parameter_3": "medium",
            None: "low",
        }[known_trigger]
    return {
        "prediction_status": status,
        "urgency_label": label,
        "reference_total": total,
        "component_scores": components,
        "observed_score_subtotal": sum(components.values()) if components else None,
        "score_completeness": "complete" if complete else "incomplete" if components else "not_scored",
        "observed_trigger": known_trigger,
        "staff_review_required": not complete or known_trigger is not None,
        "missing_fields": sorted(set(unavailable)),
        "issues": issues,
        "label_method": "RCP_NEWS2_2017_scale_1_with_project_queue_mapping",
        "label_version": LABEL_VERSION,
    }
