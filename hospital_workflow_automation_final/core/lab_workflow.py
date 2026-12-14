"""Versioned demonstration panels and legacy laboratory fixtures."""

import math

LAB_TESTS = {
    "haemoglobin": {"label": "Haemoglobin", "unit": "g/dL", "value": 13.5},
    "glucose": {"label": "Glucose", "unit": "mmol/L", "value": 5.4},
    "creatinine": {"label": "Creatinine", "unit": "umol/L", "value": 80.0},
}
SIMULATION_OUTCOMES = ("released", "failed")
LAB_RULESET = "synthetic_lab_v1"
LAB_PRIORITIES = ("routine", "urgent")
LAB_SAMPLE_SCENARIOS = ("normal", "abnormal", "critical")
LAB_REJECTION_REASONS = {
    "insufficient": "Insufficient specimen",
    "incorrect_type": "Incorrect specimen type",
    "incorrect_labelling": "Incorrect labelling",
    "contaminated": "Contaminated specimen",
    "damaged_container": "Damaged specimen container",
    "other": "Other",
}


def _parameter(code, label, unit, *, normal, critical, sample):
    return {
        "code": code,
        "label": label,
        "unit": unit,
        "normal_low": normal[0],
        "normal_high": normal[1],
        "critical_low": critical[0],
        "critical_high": critical[1],
        "sample_normal": sample,
    }


LAB_PANELS = {
    "fbc": {
        "label": "Full Blood Count (FBC)",
        "specimen_type": "Whole blood",
        "parameters": [
            _parameter(
                "haemoglobin", "Haemoglobin", "g/dL", normal=(11.5, 16), critical=(7, 20), sample=13.5
            ),
            _parameter("wbc", "WBC", "×10⁹/L", normal=(4, 11), critical=(2, 25), sample=7),
            _parameter("rbc", "RBC", "×10¹²/L", normal=(4, 6), critical=(2, 7.5), sample=5),
            _parameter("platelets", "Platelets", "×10⁹/L", normal=(140, 450), critical=(50, 750), sample=250),
        ],
    },
    "rft": {
        "label": "Renal Function Test (RFT)",
        "specimen_type": "Blood",
        "parameters": [
            _parameter("creatinine", "Creatinine", "µmol/L", normal=(55, 105), critical=(20, 240), sample=80),
            _parameter("urea", "Urea", "mmol/L", normal=(2.5, 7.5), critical=(1, 22), sample=5),
            _parameter("sodium", "Sodium", "mmol/L", normal=(134, 146), critical=(120, 158), sample=140),
            _parameter(
                "potassium", "Potassium", "mmol/L", normal=(3.4, 5.1), critical=(2.5, 6.5), sample=4.2
            ),
        ],
    },
    "crp": {
        "label": "C-Reactive Protein (CRP)",
        "specimen_type": "Blood",
        "parameters": [_parameter("crp", "CRP", "mg/L", normal=(0, 8), critical=(None, 60), sample=4)],
    },
    "glucose": {
        "label": "Blood Glucose",
        "specimen_type": "Blood",
        "parameters": [
            _parameter("glucose", "Glucose", "mmol/L", normal=(4, 7), critical=(2, 15), sample=5.4),
        ],
    },
}


def classify_measurement(value, parameter):
    critical_low = parameter["critical_low"]
    if critical_low is not None and value <= critical_low:
        return "critical_low"
    if value >= parameter["critical_high"]:
        return "critical_high"
    if value < parameter["normal_low"]:
        return "low"
    if value > parameter["normal_high"]:
        return "high"
    return "normal"


def validate_measurements(panel_code, readings):
    parameters = LAB_PANELS[panel_code]["parameters"]
    if not isinstance(readings, dict) or readings.keys() != {item["code"] for item in parameters}:
        raise ValueError("Enter every required measurement for this panel")
    result = []
    for parameter in parameters:
        entry = readings[parameter["code"]]
        label = parameter["label"]
        if not isinstance(entry, dict) or entry.keys() - {"value", "remarks"}:
            raise ValueError(f"Enter a numeric measurement for {label}")
        value = entry.get("value")
        try:
            valid = type(value) in (int, float) and math.isfinite(value) and value >= 0
        except OverflowError:
            valid = False
        if not valid:
            raise ValueError(f"Enter a finite, nonnegative measurement for {label}")
        remarks = entry.get("remarks", "")
        if not isinstance(remarks, str) or len(remarks.strip()) > 500:
            raise ValueError(f"Enter at most 500 characters of remarks for {label}")
        result.append(
            {
                **{key: val for key, val in parameter.items() if key != "sample_normal"},
                "value": value,
                "classification": classify_measurement(value, parameter),
                "remarks": remarks.strip(),
            }
        )
    return {"ruleset": LAB_RULESET, "readings": result}


def validate_request(test_name, simulation_outcome):
    if not isinstance(test_name, str) or test_name not in LAB_TESTS:
        raise ValueError("Select a supported simulated lab test")
    if not isinstance(simulation_outcome, str) or simulation_outcome not in SIMULATION_OUTCOMES:
        raise ValueError("Select released or failed as the simulation outcome")


def failed_result(test_name, reason):
    return {"status": "failed", "value": None, "unit": LAB_TESTS[test_name]["unit"], "failure_reason": reason}


def simulate_lab(test_name, simulation_outcome):
    """Deterministic fixtures exercise workflow states, not patient physiology."""
    validate_request(test_name, simulation_outcome)
    if simulation_outcome == "failed":
        return failed_result(test_name, "Simulated sample processing failure; no result released")
    test = LAB_TESTS[test_name]
    return {"status": "released", "value": test["value"], "unit": test["unit"], "failure_reason": None}


def validate_result(test_name, result):
    """Reject malformed outcomes before they can be stored as released results."""
    if not isinstance(result, dict) or set(result) != {"status", "value", "unit", "failure_reason"}:
        raise ValueError("Malformed simulated lab response")
    if result["unit"] != LAB_TESTS[test_name]["unit"]:
        raise ValueError("Unexpected simulated lab unit")
    value, reason = result["value"], result["failure_reason"]
    if result["status"] == "released":
        if type(value) not in (int, float) or not math.isfinite(value) or reason is not None:
            raise ValueError("A released result requires a finite numeric value and no failure reason")
    elif result["status"] == "failed":
        if value is not None or not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
            raise ValueError("A failed result requires no value and an explicit failure reason")
    else:
        raise ValueError("Expected a released or failed lab outcome")
