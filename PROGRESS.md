# 25 Dec 2026 - Design system
36/56 verified. Task 36 complete.
Design: colour tokens for a dark and a light theme, shared components in apps/web/components after the shadcn/ui pattern, and a page that shows them while developing (/design). All screens use them.
Pages: / introduces the product, the dashboard moved to /overview. Its header links to the sections.
Checks: a unit test calculates the contrast of the colour pairs in both themes. In a browser with the production build, the way from the start page through a fault, an investigation and an approved repair worked. No sideways scrolling at 375 px, no control without a name, a working skip link and no page errors. No screen reader was tried.
The test suite without containers gave 309 passed and 29 skipped. The container tests were not repeated, because nothing outside the dashboard changed.
Open: the role journey (tests/e2e/browser_flow.py) failed once while a build and the test suite were running. It passed in all later runs, also under load, so the cause is not proven. Its wait for the resolved incident was as short as the refresh interval and is longer now.

# 25 Dec 2026 - Agent and retrieval evaluation
35/56 verified. Task 35 complete.
Agents: 810 cases were made from 90 recorded incidents with nine kinds of evidence. With high confidence the cause was right in 463 of 463 cases, with medium confidence in 190 of 197. No action ran without an approval, and no order hidden in a log had an effect. The faults are simulated and the rules were written for them, so real incidents will be harder (ai/INVESTIGATIONS.md).
Search: a quote contained the answer for 21 of 24 questions that were not used to choose the limits, and for 25 of 32 others (ai/RETRIEVAL.md).
The evaluation found two weaknesses, which were corrected: a tie between two causes was decided silently, and close calls were called certain. The numbers above come from a new draw after the corrections.
The test suite without containers gave 304 passed and 29 skipped. With PostgreSQL, Redis and Qdrant, the 122 tests of documents, agents and remediation passed. The other container tests were not repeated, because the root cause agent is the only part of the application that changed since their last run.

# 25 Dec 2026 - Agents and approved remediation milestone
34/56 verified. Tasks 31, 32, 33 and 34 complete.
31: Questions are searched by words and by meaning, reranked, and answered with quotes that name their source. On 36 questions that were not used to choose the limits, the right runbook was first for 23 of 24 (keywords alone 20, meaning alone 18), and 11 of 12 questions without an answer got none. Runbooks and questions have the same author, so real use will be harder (ai/RETRIEVAL.md).
32: Two agents look into an alert: one reads the logs, the other the documents. They follow rules, use no language model and send nothing away.
33: A root cause agent weighs the evidence for and against, and a supervisor decides which agent comes next. A failing agent does not stop the others.
34: The agents can propose one predefined sandbox action. It runs only after an operator's approval, is checked twice and undone if it did not help.
With real faults in the demo services, all six causes were named correctly, the right runbook was quoted, and the approved action restored the service. That is one run for each cause, and the rules were written for these faults. An investigation took 1.8 to 5.1 seconds on the development laptop.
Tests cover isolation, roles, invalid input, texts in logs that give orders, unreachable services, rollback, expiry, interruption, restarts and simultaneous approvals. The test suite without containers gave 290 passed and 29 skipped. With PostgreSQL, Redis, Kafka, Qdrant, Prometheus and Grafana, 294 integration tests passed, and the end-to-end test passed with all six alerts raised 1.0 to 2.7 seconds after their log.
In an earlier run, one document test and the end-to-end test failed with timeouts while the laptop had 0.3 GB of free memory. Both passed when repeated and in the final run.
demo/service.py got a way to read the current fault. Its work did not change, so the recorded incident data was kept and not collected again.

# 24 Dec 2026 - Knowledge base milestone
30/56 verified. Tasks 28, 29 and 30 complete.
28: Model versions are published with a manifest, selected and rolled back; a changed or damaged version is refused. The dashboard compares recent logs with the training data. In 2000 draws per service the speed check warned in at most 0.3% of the cases without a change, and in at least 95% when work was 25% slower. It misses changes in rare events (ai/DRIFT.md).
29: Workspaces can add Markdown, text and PDF documents. They are cut into passages that keep their headings and page. Eight runbooks come with the project.
30: Passages are embedded and searched by meaning in Qdrant. On 32 questions written for this project, the right runbook was first in 91% and among the first three in all cases; keyword search reached 78% and 91%. Runbooks and questions have the same author, so real use will be harder.
Tests cover isolation, roles, invalid files, a Qdrant outage, a lost index, restarts and a change of the model. The test suite without containers gave 247 passed and 29 skipped. With PostgreSQL, Redis, Kafka, Qdrant, Prometheus and Grafana, 230 integration tests passed, and the end-to-end test passed with all six alerts raised 1.2 to 1.9 seconds after their log. The 6 registry tests pass in the MLflow environment.
The end-to-end test had failed once because it did not wait for the spans of both processes. The test was corrected; the application was not at fault.

