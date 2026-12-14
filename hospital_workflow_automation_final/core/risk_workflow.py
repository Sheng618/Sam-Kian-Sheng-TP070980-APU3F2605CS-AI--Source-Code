"""Runtime simulation policy; no clinical actions or model training."""

import hashlib
import json
from dataclasses import replace
from uuid import UUID, uuid5

from core.events import Event
from core.urgency_reference import LABELS


def identity(event_id, purpose):
    return str(uuid5(UUID(event_id), purpose))


def followup(event, event_type, source, payload):
    return replace(
        Event.new(
            event.patient_id,
            event.encounter_id,
            event_type,
            source,
            payload,
            identity(event.event_id, event_type),
            event.correlation_id,
        ),
        causation_id=event.event_id,
    )


def alert_policy(result):
    reference = result.get("reference_rule_explanation", {})
    ready = result["prediction_status"] == "ready"
    model_label = result.get("urgency_label")
    reference_label = reference.get("urgency_label")
    if ready and model_label in LABELS and reference_label in LABELS:
        urgency = max((model_label, reference_label), key=LABELS.index)
        kind = "urgency"
        indicator = f"Model: {model_label}; separate reference rule: {reference_label}"
        action = "Review the synthetic observations; confirm or override the advisory priority."
    else:
        urgency, kind = None, "review"
        indicator = "Prediction unavailable: " + result["prediction_status"]
        if reference.get("observed_trigger"):
            indicator += "; known reference warning: " + reference["observed_trigger"]
        action = "Review data quality or model availability and submit a fresh observation set."
    signature = hashlib.sha256(
        json.dumps(
            {
                "kind": kind,
                "urgency": urgency,
                "model": model_label,
                "reference": reference_label,
                "status": result["prediction_status"],
                "components": reference.get("component_scores"),
                "missing": reference.get("missing_fields"),
                "issues": reference.get("issues"),
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    return {
        "kind": kind,
        "urgency": urgency,
        "indicator": indicator,
        "required_action": action,
        "signature": signature,
        "evidence": result,
    }
