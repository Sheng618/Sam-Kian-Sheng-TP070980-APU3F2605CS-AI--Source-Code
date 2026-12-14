# Staff user guide

Use fictional identities and readings throughout this prototype. For a guided example, follow the [demonstration](Demonstration_Guide.md).

## Accounts and access

After [installation](Installation.md), open <http://127.0.0.1:5000>. On an empty installation, choose **Create administrator** after entering a username and a password of at least 12 characters. Sign in with that account. To add staff, sign out and use **Create account** on the sign-in screen. Choose a role, enter the new credentials and supply administrator credentials to authorise creation.

Use separate browser profiles for simultaneous sign-ins. Tabs in the same profile share the session. Save work before signing out, as signing out clears local drafts.

| Role | Responsibilities |
| --- | --- |
| Administrator | Create accounts, operate the main workspaces, process and release laboratory results, inspect the audit log and retry failed tasks. |
| Nurse | Register visits, enter observations, review alerts, collect specimens, request departmental work and exchange handovers. |
| Scheduler | Review availability, propose appointments and record booking decisions. |
| Pharmacy | Check simulated stock and record preparation, readiness and collection. |
| Insurance | Manage assigned cases, review Guarantee Letter (GL) requests and settle claims. |
| Doctor | Complete assessments and record treatment completion for assigned insurance cases. |
| Insurer Assessor | Inspect applicable historical closed cases. New cases use the assigned Insurance officer. |
| Viewer | Inspect shared records without changing workflow state. |

## Work with a visit

1. In **Patients**, enter a unique patient ID, synthetic display name and age. Choose **Save registration**. Wait for activation, then confirm the patient and visit in **Patient visit**. For an existing patient, select their record and use **Start visit** when a return visit is needed.
2. Open **Observations → Enter observations**. Check age, reading status and units before submitting. Start a **New observation set** for each subsequent submission. A missing input can leave the assessment unavailable.
3. In **Review inbox**, inspect the source evidence, choose an available decision and record the reason. **Observations → Alerts & review** also supports taking ownership before a decision. Only the owner can decide an acknowledged alert.
4. Use **Patient workflow** to inspect linked records and open work for the visit. Check the visit ID again after switching users. Scheduling uses Malaysia time (MYT, UTC+8).
5. In **Handovers**, review a prepared draft or create a manual handover. The named recipient acknowledges receipt and completes pending tasks and required reviews before finishing. A draft alone leaves responsibility unchanged.

## Read the models and simulation

**ML process** shows saved patient inference, prediction history and model evaluation. Random Forest classifies current urgency. The advisory also uses reference rules. Staff record the final workflow decision.

**Forecasts** estimates a first High or Critical reference state within 30 minutes. The default Spline V6 review threshold is 44.5%. A score is an uncalibrated synthetic model output. Check the prediction time, eligibility and expiry before interpreting it. Recording a forecast review leaves current urgency unchanged.

**Hospital → Recorded** plays bundled examples. **Live** displays saved activity. To generate new observations, use **Observations → Live simulation** as a nurse or administrator. The run creates its own patient and visit. Use **Stop run** before starting another. Manual observations require a separate, non-simulation visit.

## When a result is missing

- Confirm the selected visit, date range and active filters. A different role may see fewer records or actions.
- Allow the worker to finish. The visible workspace normally refreshes about every two seconds. If another user changed the record, choose **Review latest record** and recheck the evidence.
- For a pending assessment, inspect worker status in **ML process**. An administrator can inspect failed events in **Activity log**. Check service availability before retrying. A recorded unavailable result can be a valid outcome.
