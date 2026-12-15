"""Saved charts and a readable development report; no model fitting or holdout access."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from core.urgency_reference import LABELS

DISPLAY = {
    "reference_rule": "Reference rule",
    "majority": "Majority class",
    "logistic_regression": "Logistic regression",
    "decision_tree": "Decision tree",
    "random_forest": "Random forest",
    "xgboost": "XGBoost",
}


def save_report(results, selected, provenance, config, output):
    output = Path(output)
    charts = output / "charts"
    charts.mkdir(parents=True, exist_ok=True)
    names = list(results)
    plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False})
    figure, axes = plt.subplots(1, 2, figsize=(12, 4.5), layout="constrained")
    for ax, metric, title in zip(
        axes, ("macro_f1", "critical_recall"), ("Macro-F1", "Critical recall"), strict=True
    ):
        means = [results[name]["fold_summary"][metric]["mean"] for name in names]
        errors = [results[name]["fold_summary"][metric]["sample_sd"] for name in names]
        ax.barh(
            [DISPLAY[n] for n in names],
            means,
            xerr=errors,
            color=["#4b5563" if n in ("reference_rule", "majority") else "#2563eb" for n in names],
            capsize=3,
        )
        ax.set(xlim=(0, 1.08), title=title, xlabel="Mean validation-fold score; bars show fold SD")
        ax.invert_yaxis()
        ax.grid(axis="x", alpha=0.18)
        for index, value in enumerate(means):
            ax.text(min(value + 0.02, 1.01), index, f"{value:.3f}", va="center", fontsize=9)
    figure.suptitle(f"Synthetic reference-label agreement | {config['cv_folds']}-fold development comparison")
    figure.savefig(charts / "model_comparison.png", dpi=160)
    plt.close(figure)

    figure, axes = plt.subplots(2, 3, figsize=(13, 8), layout="constrained")
    for ax, name in zip(axes.flat, names, strict=True):
        matrix = np.array(results[name]["pooled_oof"]["confusion_matrix"])
        relative = matrix / matrix.sum(axis=1, keepdims=True)
        ax.imshow(relative, cmap="Blues", vmin=0, vmax=1)
        ax.set(
            title=DISPLAY[name],
            xticks=range(4),
            xticklabels=LABELS,
            yticks=range(4),
            yticklabels=LABELS,
            xlabel="Predicted",
            ylabel="Reference label",
        )
        for row in range(4):
            for column in range(4):
                ax.text(
                    column,
                    row,
                    str(matrix[row, column]),
                    ha="center",
                    va="center",
                    color="white" if relative[row, column] > 0.5 else "black",
                    fontsize=10,
                )
    figure.suptitle("Out-of-fold confusion matrices | counts, colours normalised within each true class")
    figure.savefig(charts / "confusion_matrices.png", dpi=160)
    plt.close(figure)

    figure, ax = plt.subplots(figsize=(7, 5.5), layout="constrained")
    for name in names:
        bins = [b for b in results[name]["pooled_oof"]["calibration_bins"] if b["count"]]
        ax.plot(
            [b["confidence"] for b in bins], [b["accuracy"] for b in bins], marker="o", label=DISPLAY[name]
        )
    ax.plot([0, 1], [0, 1], color="#6b7280", linestyle="--", label="Equal confidence and accuracy")
    ax.set(
        xlim=(0, 1.02),
        ylim=(0, 1.02),
        xlabel="Mean predicted top-class probability",
        ylabel="Observed top-class accuracy",
        title="Development reliability | ten fixed bins; empty bins omitted",
    )
    ax.legend(fontsize=8, loc="lower right")
    ax.grid(alpha=0.2)
    figure.savefig(charts / "reliability.png", dpi=160)
    plt.close(figure)

    lines = [
        "# Initial model comparison: pilot_v2",
        "",
        f"Experiment: `{config['experiment_id']}`. Selected development candidate: **{DISPLAY[selected]}**.",
        "",
        f"All results below use {provenance['row_count']:,} training records and {config['cv_folds']} identical stratified validation folds. The reserved test split and all-patient audit file were not opened. Settings were fixed before this run; no tuning or calibration was performed.",
        "",
        "## Comparison",
        "",
        "Selection uses mean fold macro-F1 among the four learned candidates, then critical recall, lower log loss and name for exact ties. Fold SD measures variation across these folds and is not a confidence interval.",
        "",
        "| Method | Mean fold macro-F1 +/- SD | OOF accuracy | OOF critical recall | Critical to low/medium | OOF log loss |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for name in names:
        scores = results[name]
        pooled, summary = scores["pooled_oof"], scores["fold_summary"]
        lines.append(
            f"| {DISPLAY[name]} | {summary['macro_f1']['mean']:.4f} +/- {summary['macro_f1']['sample_sd']:.4f} | {pooled['accuracy']:.4f} | {pooled['critical_recall']:.4f} | {pooled['critical_to_low_or_medium_count']} / {int(pooled['per_class']['critical']['support'])} | {pooled['log_loss']:.4f} |"
        )
    lines += [
        "",
        "![Model comparison](charts/model_comparison.png)",
        "",
        "## Interpretation",
        "",
        "The reference rule defines the synthetic labels, so its perfect agreement is expected. Learned-model scores measure how closely each model reproduces that rule on this generated distribution. They do not establish clinical accuracy, future patient-risk prediction or superiority over the reference rule.",
        "",
        "The selected candidate has been refitted on all training records and saved with its preprocessing. Selection on these development folds can introduce optimism; the reserved test set remains available for a later frozen evaluation. The weaker candidates and their failures are retained rather than removed from the report.",
        "",
        "All probabilities are uncalibrated. `metrics.json` includes per-class metrics, pooled multiclass Brier score, top-label ECE, all bins, fold variation and batch-amortized timings. The reference rule's confidence is a one-hot encoding of its deterministic result, not estimated clinical uncertainty.",
        "",
        "![Confusion matrices](charts/confusion_matrices.png)",
        "",
        "![Reliability diagram](charts/reliability.png)",
        "",
        "## Saved outputs",
        "",
        "- `models/`: all four learned pipelines and the majority baseline, refitted on training data.",
        "- `selected_model.json`: selected model path, decision rule and selection metrics.",
        "- `oof/`: one validation prediction per training patient for each method, with explicit class-ordered probabilities.",
        "- `fold_assignments.jsonl`: shared patient-level validation-fold membership.",
        "- `reload_verification.json`: save/reload probability-equality checks on training-derived smoke cases.",
        "- `manifest.json`, `config_snapshot.json`, `data_provenance.json`, `environment.json`: provenance and completion evidence.",
        "",
        "## Next implementation stage",
        "",
        "Use the saved candidate through the validated prediction command on separate demo snapshots, then connect the Patient Risk Agent to observation events and persisted advisory alerts. The dashboard, notification routing and staff decisions are not implemented by this training command. Review whether further training-only experiments are justified before final model/evaluation freeze.",
        "",
    ]
    (output / "comparison.md").write_text("\n".join(lines), encoding="utf-8")

    card = [
        "# Development model card",
        "",
        f"Candidate: {DISPLAY[selected]}. Version: `{config['experiment_id']}:{selected}`.",
        "",
        "Intended use: local synthetic workflow development and reference-label agreement experiments. Excluded uses: clinical decisions, diagnosis, treatment or validated prediction of future patient outcomes.",
        "",
        "Inputs: the seven features documented in the label specification. A full inference snapshot must pass synthetic-population, scope, precision and timestamp checks before model prediction. Non-ready inputs yield no model class or probabilities.",
        "",
        f"Training: {provenance['row_count']:,} training records, after comparing fixed candidate settings using {config['cv_folds']} stratified folds. No held-out test evaluation or probability calibration has occurred. See comparison.md and config_snapshot.json for settings and results.",
        "",
        "Outputs: advisory class, uncalibrated class-ordered probabilities, model version, data-quality status, and separately identified reference-rule reasons. Reference-rule component scores are not explanations of the learned model's internal reasoning. Model-specific attribution is future work.",
        "",
        "Limits: generated profile mixture, rule-derived labels, narrow adult/Scale 1 scope, limited scenario diversity, complete training observations and development-only selection. Direct physiological input changes can cross score boundaries; model disagreement and higher-stakes misclassification must stay visible during future workflow evaluation.",
        "",
        "Only load trusted locally produced artifacts using the recorded environment versions. This bundle is not deployed to Streamlit or to an agent.",
        "",
    ]
    (output / "model_card.md").write_text("\n".join(card), encoding="utf-8")
