# ORCHESTRA 4-Week Validation Plan

This guide covers the work needed to run the ORCHESTRA validation plan. The original plan is available in the following formats.

- `ORCHESTRA_Student_4_Week_Validation_Plan.odt` contains the narrative plan.
- `ORCHESTRA_Student_4_Week_Validation_Plan.ods` contains the schedule, evidence matrix, and risks.
- `ORCHESTRA_Student_4_Week_Validation_Plan.docx` and `.xlsx` are equivalent copies.

## Work agreement

| Item | Definition |
| --- | --- |
| Start | Thursday, 3 September 2026 |
| Planned end | Wednesday, 30 September 2026 |
| Time zone | Asia/Shanghai |
| Time commitment | 40 hours per week, approximately 160 hours |
| Scope | Simulation-based validation |
| Final deliverable | An 8–10 page conference paper draft and a reproducibility package |
| Language | Use English for the code, comments, and paper |
| Minimum evidence | E1–E9, at least 5 seeds, and 95% confidence intervals |

Limit validation claims to simulation. Hardware validation and studies with operators are future work.

## Schedule

| Week | Dates | Objective | Completion criteria |
| --- | --- | --- | --- |
| Week 1 | 3–9 Sep | Foundations, simulator, and reproducible environment | One complete trace with a fixed seed and three diagnostic plots |
| Week 2 | 10–16 Sep | Predictor, uncertainty, and human review | Five-fold cross-validation, calibration, and a threshold sweep |
| Week 3 | 17–23 Sep | PPO, baselines, ablations, and sensitivity | Auditable traces and statistical significance results |
| Week 4 | 24–30 Sep | Paper, archive, and reproducibility package | Advisor pre-review and the v1.0 deliverable |

Each week runs from Thursday through Wednesday, numbered D1–D7.

## Week 1 · Foundations and freeze

**3–9 September · 40 hours**

| Date | Hours | Activity | Expected result |
| --- | ---: | --- | --- |
| 3 Sep | 2 | Write `spec.md` with three claims, associated experiments, claims outside scope, and the interface between the four agents | Committed `spec.md` |
| 4 Sep | 6 | Generate normal and focus-drift degradation scenarios with laser variables and a fixed seed | `raw_stream.csv` |
| 5 Sep | 8 | Implement the Machine/IoT Agent, validation, provenance, and feature vector | `feature_vector.csv` with provenance tags |
| 6 Sep | 8 | Implement the Gymnasium-style environment with state, five actions, reward, resources, and feedback | Environment sanity checks |
| 7 Sep | 8 | Configure the run, seed control, logging, and random and rule-based baselines | Reproducible repository |
| 8 Sep | 6 | Run unit tests and plot urgency over time, distributions, and rewards | Plots in `report/figures/` |
| 9 Sep | 2 | Run from a fresh clone and hold a retrospective | Week 1 completion check |

- Base code at `05_Publications/Journal_Paper/ORCHESTRA-Laser-Welding/src/orchestra_laser/`
- Generation modules `synthetic_data.py`, `preprocessing.py`, and `urgency.py`
- Environment in `scheduling_env.py`
- Input configuration in `config/orchestra_config.json`
- Pipeline entry point at `scripts/run_pipeline.py`
- Tests and diagnostics under `tests/` and `results/figures/` in the ORCHESTRA project
- IAPM context at `03_Framework_and_Methodology/IAPM_Framework/`

Freeze the scientific specification and demonstrate that the simulation produces plausible, traceable, reproducible states. Complete a full trace with a fixed seed before proceeding to model development.

## Week 2 · Prediction and human review

**10–16 September · 40 hours**

| Date | Hours | Activity | Expected result |
| --- | ---: | --- | --- |
| 10 Sep | 8 | Train and tune XGBoost with five-fold cross-validation | Recorded MAE, RMSE, and R² |
| 11 Sep | 6 | Run SHAP and compare the findings with physical expectations | SHAP plots and plausibility notes |
| 12 Sep | 8 | Implement an uncertainty proxy and measure ECE and coverage | Calibration plot |
| 13 Sep | 8 | Route reviews by threshold, severity, conflict, and available resources | Implemented router |
| 14 Sep | 6 | Sweep review thresholds | Table and plot of review rates, overrides, failures, and workload |
| 15 Sep | 2 | Compare no review, random review, uncertainty-triggered review, and review of every case | E4 table with matched review budgets where applicable |
| 16 Sep | 2 | Archive the model and results and update `spec.md` | Week 2 completion check |

Relevant files include `predictive_agent.py`, `uncertainty.py`, `human_agent.py`, `experiments.py`, `config/orchestra_config.json`, `data/processed/`, `models/predictive_agent_report.json`, and `results/tables/`.

Evaluate predictive accuracy, whether the predictor identifies uncertain cases, and whether it routes those cases to the human review agent. Match review budgets in comparisons between routing strategies.

## Week 3 · Scheduling and architecture

**17–23 September · 40 hours**

