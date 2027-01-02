# ORCHESTRA-Aided | Arc-welding laboratory protocol

ORCHESTRA-Aided is a human-assisted maintenance scheduler for a synthetic six-robot welding line. It estimates urgency from observable signals, assigns a limited number of forecasts to a reviewer and executes the remaining recommendations automatically. The experiment evaluates review allocation and operational outcomes. It does not test autonomous multi-agent learning, operator imitation or physical robot control.

## Run a session

Use the repository root, the [simulation dependencies](../requirements.txt) and a browser with WebGL 2 for the optional 3D view. The data and decision controls remain usable without WebGL.

```bash
python3 -m src.phd_simulation.arc.dashboard --participant P03 --seed 901 --review-mode selective --review-budget 0.25 --port 8769
```

1. Open [the local panel](http://127.0.0.1:8769). Verify the participant code, review mode, empty queue and initial order of 500 pieces. Start a fresh server for each order. The server prints the unique log path. Use a stable pseudonym per operator and store any identity mapping separately.
2. Click **Agree & start** to begin local recording. An order comprises 300 day-shift pieces and 200 night-shift pieces. Each shift targets ten minutes and ends upon quota completion. Downtime can extend the run. The server clock continues if the tab closes.
3. Select a **Pending** robot in the queue. Compare the current urgency with the **At request** forecast and its interval. Use **Signals** to inspect the 17 channels. Orange or red status alone does not indicate that the operator must intervene.
4. Choose one action. The click commits immediately. No manual confidence or urgency entry is required. The server records the latest observable urgency and forecast, including any change since the request. An answer is considered at the next production boundary. Check **Sessions** for its disposition.
5. Wait for **Complete** and 500 pieces. Stop the process with Ctrl+C before reusing the port. Keep raw JSONL files local. Reloading the browser reconnects to the same order.

The server fits the XGBoost models before opening the port. Prediction then runs asynchronously. Under default settings, each robot requests a forecast after five more successful pieces, except at quota completion. A production opportunity comprises five polls. Polls within the same opportunity are dependent. The six machines share ten technicians. Inspections, preventive maintenance, major service and urgent service use 1, 2, 2 and 3 people for 1, 1, 2 and 3 steps respectively. An operator can also continue or pause for one step.

## Experimental conditions

Keep the same command and change `--review-mode` for each condition. Hold all other parameters fixed for matched orders.

| Mode | Allocation |
|---|---|
| `selective` | Default. Rank forecasts with at least one ambiguity flag under a cumulative cap. |
| `random` | Draw uniformly without replacement from the current batch, using the count that selective routing would request on that batch. Default routing seed 42, configurable with `--routing-seed`. |
| `automatic` | Dispatch every recommendation immediately. No human decisions. |
| `all` | Request every eligible forecast, including a proposed continuation. The cap does not apply. |
| `legacy` | Historical arc-v2 dashboard with the previous alarm and manual review rules. Use only to reproduce older sessions. |

The default 0.25 cap is an experimental allocation inherited from the conference study. Set `--review-budget` between 0 and 1. For selective and random routing, after N eligible forecasts across both shifts, at most floor(N × budget) requests may have opened. The first batch of six candidates therefore permits one request. Unused capacity carries forward. A robot with an open request can receive updated forecasts without opening another request. Its original recommendation and review evidence remain fixed. A forecast across an existing request is excluded from N. A spent budget sends the original recommendation to automatic dispatch, including when a flag is present.

A batch contains fresh forecasts available at the same production boundary. Selective and random routing match the request count for identical input batches. In closed loop, different actions change subsequent forecasts and batch sizes. Report the actual counts. Only batches with both selected and unselected candidates provide a choice among robots. Compare the two modes on identical recorded batches separately if the objective is to isolate ranking performance.

The default response window is 60 seconds. Production continues during deliberation on an operational machine. Timeout attempts the frozen recommendation. Quota completion or a new fault can supersede a pending decision. A latched alarm stops production, cancels the old request and attempts automatic urgent service at the next opportunity, outside the review budget. If staffing blocks the service, the alarm remains latched and the scheduler retries. A failed prediction clears the current estimate and requests automatic inspection when there is no pending ticket. Exclude or flag technical failures in the analysis.

Spontaneous actions are disabled by default in the controlled conditions. Use `--allow-manual` for a separately labelled exploratory session. These requests are logged separately and excluded from budget and response-time calculations. The automatic control rejects manual overrides. The optional `--ppo` checkpoint runs in shadow mode on human responses only. Its nine inputs are unchanged.

## Estimation and decision rule

The existing [point model](policy.py) uses the 17 signals. The training target is the simulator's current synthetic risk index on a 0–100 scale, set to 100 for latched alarms. This score is not a calibrated future failure probability. Only the offline data generator reads the hidden target. Decision-time uncertainty uses observations, fitted models and fixed calibration statistics.

* **Training.** Cases 10000–10063, each with 80 consecutive states, fit the original XGBoost point model. Five auxiliary models resample entire histories with replacement using seed 7321. The spread s is their population standard deviation in urgency points.
* **Calibration.** Cases 11000–11127 supply one randomly sampled welding state per machine. For prediction p and target y, compute |p − y| / (1 + s). Let q be the order statistic at rank ceil(0.90 × (128 + 1)). The radius is q × (1 + s). Clip interval endpoints to [0, 100]. The radius is expressed in points, not a human confidence rating. The sampling seed for each partition is 7321 plus its first case ID.
* **Independent diagnostic.** Cases 12000–12127 follow the same reference sampling procedure. A local reference run with NumPy 2.5.5 and XGBoost 3.5.0 yielded q = 3.1542, mean absolute error 2.832 points, mean clipped width 11.390 points and coverage 110/128 (85.94%). This falls below the nominal 90% target. Report observed coverage. Do not assume conditional, out-of-distribution or live fleet coverage. The reference histories use a different maintenance policy from the dashboard.
* **Deployment.** Fleet seeds must be below 9995. The nominal action is determined by the larger of p and the observable warning at forecast sampling. The warning also sets a floor for each endpoint when testing action ambiguity. The live warning may later change. Thresholds 35, 52, 68 and 84 separate continuation, inspection, preventive, major and urgent maintenance.

[The router](routing.py) tests three flags. An unusual signal has an absolute standardized deviation above 3.5 on current, voltage, wire feed, TCP deviation or service age relative to active training states. This is a support heuristic. A boundary crossing occurs when the adjusted endpoints imply different actions. A warning conflict occurs when the observable warning raises the point action. Rank flagged candidates by unusual-signal status, number of flags, action span, interval radius and urgency, in descending lexicographic order. Stable ties use robot order. These are design choices frozen for the pilot. The laser study used different features and a different uncertainty formula.

## Audit and comparisons

```bash
python3 -m src.phd_simulation.arc.uncertainty
python3 -m pytest -q src/phd_simulation/arc/test_aided.py
python3 -m src.phd_simulation.arc.aided_report --paired-auto > data/arc_sessions/aided-summary.csv
```

The last command scans `data/arc_sessions/arc-v2/shifts` or a specified `--folder`. It reports one row per complete `arc-v2.aided.1` order. Earlier schemas, unmatched records and incomplete orders are reported to standard error and skipped. Verify the expected session IDs before analysis. The optional paired control reruns the same seed, quotas, timing configuration and estimator with virtual time, predictions available by the next boundary and no operator actions. It checks the estimator manifest. It is a synthetic comparator and excludes wall-clock inference delays. Omit the option for observed data only.

| Event | Interpretation |
|---|---|
| `order` | Configuration, seeds, thresholds, quotas and estimator manifest |
| `prediction_requested`, `prediction` | Sensor snapshot, forecast, uncertainty components, warning, flags and implied actions |
| `routing`, `routing_skipped` | Allocation, cap, cumulative counts, batch size, reason and ticket linkage |
| `review_open`, `review_answer`, `review_dispatch`, `review_closed` | Frozen recommendation, operator choice, dispatch urgency, actual execution or supersession |
| `automatic_open`, `automatic_dispatch`, `automatic_closed` | Autonomous attempts and outcomes, separate from timeouts |
| `step`, `service_complete`, `shift_complete` | Production, downtime, staffing, failures, service and quota completion |

Join decisions by ticket within a session. Count new failures with `outcome.failure` and staff effort with the sum of `crew_used`. Downtime counts unproductive assigned robot opportunities, including preparation. Waiting after quota completion is excluded. An executed service is counted once at initiation. A service lasting several steps consumes personnel during each step. Response latency measures server time between opening and answer, including queue time. Record empty latency as missing. The signed CSV differences are observed minus automatic. Negative values indicate fewer events or lower expenditure for the respective metric.

### Suggested laboratory design

Use the same interface and instructions in every condition. Assign disjoint seed blocks for separate fleets, for example 901 and 911. For a small crossover pilot, run selective then random for one participant and reverse the order for the next, matching the seed within each pair. Reverse order again on the second seed. Record any training or practice exposure and keep practice files separate. Use `all` to quantify workload and `automatic` for a real-time baseline if time permits. The historical P01 runs used different interfaces and routing rules. Keep them separate.

Before collecting outcomes, specify the principal contrast and endpoint. A suggested comparison is downtime per 100 pieces under selective versus random review, reporting failures, technician effort, actual requests, response latency, overrides and timeouts alongside it. Report all prespecified metrics even when performance deteriorates. Label additional findings exploratory. Repeated polls, tickets and robots within a session are dependent. A paired difference on one seed cannot establish general superiority, expert benefit or a causal effect of training. No participant data are used to fit the estimator or adapt the policy in this protocol.