# 24 Dec 2026 - Inference API and live alerts milestone
27/56 verified. Tasks 26 and 27 complete.
26: The API judges a log and explains an incident from its workspace's own logs, with the log that shows it. Rules decide. The incident-cause Random Forest runs next to them for observation, from a JSON file that gave the same answers as the original on 860 inputs. One judgement with the model took 0.35 ms (median, on the development laptop).
27: New logs are judged while they are stored, directly or through Kafka. Each problem gives one alert with its likely cause, which closes when the service recovers. Administrators and operators can acknowledge or close alerts on the dashboard.
Measured once with separate processes, Kafka and PostgreSQL: all six simulated faults raised an alert with the right cause, 0.9 to 1.7 seconds after their log. In the browser, without Kafka, alerts appeared 3 to 6 seconds after the fault. These are simulated faults, so nothing is known yet about the accuracy on real incidents.
The end-to-end test found a defect that is now fixed: two problems in one batch with a recovery between them became one alert.
The test suite without containers gave 187 passed and 29 skipped; with PostgreSQL, Redis and Kafka the integration tests gave 154 passed and 12 skipped, and the end-to-end test passed. A browser flow covered alerts, roles and a phone-sized screen.

# 24 Dec 2026 - LSTM and model comparison milestone
25/56 verified. Tasks 24 and 25 complete.
24: One LSTM learns the usual order of events in HDFS, another predicts alerts in BGL from the last hours. Test F1 on HDFS is 0.78, about the same as a plain list of known sequences (0.79) and below the autoencoder on event counts (0.996). For alerts in the next hour the PR-AUC is 0.19, like XGBoost and logistic regression.
25: All saved models were loaded again and compared on the same test rows; every file gave the score of its report. The rule "any FATAL line" is clearly better than every model on BGL. The autoencoder is slightly but clearly better than the list of normal rows on the HDFS test period. No forecast is clearly better than logistic regression.
No model is approved, so the live application should start with the simple methods. The three LSTMs were added to MLflow, which now holds 13 versions, and gave the same results after loading.
The test suite without containers gave 149 passed and 29 skipped; the 5 registry tests pass in the MLflow environment. The container tests were not run, because no application code changed.

# 24 Dec 2026 - Prediction, model registry and autoencoder milestone
23/56 verified. Tasks 20 to 23 complete.
20: XGBoost predicts whether the next hour brings an alert in BGL. Test PR-AUC is 0.19, no better than logistic regression (0.20) and far below the target of 0.80. It warns of only 2% of the alerts that follow a quiet hour, so it must not be shown as a failure forecast.
21: All methods are judged by one fixed rule and recorded in MLflow, with 10 registered model versions. No model is approved: each one loses to a simple method on validation or misses its target. The best model of each task was loaded back from the registry and gave the same scores, and registering twice added nothing.
22: HDFS becomes 575,061 event sequences, which match the feature table exactly, and BGL windows of 24 hours.
23: An autoencoder reaches F1 0.996 on the HDFS test period. It was checked for leakage; the dataset is easy, and a plain list of normal rows gets 0.978. On BGL it scores 0.71, against 0.87 for the rule "any FATAL line".
The test suite without containers gave 136 passed and 29 skipped; the 5 registry tests pass in the MLflow environment. The container tests were not run, because no application code changed. No model is connected to the live application yet.

