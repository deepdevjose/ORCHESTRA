# Original ORCHESTRA experiments and reproducibility record

This record accompanies the archived manuscript evidence and the [audit index](audit/index.ipynb). I traced the original run configuration and reconstructed the review results from frozen predictions. The manuscript and the historical outputs are unchanged.

## Versioned evidence

| Material | Location and scope |
| --- | --- |
| Original paper evidence | [Archived E1–E9 run](../src/results/phd_simulation/manifest.json) and [resolved settings](../src/results/phd_simulation/resolved_config.json). The archived evaluation CSV, E4 sweep and resolved settings were last changed in commit `29293f697f69ed5cb59c23d2133246b1e6026ce6`. The archived manifest was last changed in `68dd1bbee0eb08e63f74c011ecfc6445324b86d6`. |
| Independent E4 reconstruction | [Replay manifest](../results/original_review_replay_v1/manifest.json) and [script](../src/phd_simulation/replay_original_review.py). This is a replay of archived model scores and observed features. |
| Crossed experiment V1 | [Frozen V1 manifest](../results/crossed_routing_v1/manifest.json) and [configuration](../src/phd_simulation/crossed_routing_v1.json). |
| Subsequent experiments | [Matched expert study](../results/expert_review_v1/manifest.json), [interval recalibration](../results/ood_recalibration_v1/manifest.json), and [crossed experiment V2 protocol](audit/issue-07/crossed-routing-v2-protocol.ipynb). Each has its own configuration and output directory. |

The supplied manuscript PDF has SHA-256 `a594c74537af949044ef854ccae494a8e641e1555de53a1c786d903d3b282707`. The PDF identifies the repository, not a submitted source snapshot. I verified code paths at base commit `52c79d8aa8ee0e1d68a3639b4a233de4efb3bba8`. This identifies an audited source revision. The exact submission commit, original command line, complete environment lock, and original XGBoost checkpoint files are unverified or unavailable in that archive.

## Original scripts, settings, and seeds

The archived runner is [run.py](../src/phd_simulation/run.py), which delegates to [runner.py](../src/phd_simulation/runner.py). The resolved settings specify 180 cases, 40 cycles, OOD fraction 0.15, grouped five-fold CV, 80 XGBoost estimators, and 2,000 bootstrap draws where configured. To attempt a new historical rerun with the available settings, use a separate directory. This is a reconstructed invocation, not a recovered shell command.

```bash
python -m src.phd_simulation.run \
  --config src/results/phd_simulation/resolved_config.json \
  --output-dir results/original_e1_e9_rerun
```

