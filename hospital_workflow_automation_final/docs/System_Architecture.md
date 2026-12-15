# System architecture

The prototype runs on one computer. The browser submits staff actions to Flask. SQLite stores each visit, workflow event, decision and history entry. A separate worker processes queued events, so saved requests can appear before their results.

## Runtime components

| Component | Responsibility |
| --- | --- |
| React, TypeScript and Three.js | Visit selection, staff forms, review queues, the 3D hospital and playback. The built frontend is served by Flask. |
| Flask API on 127.0.0.1:5000 | Account setup, sign-in, role-scoped reads, staff commands, simulation control and model evidence. |
| Service and storage layers | Check permissions, visit identity, request IDs and applicable revisions. Apply changes in SQLite transactions. |
| Workflow worker | Dispatch saved events to seven agents. Separate execution lanes allow current assessments to proceed alongside background jobs such as forecasts and mock lookups. |
| Simulation runner | Produce synthetic observations for a dedicated visit, using a saved seed, scenario and playback clock. |
| Local mock APIs | Provide read-only inventory checks on port 5001 and fictional policy eligibility checks on port 5002. |

The launcher starts these services and checks readiness. The default database is `data/runtime/workflow.sqlite3`. Initialisation applies the schema and migrations, including fictional policy fixtures. The database and accounts are created locally. A worker lock prevents a second worker from owning the same database.

## Agent responsibilities

| Agent | Trigger and saved outcome |
| --- | --- |
| Coordinator | Activates registrations and routes current assessments, forecasts and laboratory findings to the appropriate staff queue or update. |
| Vitals Monitoring Agent | Checks submitted readings for validity, completeness and freshness. |
| Patient Risk Agent | Processes the current assessment and eligible future-forecast requests separately. |
| Lab Results Agent | Evaluates specimen rejection and verified panel results using synthetic rules. |
| Scheduler Agent | Proposes an unreserved appointment or reports unavailability. Confirmation rechecks for conflicts. |
| Pharmacy Agent | Queries the inventory mock and saves the outcome and attempt history. |
| Insurance Agent | Queries the eligibility mock and saves the fictional policy outcome. |

## Trace a decision

1. A nurse submits an observation set against an open visit. The service records the submission and event.
2. The worker validates the readings and processes the current urgency assessment. The Coordinator routes the advisory. Eligible history can trigger a separate forecast request.
3. A staff member reviews the evidence and records a decision with a reason. Revision checks prevent an older screen from overwriting a newer decision.
4. **Patient workflow** links departmental records by visit. **Activity log** exposes the saved audit trail to authorised users. **Hospital → Live** reads the trace. Its display timing does not measure processing latency.

Laboratory release, appointment confirmation, collection, insurance case decisions and handover receipt require explicit staff actions. The insurance case workflow assigns the next step to the worker, attending doctor or assigned Insurance officer. Financial decisions and laboratory classifications do not change the model inputs.

## Model boundary

The worker loads saved artifacts under `outputs/model_training/`. The forecast loader checks model integrity, scoring source files and dependency versions. Spline V6 is the default. The legacy logistic regression profile supports manual-visit rollback. Simulation forecasts continue using Spline V6.

**Model Evaluation** reads saved aggregate evidence. The [offline training guide](../training/README.md) describes the three included synthetic datasets. The application uses the supplied fitted models independently of those datasets. See the [model evaluation](../evaluation/Model_Evaluation.md) for the two forecasting comparisons and their limitations. These synthetic results do not establish clinical performance.