| Date | Hours | Activity | Expected result |
| --- | ---: | --- | --- |
| 17 Sep | 8 | Train PPO and assess hyperparameter sensitivity across at least five seeds | Learning curves |
| 18 Sep | 6 | Run reward ablations for safety, downtime, cost, load, and the full reward | Reward ablation table |
| 19 Sep | 8 | Run five baselines covering corrective, periodic, XGBoost alert, rule-based, and PPO-only policies | Baseline comparison table |
| 20 Sep | 8 | Run five component ablations | Component ablation table |
| 21 Sep | 6 | Check sensitivity to noise, missing modalities, drift, OOD conditions, resources, and delay | Sensitivity plots |
| 22 Sep | 2 | Complete the traces and 10 counterfactual comparisons | Audit score and log |
| 23 Sep | 2 | Freeze figures and numerical results | Week 3 completion check |

Relevant files include `ppo_agent.py`, `scripts/train_ppo.py`, `scheduling_env.py`, `baselines.py`, `experiments.py`, `uncertainty.py`, `results/`, `models/`, and `config/orchestra_config.json`.

Evaluate whether the complete architecture adds value over simpler policies and versions with individual components removed. Record a trace that allows each decision to be reconstructed. Report means and 95% confidence intervals.

The ODS schedule identifies a possible delay in Week 3. If it occurs, prioritize E2, E4, E5, E6, E9, and reproducibility. Reduce the scope of E7 or the comparison with additional algorithms first.

## Week 4 · Paper and archive

**24–30 September · 40 hours**

| Date | Hours | Activity | Expected result |
| --- | ---: | --- | --- |
| 24 Sep | 8 | Draft the introduction, related work, and contributions and review the template | Sections 1–2 |
| 25 Sep | 8 | Write the framework and methodology sections and reproduce the tables | Sections 3–4 |
| 26 Sep | 8 | Write the experiments, results, and validation discussion and gather figures | Sections 5–6 |
| 27 Sep | 6 | Write the conclusion, limitations, and future work and proofread | An 8–10 page draft |
| 28 Sep | 6 | Package the generator, scripts, configurations, logs, and dependencies | ZIP package runnable from a clean checkout |
| 29 Sep | 2 | Conduct the advisor pre-review and resolve blocking comments | Archived review notes |
| 30 Sep | 2 | Complete the final and language reviews, commit, and tag | `v1.0-submission-ready` |

Relevant workspaces include `05_Publications/Conference_Paper/Conference_Paper_Workspace/`, `05_Publications/Journal_Paper/ORCHESTRA-Laser-Welding/`, and `05_Publications/Journal_Paper/99_Archived_Previous_Structure/`.

Base paper claims on E1–E9, freeze the tables from `results/`, and provide enough code and configuration for another person to run the experiment from scratch.

## Minimum evidence matrix

| ID | Experiment | Week | Required evidence |
| --- | --- | --- | --- |
| E1 | Simulation validity | W1 | Separation of normal, degraded, and OOD conditions and evidence of physical plausibility |
| E2 | XGBoost urgency prediction | W2 | Cross-validation, MAE, RMSE, R², SHAP, and model comparisons |
| E3 | Uncertainty calibration | W2 | ECE, coverage, and the relationship between error and uncertainty |
| E4 | Review routing | W2 | Safety and workload at equal review budgets |
| E5 | Full system versus baselines | W3 | Reward, downtime, cost, auditability, and review coverage |
| E6 | Ablations | W3 | Measurable contributions of review, PPO, XGBoost, provenance, and the review trigger |
| E7 | Sensitivity | W3 | Degradation under noise, missing data, drift, OOD conditions, limited resources, and delays |
| E8 | Auditability | W3 | Complete traces for all decisions and 10 counterfactual comparisons |
| E9 | Statistical validity | W3 | At least five seeds, means, 95% confidence intervals, and paired bootstrap or Wilcoxon tests |

## Notebook deliverables

Use notebooks to document and explore the analyses. Keep the implementation in the project modules.

| Notebook | Content | Week |
| --- | --- | --- |
| `01_simulation_validation.ipynb` | Dataset, splits, plausibility, and three plots | W1 |
| `02_prediction_and_calibration.ipynb` | XGBoost, cross-validation, SHAP, uncertainty, and a review threshold sweep | W2 |
| `03_scheduling_and_ablation.ipynb` | PPO, baselines, ablations, and sensitivity | W3 |
| `04_final_results.ipynb` | Load frozen results, tables, and figures for the paper | W4 |

The suggested location is `05_Publications/Journal_Paper/ORCHESTRA-Laser-Welding/notebooks/`.

Call functions from `src/orchestra_laser` in the notebooks. Use a kernel or environment defined by `requirements.txt`, an explicit seed, project-relative paths, and an initial cell that prints dependency versions and configuration. Run long training jobs, PPO, tests, and official result generation through command-line scripts.

## Completion checklist

- [ ] Record a status, result, and evidence path for E1–E9.
- [ ] Use at least five seeds and report 95% confidence intervals where applicable.
- [ ] Record an audit trace that allows every decision to be reconstructed.
- [ ] Match budgets when comparing review routing strategies.
- [ ] Limit the paper's validation claims to simulation.
- [ ] Write the code, comments, and paper in English.
- [ ] Install dependencies and run the pipeline from a clean checkout.
- [ ] Include configuration, logs, tables, figures, and notebooks.