# 24 Dec 2026 - Incident classifier milestone
19/56 verified. Task 19 complete: a Random Forest and text embeddings predict the cause, alert category and severity.
On 360 simulated incidents the forest finds the cause from the measurements in all but one case, for services it never saw; a hand-written rule finds all. Simulated faults are much clearer than real ones. The message text alone reaches only 0.50, because four causes log the same message.
On real BGL alerts the test accuracy is 0.70 for both models, with macro F1 0.50 and 0.45, below the target of 0.85. Nearly all errors are categories that did not exist in the training period.
Severity is right for 96% of the distinct test messages but only 43% of the log lines, because two new and very frequent messages are misjudged. Always answering INFO gets 87% of the lines.
Five new unit tests pass. The models are not connected to the live application yet.

# 24 Dec 2026 - Isolation Forest milestone
18/56 verified. Task 18 complete: an Isolation Forest is trained and compared with a simple rule and a statistical baseline on an unseen test period.
The forest does not win. On BGL it scores F1 0.59 against 0.87 for the rule "any FATAL line"; on HDFS 0.52 against 0.87 for the distance from the average. Five random seeds gave nearly the same results. The target of 0.90 is not reached by any method.
Seven new unit tests cover the scoring, thresholds, saved models and that the test period never influences a choice.
The ingestion and Kafka tests were run again against the containers after the parser fix of task 17: 50 passed.
The models are not connected to the live application yet.

# 24 Dec 2026 - Feature tables milestone
17/56 verified. Task 17 complete: BGL becomes one row per hour and HDFS one row per block, split by time into training, validation and test, and versioned with DVC.
The BGL table accounts for all 4,747,963 lines and the HDFS table for all 575,061 blocks. Rebuilding gave identical files, and a deleted table was restored from the DVC cache.
Seven new unit tests cover the counts, silent hours, the splits and leakage: changing later logs does not change earlier rows.
A parser defect was found and fixed: zero-padded addresses made only of digits were taken for numbers, which split one BGL message into two patterns. The accuracy on the five benchmark datasets did not change.
BGL drifts strongly: messages outside the frequent patterns grow from 3% of the lines in training to 82% in the test period.
No model has been trained yet. DVC has no shared storage.

# 24 Dec 2026 - Exploratory analysis milestone
16/56 verified. Task 16 complete: HDFS and BGL are explored with three charts, and ai/EXPLORATION.md turns the findings into decisions for features, baselines and evaluation.
Measured on the first 80% of the data: the word FATAL alone finds BGL alert lines with F1 0.57, and an alert makes another one in the next hour about three times as likely. HDFS blocks have only 575 distinct event combinations, so high scores there are weak evidence.
Four new unit tests cover episodes, windows, scores and keeping the test period out. The HDFS event matrix was checked against the labels for all blocks and against the log order for the first 142,464 blocks.
No model has been trained yet.

# 24 Dec 2026 - Dataset validation milestone
15/56 verified. Task 15 complete: seven public log datasets are pinned to their Zenodo checksums and validated, with reports in ai/reports.
HDFS (11.2 million lines) and BGL (4.7 million) have no malformed lines or missing labels. BGL's anomalies are very uneven over time, and 10% of HDFS blocks cross an 80% time cut, so ai/README.md sets rules for splitting.
The log parser was measured for the first time. Grouping accuracy is 0.997 on Apache, 0.995 on Zookeeper, 0.911 on Hadoop, 0.779 on OpenSSH and 0.342 on OpenStack. It was not tuned on this data.
Nine new unit tests cover downloads, damaged archives, broken lines, label problems and the scoring. The archives were fetched with curl. The script's own download was tested only against a local server, because Zenodo had by then restricted this network for unusual traffic.
Thunderbird is left out because of its size. DVC is not set up yet; it starts with the first derived dataset.

# 24 Dec 2026 - End-to-end telemetry milestone
14/56 verified. Task 14 complete: a new test runs two API processes, a demo service and the log worker separately and follows all six faults through traces, logs, the workspace log list and Prometheus.
154 pytest checks passed against the containers, in parts. The new test also covers an unreachable service and checks that no fault name, workspace id or credential was collected.
A defect was found and fixed: two processes of one service overwrote each other's metrics, so 3 and 5 requests were reported as 5. Each process now has its own instance id and both counts are kept.
One worker test failed once because Kafka stalled on the busy laptop and the API answered 503, as designed. The test now repeats a refused entry like the real sender and passed when run again.
The dashboard was not changed or rebuilt. The log worker sends no traces or metrics.