| Experiment | Seed or rule | Source and archive |
| --- | --- | --- |
| E1 dataset and split | Generator 42. ID partition RNG 42 + 991 = 1,033. In replicated runs, split RNG is the run seed + 991. | [Simulator](../src/phd_simulation/simulator.py#L96), [feature vector](../src/results/phd_simulation/data/feature_vector.csv) |
| E2 base model and grouped folds | Model seed 42 for the final fit; 42 + zero-based fold index for the grouped fits. GroupKFold uses case IDs. | [Prediction](../src/phd_simulation/prediction.py#L157), [fold scores](../src/results/phd_simulation/tables/e2_model_cv_folds.csv) |
| E3 interval calibration | Base fit seed 42. Replicated generation, fitting and calibration use 11, 22, 33, 44 and 55, with the same fold-offset rule. | [Calibration code](../src/phd_simulation/prediction.py#L263), [calibration by seed](../src/results/phd_simulation/tables/e3_calibration_all_seeds.csv) |
| E4 enrichment and original sweep | Enrichment seed 17. Router seeds **201, 251, 351, 451, 601** for budgets 10%, 15%, 25%, 35%, and 50%. No/all-review controls use 404. | [Enrichment and sweep](../src/phd_simulation/runner.py#L59), [evaluation CSV](../src/results/phd_simulation/data/evaluation_with_uncertainty.csv), [sweep CSV](../src/results/phd_simulation/tables/e4_review_threshold_sweep.csv) |
| E4 additional random allocations and paired interval | Manuscript seeds **100000–100999**, reused across budgets. The 25% case bootstrap uses **20260926**, drawing 31 ID and 27 OOD cases with replacement per replicate. | Manuscript Sections III and IV-B. [Independent replay](../results/original_review_replay_v1/original_allocation_replay.csv) and [bootstrap manifest](../results/original_review_replay_v1/manifest.json) |
| E4 Table V matched escalation | Manuscript router seed **351**, budget 25%, with common selection and escalation within allocation strategy. | Manuscript Table V. [Reconstructed summary](../results/original_review_replay_v1/table_v_reconstruction.csv) and [row-level reconstruction](../results/original_review_replay_v1/table_v_decisions.csv.gz) |
| E5 scheduling and PPO | Evaluation seeds 11, 22, 33, 44 and 55. The heuristic environment resets each episode with run seed + zero-based episode. PPO uses the run seed for training and the same offset rule for evaluation; 8,000 training steps and 20 evaluation episodes per seed. | [Policies and runner](../src/phd_simulation/runner.py#L90), [PPO](../src/phd_simulation/ppo.py#L48), [episode metrics](../src/results/phd_simulation/tables/e5_e9_episode_metrics_all_seeds.csv), [PPO trace](../src/results/phd_simulation/logs/e8_ppo_trained_trace.csv) |
| E6 ablations and E7 sensitivity | E6 uses the same five evaluation seeds. E7 generator uses run seed + one-based condition index in runner order, while model and policy use the run seed. Review enrichment uses 17. | [Experiment definitions](../src/phd_simulation/runner.py#L145), [ablation summary](../src/results/phd_simulation/tables/e6_ablation_summary.csv), [sensitivity table](../src/results/phd_simulation/tables/e7_sensitivity.csv) |
| E8 audit and E9 paired statistics | E8 primary trace comes from seed 11 and the ten counterfactual checks use base seed 42. E9 uses the five evaluation seeds and seed 42 for the configured bootstrap. This is distinct from the E4 case bootstrap. | [Audit and counterfactuals](../src/phd_simulation/runner.py#L380), [audit trace](../src/results/phd_simulation/logs/e8_full_orchestra_audit_trace.csv), [E9 bootstrap](../src/phd_simulation/runner.py#L435), [paired results](../src/results/phd_simulation/tables/e9_paired_statistics.csv) |

## Why the random numbers differ

At 25%, archived seed 351 gave one random allocation with **73/286 = 25.52%** recall. The 1,000 frozen-prediction random allocations averaged **24.95%** recall (sample SD **2.31 percentage points**, central outcome range **20.63%–29.38%**). Changing the seed changes the permutation and the simulated expert noise. That outcome range is the spread across allocations. The separate paired case bootstrap estimates the targeted-minus-mean-random contrast at **28.20 points** (95% interval **24.07–32.59**), retaining the realized routing decisions. The archive also contains selected rows and expert scores from enrichment with seed 17. Its expert-adjusted scores do not substitute for the seed-351 scores in Table V.

## What replay verifies and what remains open

- The [read-only reconstruction](../src/phd_simulation/replay_original_review.py) reproduces the archived directed and random recall and override rates at all five budgets. It reproduces the manuscript random means, the 25% dispersion and paired interval to reported precision, and the Table V recall values and zero binary action changes. The reconstructed Table V has 12 targeted and 28 random changes in exact action codes. These are independent reconstructions, with their own row-level file and manifest.
- The original standalone script and raw row-level files for Table V and the additional random allocations were not located in the audited revision. The later [issue #8 artifacts](../results/expert_review_v1/manifest.json) use a different dataset and protocol.
- I regenerated the 7,200-row E1 base dataset with seed 42. Case IDs, categories and split assignments matched exactly after CSV parsing, and the maximum numeric discrepancy was 1.42 × 10⁻¹⁴. I did not regenerate the original model predictions, retrain legacy PPO, or repeat E2–E3 and E5–E9 end to end. Their archived outputs, source entry points, and available settings are traceable. Byte-for-byte reproducibility from training remains unverified without the submission snapshot and original software environment.

I ran the reconstruction and E1 verification under Python 3.12, NumPy 2.5.5 and pandas 3.1.2. To reconstruct the review diagnostics from archived predictions, use an unused directory:

```bash
python -m src.phd_simulation.replay_original_review \
  --output-dir results/original_review_replay_repeat
```
