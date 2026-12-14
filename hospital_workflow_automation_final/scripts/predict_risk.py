"""Run a saved local development pipeline on a full synthetic snapshot, without changing the app."""

import argparse
import json
from pathlib import Path

from core.ml_pipeline import LEARNED, digest, load_bundle, predict_snapshot

ROOT = Path(__file__).resolve().parents[1]


def predict_from_run(run_dir, snapshot):
    run_dir = Path(run_dir)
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
    if (
        digest(model_path) != selected["model_sha256"]
        or digest(model_path) != manifest["files"][selected["relative_path"]]
    ):
        raise ValueError("Model checksum mismatch")
    bundle = load_bundle(model_path)
    return predict_snapshot(bundle, snapshot)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=ROOT / "outputs/model_training/pilot_v2_baseline_v1")
    parser.add_argument(
        "--input", type=Path, required=True, help="One full synthetic snapshot as a JSON object"
    )
    args = parser.parse_args()
    try:
        snapshot = json.loads(args.input.read_text(encoding="utf-8"))
        result = predict_from_run(args.run, snapshot)
    except Exception as exc:  # noqa: BLE001 -- CLI boundary reports a structured error and exits nonzero.
        result = {
            "prediction_status": "error",
            "urgency_label": None,
            "probabilities": None,
            "error_type": type(exc).__name__,
            "reason": str(exc),
        }
        print(json.dumps(result, indent=2, allow_nan=False))
        raise SystemExit(1) from None
    print(json.dumps(result, indent=2, allow_nan=False))