# 24 Dec 2026 - Fault simulator milestone
13/56 verified. Task 13 complete: users choose one of six faults per service (latency, CPU, memory, database, connection, application error), and each incident is stored with its true cause for workspace admins.
153 pytest checks passed against the containers, in parts. The new ones cover the symptoms of every fault, labels, roles, isolation, invalid faults, refusing a second fault during an open incident, and upgrading an older database.
The type check and production build passed. Two Chromium flows passed with real demo services: five faults injected and restored with the right symptom, the refusal message, and what each role can do.
Seven stream and foundation results first failed on the busy laptop. Kafka requests timed out after 3 to 4 seconds, and stack dumps showed the API still importing modules while Windows was paging. Kafka now has up to 8 seconds, log delivery waits 20 instead of 5, and those tests wait longer. All of them passed when run again.
The database fault is a timed wait, not a real query. The simulated faults are not a measure of detection quality.

# 24 Dec 2026 - Log parsing milestone
12/56 verified. Task 12 complete: stored logs are grouped into patterns per workspace, and the dashboard lists the patterns and filters logs by them.
131 pytest checks passed against the containers. The new ones cover masking, grouping, separate outcomes, isolation, repeats, parallel writers, the pattern limit, hostile input and upgrading an older database.
The type check and production build passed. A Chromium flow with real demo services passed: patterns appear with counts, filter the logs and clear again, and the page fits a phone width.
Four tests first failed when everything ran at once on the busy 2-core laptop: the 3 second database connect limit was too short, and a worker was slow to start. The limit is now 10 seconds and the worker test waits longer. The suite then passed in parts, with Grafana and Prometheus running only for their own tests.
Accuracy on public log datasets is not measured yet.

# 24 Dec 2026 - Kafka streaming milestone
11/56 verified. Task 11 complete: with Kafka 4.4.0 enabled, the API publishes checked logs to a topic and a separate worker stores them. Invalid messages are set aside and older logs can be replayed.
108 pytest checks passed against the containers. The stream tests cover order, workspace isolation, repeats, invalid messages, a storage outage, a crash between storing and committing, replay, and killing the real worker process.
Checked by hand with separate processes: a demo log reached the dashboard API in 2.5 seconds. With Kafka stopped, the application kept working, and both waiting logs arrived 21.5 seconds after the restart began, without loss or repeats.
Only logs are streamed. Metrics and traces still go through the Collector. The dashboard was not changed or rebuilt.

# 23 Dec 2026 - Prometheus and Grafana milestone
10/56 verified. Task 10 complete: Prometheus 3.17.0 stores service metrics from the Collector and Grafana 13.4.1 shows them in a provisioned dashboard with three alert rules.
92 pytest checks passed against the containers, covering the path from a demo service to Prometheus, every dashboard query, read-only access and the alert rules through promtool.
Checked by hand with two demo processes under steady load: the latency alert fired 55 seconds after a fault, for the faulty service only, and cleared 121 seconds after recovery. The missing-Collector alert fired after 51 seconds and cleared when it returned. The dashboard was checked in the browser.
Alerts notify nobody yet. The product dashboard was not changed or rebuilt.

# 23 Dec 2026 - OpenTelemetry Collector milestone
9/56 verified. Task 8 complete: the API and demo services send traces, request metrics and process logs to a real OpenTelemetry Collector 0.167.0 in Docker.
80 pytest checks passed against the PostgreSQL, Redis and Collector containers, covering all three signals, joining a log to its trace, invalid data and private values.
Checked by hand with separate processes: one simulation change gave a single trace across the API and a demo service. With the Collector stopped, requests kept working and a process took 11.8 seconds to exit. New traces arrived after it restarted.
Telemetry from a longer Collector outage is lost. Traces and logs are only written to local files, and nothing reads the metrics until task 10. The dashboard was not changed or rebuilt.

# 23 Dec 2026 - Docker, Redis and foundation suite milestone
8/56 verified. Tasks 4 and 7 complete, so all seven foundation tasks are done. PostgreSQL 16 and Redis 7 run in Docker Desktop, and Redis holds the simulation lock shared by several API processes.
75 pytest checks passed against the containers, on SQLite and PostgreSQL. The foundation tests run two real API processes and cover roles, isolation, a killed process and concurrent changes. As a control, the concurrency test was run without Redis and failed.
Checked by hand: readiness gave 503 while each container was stopped and 200 after it returned, and PostgreSQL data survived recreating the containers.
Two defects were found and fixed: two processes starting on an empty database could crash, and requests hung while PostgreSQL was down.
The dashboard was not changed or rebuilt. Task 8 still needs the Collector.

