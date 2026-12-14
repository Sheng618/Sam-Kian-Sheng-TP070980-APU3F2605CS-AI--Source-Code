# System test results

**FYP release candidate v1.0.0-rc.2 · Windows x64 · 15 December 2026**

## Chapter 5 software tests

**All 52 cases passed across 13 modules on 14 December 2026.** The results in Section 5.3.1 of the FYP report cover unit, component and integration checks using synthetic records. Each module has four cases. The count includes each case ID once, even when more than one check supports it.

Open the [case index](Chapter_5_Case_Index.csv) to compare the input, expected result and observed result for each case. To inspect the supporting files, extract the [original Chapter 5 evidence archive](Chapter_5_Test_Evidence.zip) separately and follow the paths in the Evidence column. The index also appears inside the archive as `Case index.csv`.

| Case IDs | Module | What the cases checked | Evidence folder |
| --- | --- | --- | --- |
| TC01–TC04 | Authentication and access control | Sign-in, role permissions and account creation | `admin/` |
| TC05–TC08 | Patient registration and visits | New visits, invalid names and duplicate registration | `admin/` |
| TC09–TC12 | Dashboard and playback | Visit isolation, urgency filters and duplicate updates | `ui/` |
| TC13–TC16 | Vital signs and simulation | Invalid, missing and stale readings, plus simulation startup | `clinical/` |
| TC17–TC20 | Current urgency prediction | Reference scores, saved Random Forest and model fallback | `clinical/` |
| TC21–TC24 | Deterioration forecasting | Insufficient history, the review threshold and duplicate warnings | `clinical/` |
| TC25–TC28 | Alert review and decisions | Ownership, confirmation and override reasons | `clinical/` |
| TC29–TC32 | Laboratory management | Specimen collection, recollection, verification and release | `departments/` |
| TC33–TC36 | Appointment scheduling | Slot proposals, conflicting bookings and priority approval | `departments/` |
| TC37–TC40 | Staff handover | Stale drafts, transfer of responsibility and task completion | `departments/` |
| TC41–TC44 | Pharmacy and collection | Stock availability, collection and invalid transitions | `departments/` |
| TC45–TC48 | Insurance and claims | Eligibility, guarantee letters, exclusions and settlement | `admin/` |
| TC49–TC52 | Agent coordination and audit | Event replay, rollback, retry and decision logs | `admin/` |

For example, TC22–TC24 used fixed forecast scores. A score of 44.4% left the review queue unchanged. At 44.5% the system opened one review. A subsequent 47% score left that review open and suppressed a duplicate. The files `clinical/TC22.json` through `clinical/TC24.json` record those outcomes. See [model evaluation](Model_Evaluation.md) for forecast sensitivity and false warnings.

The archive preserves the original test code, observations and runner reports. Its `Read me.txt` describes the development checkout and test dependencies required for a rerun. The smaller demonstration repository omits those dependencies. The additional component check for TC16 and the supporting regression checks do not increase the Chapter 5 total.

## Release verification

The following checks ran on 13–14 December 2026 for `v1.0.0-rc.1`. The development project ran the full regression suites. Separate checks exercised a fresh local Git checkout with a new Python environment, a clean npm installation and disposable SQLite databases. The application and model files are unchanged in this revision.

### Regression and build checks

| Check | Result |
| --- | --- |
| Backend regression suite | 2,189 passed. The main environment skipped 14 optional TensorFlow tests. |
| Optional research checks | All 14 skipped tests passed in the separate research environment. Keras emitted 378 NumPy deprecation warnings. The release does not depend on TensorFlow or Keras. |
| Frontend regression suite | 247 passed across 22 files |
| Python lint | Ruff passed for the application, scripts and tests |
| Dependencies | Python 3.14.6 with all 25 locked packages matched. The package consistency check passed. |
| Production frontend | Both builds passed. All eight files matched byte for byte, including the case index and four case traces. |

### Independent workflow checks

| Scenario | Observed result |
| --- | --- |
| Startup and shutdown | The launcher started the application, worker, live monitor and two mock APIs. All five stopped and the three local ports were released. A damaged Spline package failed its checksum before database creation. |
| Account setup | Chromium completed first administrator setup and sign-in. The setup endpoint then reported that initial setup was complete. |
| Hospital map | The WebGL scene rendered. Recorded playback advanced through all four cases. Live playback showed a newly saved change to the registered visit. |
| Registration and staff review | A submitted synthetic observation produced a Critical Random Forest prediction. A nurse recorded a High staff priority. The saved advisory and staff decision remained distinct. |
| Scheduling | A scheduler confirmed an appointment. Replaying the booking request did not create a duplicate. |
| Laboratory | A nurse could not verify the result. An administrator released the glucose result after specimen processing. |
| Pharmacy | The local HTTP mock returned availability. Staff completed the collection workflow. |
| Insurance | Eligibility and claim processing succeeded. The assigned doctor and Insurance officer completed a Guarantee Letter case. Of MYR 300.00 billed, MYR 270.00 was approved and MYR 30.00 assigned to the patient. |
| Handover | The recipient acknowledged the handover, completed the task and closed the handover. |
| Persistence | Schema version 24, successful SQLite integrity check and zero foreign-key violations. |
| Model evaluation | The API returned aggregate evidence for three runs. Chromium displayed Random Forest macro-F1, the Spline threshold and the saved forecast benchmark values. |
| Simulation | The application displayed a live trend and accepted pause, resume and stop. A separate run under the manual legacy profile retained Spline V6 at 44.5% for simulation. |

The department journey used seven accounts across six roles, a synchronous worker and real loopback mock APIs. The browser checks used the launcher and its separate worker. The department checks verified service behaviour. They do not constitute a manual walkthrough of every role and screen.

### Model checks

- The supplied complete example returned Medium urgency. The missing-data example returned no class. The legacy logistic regression package loaded and produced a score for an eligible history.
- Five visits used the packaged models. One reading yielded insufficient history. A stable history yielded a score of 0.46% without a review. Existing High and Critical states were ineligible for a first-event forecast. A separate Low case scored 52.52% and opened a forecast review.
- Two controlled threshold checks used injected scores. Exactly 0.445 opened a review. The closest representable value below 0.445 did not. These two checks test routing logic.

## Scope and limitations

The earlier 93-case workbook was a separate test plan. Its cases remain unexecuted and do not contribute to the Chapter 5 total.

Section 5.3.2 describes the user acceptance testing plan. Participant feedback remains outstanding. Automated run times measure software execution only. The evidence does not establish usability, staff acceptance, operational time savings or clinical effectiveness.
