# Demonstration guide

Start the system using [Installation](Installation.md). Create an **Administrator** and a **Nurse** for the main journey. For the separate insurance example, also create a **Doctor** and an **Insurance** account. Use different browser profiles or sign out between roles. [Staff user guide](User_Guide.md) explains account creation.

## 1. Orient the examiner

As Administrator, open **Hospital → Recorded** and play **Urgent review and handover**. Step through the saved evidence. Switch to **Live** to show the local database. A fresh database may have no activity. In **ML process**, check the worker status and default Spline V6 profile.

## 2. Register and review a synthetic visit

As Nurse, open **Patients**. Enter `SYN-DEMO-001`, `Synthetic Demo Patient` and age 45. Select **Save registration**. Use a different ID on repeat runs. Wait for activation and select the new visit.

Open **Observations → Enter observations**. Use the following fictional test inputs with valid statuses and reading age zero. Submit the first set, wait for processing and inspect **History**. Choose **New observation set** before entering the second set.

| Input | First set | Second set |
| --- | --- | --- |
| Respiratory rate, breaths/min | 16 | 30 |
| SpO₂, % | 98 | 90 |
| Systolic blood pressure, mmHg | 120 | 80 |
| Heart rate, beats/min | 80 | 140 |
| Temperature, °C | 37.0 | 39.1 |
| Consciousness | Alert | New confusion |
| Supplemental oxygen | Off | On |

In **Alerts & review**, open the latest urgent advisory. Show the model and reference evidence. Choose **Acknowledge and take ownership**, then **Review latest record**. Select **Confirm recommendation**, enter a reason and choose **Save staff decision**. In **History**, identify the saved decision and staff member.

## 3. Coordinate departments

Keep the same visit selected across accounts. Wait for each transition to appear and use **Review latest record** when prompted.

| Workspace | Staff actions | Evidence to inspect |
| --- | --- | --- |
| Scheduling | As Nurse, open **Availability**, choose a free future slot and request a proposal with a reason. Under **Appointments & decisions**, choose **Confirm this booking** and save the decision. | The proposed slot becomes a confirmed appointment. |
| Laboratory | As Nurse, use **Request lab test** to submit a routine Blood Glucose panel. Open **Requests** and collect the specimen. As Administrator, accept it and start processing. Choose **Normal**, generate sample results, review the values, submit for verification and select **Verify & Release**. | The released result retains the specimen, measurements and verifier. |
| Pharmacy | As Nurse, use **Request availability** for one unit of `MED-DEMO-A` in the normal scenario. Inspect **Results & history**. Under **Authorised request**, enter a unique fictional reference and confirm authorisation. As Administrator, use **Collection status** to start preparation, mark ready and confirm collection with a fictional collector reference. | Inventory and collection have separate histories. The mock stock remains unchanged. |
| Handovers | As Nurse, open **Handovers → Create handover**. Choose the Administrator as recipient, add a summary and one task such as “Check the appointment entry”. As Administrator, open **Handovers & progress → Incoming**, acknowledge, perform the check and complete the task. Resolve any outstanding required reviews before finishing. | The handover records the outgoing and receiving owners, receipt and task completion. |

Return to **Patient workflow** to review the linked visit. As Administrator, open **Activity log** and locate a saved action from the demonstration.

## 4. Follow a separate insurance case

1. As Insurance, open **Insurance → Cases → Generate sample case**. Keep **Before admission**, today's planned date and `SYN-POL-000`. Select the attending doctor, verify the synthetic identity and open the case. Record the generated ID.
2. As the assigned Doctor, open that case after policy verification. Choose **Fill sample fields**, review the `PROC-A` estimate of MYR 300.00 and supporting reference, then submit and finalise the assessment.
3. As the same Insurance officer, submit the Guarantee Letter request, await the policy check and review the decision. For the approved example, record the reason, explain the coverage and record the witnessed patient choice when prompted. Choose **Register first visit** at admission.
4. As Doctor, record treatment completion. As Insurance, prepare and submit the itemised claim, review the reconciled amounts and confirm the decision. Check the settlement and timeline under **Results & history**. With the standard unchanged sample and sufficient cover, the expected split is MYR 270.00 approved and MYR 30.00 patient responsibility.

## 5. Show the forecast separately

Use **Observations → Live simulation** as Nurse or Administrator. Choose **High**, **Gradual change** and **10×**, then **New random run**. Inspect the generated visit, trend and saved assessments. Pause to inspect **Forecasts** and **ML process → Patient Inference**. Stop the run when finished.

The earlier manual visit has already reached a High or Critical reference state. Use the new simulation to explain how a first-event forecast differs from current urgency. A random trajectory may have no advance warning. Report the actual result. End with **ML process → Model Evaluation** and distinguish synthetic model evidence from observed workflow behaviour.