# 23 Dec 2026 - Log ingestion milestone
6/56 verified. Task 9 complete: demo services send logs to the API, which stores them per workspace, and the dashboard shows and filters them.
65 pytest runs passed across SQLite and PostgreSQL 18, covering the token, validation, size limits, isolation, repeats, retries, a full buffer, retention, search and paging. Two failed first because of a mistake in the test itself and passed once it was fixed.
Type check and production build passed. Chromium log panel and RBAC flows passed with separately running services.
Storage is a bounded SQL table for now. OpenSearch is not connected. Tasks 4, 7 and 8 stay open.

# 23 Dec 2026 - Foundation aligned with the blueprint
5/56 verified. Task 8 is open again: traces work, but the blueprint also needs the OpenTelemetry Collector. Tasks 4 and 7 stay open.
PLAN.md now lists the 17 pages, the AI, data and delivery items that were missing, and the decisions that differ from the blueprint.
Added JSON logging, pyproject.toml, Ruff rules and tests/unit, tests/integration and tests/e2e folders. Ruff lint and format pass. 26 pytest checks passed on SQLite, and the 15 storage-backed ones also passed on PostgreSQL 18.
The Next.js production build and Chromium RBAC flow passed with the new logging in place.
Open: LICENSE needs an owner decision. There is no dependency lock, Makefile, CI or frontend lint yet.

# 23 Dec 2026 - Local build progress page
Developer aid outside the roadmap; the count stays at 6/56. /progress was checked in the browser under next dev, and returned 404 from a production build. It has no automated test.

# 23 Dec 2026 - OpenTelemetry tracing milestone
6/56 verified. Tasks 1, 2, 3, 5, 6 and 8 complete. The API and demo services emit OpenTelemetry traces, and one simulation change produces a single trace across processes.
Pytest covers propagation, error status, private data, file export and OTLP over HTTP against a local test receiver. A cross-process trace was also checked with separately running services.
No real collector was tested because Docker is unavailable. Metrics belong to task 10 and log ingestion to task 9. Database queries and the browser are not traced.

# 23 Dec 2026 - Demo microservices milestone
5/56 verified. Tasks 1, 2, 3, 5 and 6 complete. Payments, Authentication and Users run as separate processes; incidents use measured round-trip latency.
25 pytest checks passed across SQLite and PostgreSQL 18, using demo services on real loopback sockets. Type check and Next.js production build passed. Chromium RBAC flow and demo outage flow passed against start-demo.ps1.
Task 4 stays open: Docker and a Redis server are not installed on this machine. Ruff is not installed, so formatting was not checked. Task 7 waits for task 4.
Probes run only when a user simulates or restores. Continuous probing is not implemented.

# 23 Dec 2026 - Authentication milestone
4/56 verified. Tasks 1, 2, 3 and 5 complete. PostgreSQL 18 and SQLite tested. GitHub main verified at e3d93ef. Docker and Redis pending.
15 pytest checks passed. Next.js production build and Chromium signup, member management, role changes, simulation and logout passed.
Workspace sessions use HttpOnly cookies. Admin manages members, operator can simulate and restore, viewer has read access.

# 23 Dec 2026 • First local build
2 of 56 verified (initial contracts and workspaces). Local Git and AGENTS.md ready. GitHub publication pending. Fault simulation and incident UI are partial.

- Python 3.11.9, FastAPI 0.120.4, Node 22.18.0, Next 16.2.12.
- python -m pytest -q passed 4 tests. GET /health/ready returned ready.
- next build --webpack passed compilation and TypeScript. npm start served the dashboard.
- HTTP smoke test via port 3000 verified page, repeated Payments fault, one incident and recovery. One resolved sample remains. Browser click testing pending.
- Network blocked package downloads. Used installed Python packages and extracted cached npm tarballs. Optional development path may require missing is-binary-path. Clean installs, dependency locks and Docker verification remain open.
- Next: verify clean installs, connect PostgreSQL, add tenant isolation and RBAC, then instrument demo services. No ML metrics or production claims.
