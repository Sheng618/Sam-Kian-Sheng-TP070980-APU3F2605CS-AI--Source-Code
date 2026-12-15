"""Run the prespecified, patient-grouped synthetic future-warning development experiment."""

import argparse
import json
import time
from pathlib import Path

import numpy as np

from core.forecast_features import ENDPOINT_VERSION, FEATURE_VERSION, TEMPORAL_FEATURES
from core.forecast_pipeline import (
    CALIBRATION,
    ROOT,
    SELECTION,
    TEMPORAL_CANDIDATES,
    build_pipelines,
    cross_validate,
    digest,
    environment,
    fit_checked,
    load_bundle,
    load_development,
    probabilities,
    save_bundle,
    select_candidate,
    validate_config,
    write_json,
    write_jsonl,
)


def save_report(results, selected, provenance, config, output):
    lines = [
        "# Synthetic future-warning development comparison",
        "",
        (
            "This experiment forecasts a first simulated high/critical reference state within 30 minutes. "
            "It does not predict validated clinical deterioration. All results below use development-only "
            "out-of-fold predictions; both reserved test populations remain unopened by this command."
        ),
        "",
        (
            f"Development: {provenance['development_rows']:,} eligible windows from "
            f"{provenance['development_patients']} patients contributing windows. Three identical patient-grouped "
            "folds are shared by every method. Preprocessing and model fitting use the training fold only."
        ),
        "",
        "| Method | Mean fold AP | Brier | Recall at 0.5 | Event sensitivity | False alerts / eligible hour | Median lead (minutes) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]

    def display(value):
        return "N/A" if value is None else f"{value:.4f}"

    for name, result in results.items():
        fold, pooled, episodes = result["fold_summary"], result["pooled_oof"], result["episodes"]
        lines.append(
            f"| {name} | {display(fold['average_precision']['mean'])} | {display(pooled['brier'])} | "
            f"{display(pooled['recall'])} | {display(episodes['event_sensitivity'])} | "
            f"{display(episodes['false_alerts_per_eligible_patient_hour'])} | "
            f"{display(episodes['median_detected_event_lead_minutes'])} |"
        )
    selected_ap = results[selected]["fold_summary"]["average_precision"]["mean"]
    snapshot_ap = results["snapshot_random_forest"]["fold_summary"]["average_precision"]["mean"]
    lines.extend(
        [
            "",
            (
                f"Provisional temporal candidate: **{selected}**, selected using {SELECTION}. "
                "Snapshot-only Random Forest is a comparator, not an eligible temporal candidate."
            ),
            (
                f"The selected candidate's mean fold AP minus snapshot Random Forest's mean fold AP is "
                f"{selected_ap - snapshot_ap:+.4f}. This descriptive difference is not a statistical or clinical superiority claim."
            ),
            "",
            "## Interpretation and policy",
            "",
            (
                "The threshold is fixed at 0.5 before results. The linear trend method emits a binary alert; "
                "its output is not a probability and therefore has no Brier/log-loss/calibration value. "
                "At-risk exposure is the count of eligible five-minute prediction windows multiplied by five minutes, "
                "not total hospital follow-up. Repeated positive windows refer to one incident event per encounter. "
                "Event sensitivity includes only events with at least one eligible positive window. A 30-minute "
                "cooldown is applied per encounter; a false alert is an emitted alert without an event in its own forecast horizon. "
                "Lead time is calculated only for detected events and is not comparable without considering alert burden and misses."
            ),
            "",
            "This fixed offline cooldown is a policy simulation. The runtime also suppresses duplicate active staff-review requests; its alert count can differ while a request remains open. Offline episode metrics do not measure staff acknowledgement or runtime service latency.",
            "",
            f"Population composition and eligible event counts are preserved from the dataset manifest in `data_provenance.json`: {json.dumps(provenance['development_population_summary'], sort_keys=True)}.",
            "",
            (
                f"`metrics.json` includes calibration bins, fold dispersion, and {config['bootstrap_replicates']} "
                "patient-bootstrap replicates with 95% percentile intervals. The bootstrap resamples patients and "
                "their full OOF histories without refitting models; it does not capture model-selection uncertainty. "
                "This small bootstrap is a feasibility estimate. No matched-alert-burden superiority analysis was performed."
            ),
            "",
            "## Limitations",
            "",
            (
                "Probabilities are uncalibrated, simulator-dependent advisory scores. Random patient grouping is "
                "internal development evaluation, not temporal, external, prospective or clinical validation. "
                "No interventions are simulated; observed threshold crossings are not independently adjudicated outcomes. "
                "Simulator regimes and model settings were fixed before this comparison. The reserved test set remains "
                "for a later prespecified evaluation; a separate simulator-regime stress test is still needed."
            ),
            "",
        ]
    )
    (output / "comparison.md").write_text("\n".join(lines), encoding="utf-8")
    card = [
        "# Provisional synthetic forecasting model card",
        "",
        f"- Model: `{selected}`",
        f"- Experiment: `{config['experiment_id']}`",
        f"- Endpoint: `{ENDPOINT_VERSION}`",
        f"- Feature version: `{FEATURE_VERSION}` ({len(TEMPORAL_FEATURES)} columns)",
        "- Intended use: simulated, advisory staff-review requests for eligible adults with sufficient physiological history.",
        "- Current high/critical urgency is handled by the existing current-state workflow; forecasts cannot lower it.",
        "- Feature sources: the seven physiological inputs and derived 30-minute history. No lab or workflow inputs.",
        "- Excluded uses: clinical decisions, autonomous treatment, real-patient outcome prediction, and claims of clinical validity.",
        f"- Probability interpretation: {CALIBRATION}. Threshold 0.5 is a simulation policy, not a clinical action threshold.",
        "- Training: all eligible development windows after patient-grouped candidate comparison; reserved data unopened.",
        "- Missing, invalid, stale, out-of-scope, insufficient-history and model-error cases return a null probability with an explicit status.",
        "- Artifact: trusted local joblib only. Checksum detects accidental changes, not maliciously replaced models.",
        "- Loading checks feature/endpoint/source versions and installed package versions; incompatible artifacts fail visibly.",
        "- Evidence and limitations: see comparison.md, metrics.json, data_provenance.json and reload_check.json.",
        "",
    ]
    (output / "model_card.md").write_text("\n".join(card), encoding="utf-8")


def run(dataset, config, output, progress=print):
    output = Path(output)
    if output.exists():
        raise FileExistsError("Use a new output directory; preserve previous experiments")
    validate_config(config)
    X, y, rows, provenance = load_development(dataset)
    output.mkdir(parents=True)
    started = time.perf_counter()
    write_json(output / "run_status.json", {"status": "running", "experiment_id": config["experiment_id"]})
    try:
        write_json(output / "config_snapshot.json", config)
        write_json(output / "data_provenance.json", provenance)
        write_json(output / "environment.json", environment())
        progress(f"Validated {len(X)} development windows; no reserved content opened.")
        results, predictions, folds = cross_validate(X, y, rows, config, progress)
        write_json(output / "metrics.json", results)
        write_jsonl(output / "fold_assignments.jsonl", folds)
        for name, values in predictions.items():
            write_jsonl(
                output / "oof" / f"{name}.jsonl",
                [
                    {
                        **folds[i],
                        "target": int(y[i]),
                        "event_at": row["event_at"],
                        "episode_id": row["episode_id"],
                        "score": float(values[i]),
                        "score_kind": results[name]["pooled_oof"]["score_kind"],
                    }
                    for i, row in enumerate(rows)
                ],
            )
        selected = select_candidate(results)
        model = fit_checked(build_pipelines(config)[selected], X, y)
        path = output / "selected_model.joblib"
        save_bundle(path, model, selected, config, provenance)
        expected = probabilities(model, X)
        actual = probabilities(load_bundle(path)["pipeline"], X)
        if not np.array_equal(expected, actual):
            raise RuntimeError("Saved/reloaded forecast probabilities differ")
        write_json(
            output / "reload_check.json",
            {
                "identical_probabilities": True,
                "development_windows_checked": len(X),
                "max_absolute_difference": float(np.max(np.abs(expected - actual))),
                "model_sha256": digest(path),
            },
        )
        write_json(
            output / "selected_model.json",
            {
                "name": selected,
                "relative_path": path.name,
                "model_sha256": digest(path),
                "selection_rule": SELECTION,
                "eligible_candidates": list(TEMPORAL_CANDIDATES),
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
        write_json(
            output / "manifest.json",
            {
                "status": "completed",
                "experiment_id": config["experiment_id"],
                "features": list(TEMPORAL_FEATURES),
                "endpoint_version": ENDPOINT_VERSION,
                "feature_version": FEATURE_VERSION,
                "selected_model": selected,
                "data_provenance": provenance,
                "final_evaluation": False,
                "source_hashes": {
                    name: digest(ROOT / name)
                    for name in (
                        "core/forecast_pipeline.py",
                        "core/forecast_features.py",
                        "core/urgency_reference.py",
                        "scripts/train_forecast_models.py",
                        "docs/forecast_protocol.md",
                        "config/forecast_training.json",
                    )
                },
                "files": {
                    p.relative_to(output).as_posix(): digest(p)
                    for p in sorted(output.rglob("*"))
                    if p.is_file()
                },
            },
        )
        progress(f"Completed: provisional temporal candidate {selected}.")
        return {"selected_model": selected, "metrics": results, "development_windows": len(X)}
    except Exception as exc:
        write_json(
            output / "run_status.json",
            {"status": "failed", "error_type": type(exc).__name__, "reason": str(exc)},
        )
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=ROOT / "data/forecast_v1")
    parser.add_argument("--config", type=Path, default=ROOT / "config/forecast_training.json")
    parser.add_argument("--output", type=Path, default=ROOT / "outputs/model_training/forecast_v1")
    args = parser.parse_args()
    run(
        args.dataset,
        json.loads(args.config.read_text(encoding="utf-8")),
        args.output,
        progress=lambda line: print(line, flush=True),
    )


if __name__ == "__main__":
    main()
