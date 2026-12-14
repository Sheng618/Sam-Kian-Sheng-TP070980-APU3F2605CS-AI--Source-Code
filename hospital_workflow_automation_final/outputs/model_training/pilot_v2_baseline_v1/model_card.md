# Development model card

Candidate: Random forest. Version: `pilot_v2_baseline_v1:random_forest`.

Intended use: local synthetic workflow development and reference-label agreement experiments. Excluded uses: clinical decisions, diagnosis, treatment or validated prediction of future patient outcomes.

Inputs: the seven features documented in the label specification. A full inference snapshot must pass synthetic-population, scope, precision and timestamp checks before model prediction. Non-ready inputs yield no model class or probabilities.

Training: 6,400 training records, after comparing fixed candidate settings using 5 stratified folds. No held-out test evaluation or probability calibration has occurred. See comparison.md and config_snapshot.json for settings and results.

Outputs: advisory class, uncalibrated class-ordered probabilities, model version, data-quality status, and separately identified reference-rule reasons. Reference-rule component scores are not explanations of the learned model's internal reasoning. Model-specific attribution is future work.

Limits: generated profile mixture, rule-derived labels, narrow adult/Scale 1 scope, limited scenario diversity, complete training observations and development-only selection. Direct physiological input changes can cross score boundaries; model disagreement and higher-stakes misclassification must stay visible during future workflow evaluation.

Only load trusted locally produced artifacts using the recorded environment versions. This bundle is not deployed to Streamlit or to an agent.
