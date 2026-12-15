"""Compare fixed baseline models using training-only cross-validation; preserve the reserved test set."""

import argparse
import json
import time
from pathlib import Path

from core.ml_pipeline import (
    LEARNED,
    SELECTION,
    cross_validate,
    digest,
    environment,
    load_training_data,
    refit_and_save,
    select_candidate,
    validate_config,
    write_json,
    write_jsonl,
)
from core.ml_reporting import save_report
from core.urgency_reference import FEATURES, LABELS

ROOT = Path(__file__).resolve().parents[1]


def run(dataset, config, output, progress=print):
    output = Path(output)
    if output.exists():
        raise FileExistsError("Use a new run directory; previous experiments are preserved")
    validate_config(config)
    X, y, identifiers, provenance = load_training_data(dataset)
    output.mkdir(parents=True)
    write_json(output / "run_status.json", {"status": "running", "experiment_id": config["experiment_id"]})
    started = time.perf_counter()
    try:
        write_json(output / "config_snapshot.json", config)
        write_json(output / "data_provenance.json", provenance)
        write_json(output / "environment.json", environment())
        progress(f"Validated {len(X)} training records. Reserved test data will not be opened.")
        results, oof, folds = cross_validate(X, y, identifiers, config, progress)
        write_json(output / "metrics.json", results)
        write_jsonl(output / "fold_assignments.jsonl", folds)
        for name, p in oof.items():
            rows = [
                {
                    **identifiers[i],
                    "validation_fold": folds[i]["validation_fold"],
                    "reference_label": LABELS[int(y[i])],
                    "predicted_label": LABELS[int(p[i].argmax())],
                    "probabilities": {label: float(p[i, j]) for j, label in enumerate(LABELS)},
                }
                for i in range(len(y))
            ]
            write_jsonl(output / f"oof/{name}.jsonl", rows)
        selected = select_candidate(results)
        checks = refit_and_save(X, y, config, provenance, output, progress)
        write_json(
            output / "selected_model.json",
            {
                "name": selected,
                "relative_path": checks[selected]["relative_path"],
                "model_sha256": checks[selected]["sha256"],
                "selection_rule": SELECTION,
                "eligible_candidates": list(LEARNED),
                "selection_metrics": results[selected]["fold_summary"],
                "reserved_test_used": False,
            },
        )
        save_report(results, selected, provenance, config, output)
        write_json(
            output / "run_status.json",
            {
                "status": "completed",
                "selected_model": selected,
                "elapsed_seconds": time.perf_counter() - started,
                "reserved_test_opened": False,
            },
        )
        sources = (
            "core/ml_pipeline.py",
            "core/ml_reporting.py",
            "scripts/train_models.py",
            "scripts/predict_risk.py",
            "docs/training_protocol.md",
        )
        write_json(
            output / "manifest.json",
            {
                "status": "completed",
                "experiment_id": config["experiment_id"],
                "features": list(FEATURES),
                "class_order": list(LABELS),
                "selected_model": selected,
                "data_provenance": provenance,
                "source_hashes": {name: digest(ROOT / name) for name in sources},
                "files": {
                    p.relative_to(output).as_posix(): digest(p)
                    for p in sorted(output.rglob("*"))
                    if p.is_file()
                },
                "final_evaluation": False,
                "runtime_integrated": False,
            },
        )
        progress(f"Completed. Selected development candidate: {selected}")
        return {"selected_model": selected, "metrics": results, "training_rows": len(X)}
    except Exception as exc:
        write_json(
            output / "run_status.json",
            {"status": "failed", "error_type": type(exc).__name__, "reason": str(exc)},
        )
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=ROOT / "data/pilot_v2")
    parser.add_argument("--config", type=Path, default=ROOT / "config/training_baseline.json")
    parser.add_argument("--output", type=Path, default=ROOT / "outputs/model_training/pilot_v2_baseline_v1")
    args = parser.parse_args()
    settings = json.loads(args.config.read_text(encoding="utf-8"))
    run(args.dataset, settings, args.output, progress=lambda line: print(line, flush=True))
