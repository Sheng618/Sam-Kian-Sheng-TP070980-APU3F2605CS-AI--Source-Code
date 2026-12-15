# Hospital Workflow Automation

**FYP submission · v1.0.0-rc.2 with training data and scripts · Windows x64**

Follow a synthetic patient visit from registration to a staff decision, then trace the work across departments. Seven software agents process saved requests. Staff retain responsibility for review, confirmation and release. This prototype uses fictional records and local mock services. It has no clinical deployment or validation.

## Run the demonstration

1. Follow [Installation](docs/Installation.md) to set up Python 3.14.6 and build the React frontend.
2. From the repository root, run `.\.venv\Scripts\python.exe -m scripts.start_system`. Open <http://127.0.0.1:5000> and create the first administrator.
3. For a short introduction, open **Hospital → Recorded → Urgent review and handover**. For an interactive visit, follow the [demonstration guide](docs/Demonstration_Guide.md).

## Guide for assessment

| Question | Where to look |
| --- | --- |
| Which staff member can perform each action? | [Staff roles and workflows](docs/User_Guide.md) |
| How does a request become a saved decision? | [System architecture](docs/System_Architecture.md) |
| How can I retrain the three supplied models? | [Training datasets, scripts and commands](training/README.md) |
| What do the scores and comparisons mean? | [Model evaluation](evaluation/Model_Evaluation.md) |
| What did the software tests cover? | [System test results and limitations](evaluation/System_Test_Results.md) |
| Where can I check a Chapter 5 result? | [Case index (CSV)](evaluation/Chapter_5_Case_Index.csv) and [original test evidence (ZIP)](evaluation/Chapter_5_Test_Evidence.zip) |

**Chapter 5.** All 52 software cases across 13 modules passed on synthetic data. The case index pairs expected and observed results with the supporting files. The evidence archive is for review. You can run the demonstration without extracting it. Section 5.3.2 of the FYP report covers the separate three-person user acceptance test.

**Offline training.** This submission includes the original synthetic training records, forecast development windows, fold assignments for Spline V6 and training programs. The application and fitted models are unchanged from the rc.2 release. Training is optional and writes to a separate folder. The original research manifests also describe reserved partitions and other research files that are excluded here.

**Reproducibility.** The release uses the reviewed working tree based on `ed4dacc3b7733f8eb72302b0e716e4bf1a8f0323`, including the subsequent score-label changes. [File checksums](SHA256SUMS.txt) identify the exact delivered files, excluding the checksum list itself. No existing accounts, patient database or installed dependencies are included.
