# ORCHESTRA PhD Simulation Reproduction Guide

I keep this folder as the reproducible simulation package for the four-week
validation plan. Its simulation dynamics and runner are separate from the
inherited Week 1 pipeline, while both environments share the failure criterion
in `src/src/orchestra_laser/failure_criterion.py`. Running it does not change
the original notebook or legacy outputs.

## Requirements

- Python 3.10 or later.
- Git for checkout and provenance.
- Internet access while installing dependencies.
- Approximately 2 GB of free space for dependencies and generated results.

I do not require a GPU. The full run takes substantially longer than the smoke
run because it trains PPO for five evaluation seeds.

## 1. Clone and open the repository

```bash
git clone <REPOSITORY_URL>
cd ORCHESTRA
```

If I already have the repository, I open a terminal at the ORCHESTRA root. I
run the commands in this guide from that root, not from `src/phd_simulation`.

## 2. Create the Python environment

### Fedora

```bash
sudo dnf install python3 python3-pip python3-devel git
python3 --version
python3 -m venv .venv-phd
source .venv-phd/bin/activate
python -m pip install --upgrade pip
python -m pip install -r src/phd_simulation/requirements.txt
```

### Ubuntu

```bash
sudo apt update
sudo apt install python3 python3-pip python3-venv git
python3 --version
python3 -m venv .venv-phd
source .venv-phd/bin/activate
python -m pip install --upgrade pip
python -m pip install -r src/phd_simulation/requirements.txt
```

If the current Ubuntu packages do not provide Python 3.10 or later, I install
a compatible version before creating the virtual environment.

### Windows PowerShell

I install Python from <https://www.python.org/downloads/windows/> and enable
**Add Python to PATH**. Then I run:

```powershell
py --version
py -3 -m venv .venv-phd
.\\.venv-phd\\Scripts\\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r src\\phd_simulation\\requirements.txt
```

If PowerShell blocks activation, I run PowerShell as the current user and use:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

I can also use `cmd.exe`:

```bat
py -3 -m venv .venv-phd
.venv-phd\\Scripts\\activate.bat
python -m pip install --upgrade pip
python -m pip install -r src\\phd_simulation\\requirements.txt
```

## 3. Run the smoke tests

With the virtual environment active, I run:

```bash
python -m pytest src/phd_simulation/test_smoke.py -q
```

The expected result is three passing tests. These tests check seeded data
reproducibility, OOD isolation, valid actions, finite rewards, and hash-chain
reconstruction. They are execution checks, not the final paper evidence.

## 4. Run the quick smoke experiment

The quick run validates the complete pipeline with fewer cases and no PPO. I
use it to test installation and output paths, not as the final result.

```bash
python src/phd_simulation/run.py --quick --skip-ppo --output-dir results/phd_simulation_smoke
```

The command prints JSON with `status: completed` and writes outputs under
`results/phd_simulation_smoke/`.

## 5. Reproduce the full Weeks 1–3 simulation

I run the default configuration with:

```bash
python src/phd_simulation/run.py
```

The default run uses five evaluation seeds, 180 cases, and 40 steps per
episode. PPO is enabled. To run all analyses except PPO training, I use:

```bash
python src/phd_simulation/run.py --skip-ppo
```

The full Weeks 1–3 run writes:

- `tables/e5_baseline_summary_ci95.csv`, including the homogeneous `ppo_trained` control.
- `tables/e6_ablation_episode_metrics.csv` and `tables/e6_ablation_summary.csv`, with five seeds.
- `tables/e7_sensitivity.csv` and `tables/e7_sensitivity_summary_ci95.csv`, with five seeds per condition.
- `tables/e3_calibration_all_seeds.csv` and `tables/e3_calibration_summary_ci95.csv`.
- `models/ppo_scheduler_seed_<seed>.zip`, one archive per PPO seed.
- E1–E9 figures through the automatic `plot_results.py` call.
- `resolved_config.json` and `manifest.json` with the effective configuration and output inventory.

On Windows PowerShell I can use an explicit configuration path:

```powershell
python src\\phd_simulation\\run.py --config src\\phd_simulation\\default_config.json
```

## 5.1 Generate the paper figures directly

I can regenerate all figures from the frozen CSV and JSON outputs without
rerunning the experiment:

```bash
python -m src.phd_simulation.plot_results \
  --results-dir src/results/phd_simulation
```

The script writes fourteen figures to `src/results/phd_simulation/figures/`
and writes `tables/e3_risk_gate_confusion_matrix.csv`.

The confusion matrix is a derived risk-gate diagnostic. It thresholds the
continuous regression target and prediction at 70, the high-risk threshold
implemented in `review.py`. I do not describe it as a separately trained
classifier.

## 6. Review the archived results

The default output folder is:

```text
src/results/phd_simulation/
```

I use the following artifacts:

- `manifest.json`: execution mode, validation, audit, PPO status, figure status, supported claims, and output inventory.
- `resolved_config.json`: the effective configuration written by the run.
- `data/`: generated trajectories and model-ready exports.
- `figures/`: paper-ready E1–E9 figures.
- `tables/`: CSV tables for inspection and manuscript use.
- `logs/`: audit reports, traces, counterfactuals, and calibration JSON.
- `models/`: PPO model archives when PPO is enabled.

To write a run to another folder, I use:

```bash
python src/phd_simulation/run.py --output-dir results/phd_simulation_repeat
```

## 7. Configuration and reproducibility

The base configuration is [`default_config.json`](default_config.json), and
the dataclass source is [`config.py`](config.py). I can change seeds, case
counts, sensor noise, missing modalities, resource availability, reward
weights, and PPO budgets there.

For a reproducible paper run, I keep the effective configuration next to the
results and preserve the seed list. The current package uses:

- Base seed: `42`.
- Evaluation seeds: `11, 22, 33, 44, 55`.
- 180 cases with 40 cycles per episode.
- Five grouped CV folds.
- Review budget `0.25`.
- 2,000 bootstrap samples.
- PPO enabled for the full run.

The package implements a seeded laser-welding latent simulator with normal,
degraded, and OOD trajectories; case-level separation to prevent temporal
leakage; model validation; uncertainty calibration; simulated human review;
maintenance policies; sensitivity and ablation analysis; confidence
intervals; paired tests; counterfactual checks; and hash-chained audit traces.

In E6, `without_provenance` is a traceability ablation. Provenance is not
currently used as a control feature, so an equal result means that the policy
does not consume provenance for its action, not that provenance has no audit
value. E5–E7 intervals are computed over seed means rather than individual
cycles.

## 8. Interpretation boundaries

All evidence in this folder is simulation-only. The simulator, simulated
expert reviewer, process objectives, and reward function are designed
assumptions rather than real hardware measurements or a real operator study.
The results are not industrial validation, safety certification, or proof of
production deployment.

The most defensible interpretation is that the package demonstrates an
auditable research workflow and a simulated decision-support trade-off. It
does not establish universal policy superiority, strong OOD generalisation,
or a causal effect in a physical cell.

## 9. Deactivate the environment

When I finish a session, I run:

```bash
deactivate
```

In a later session, I return to the repository root and activate the environment
with `source .venv-phd/bin/activate` on Fedora/Ubuntu or
`.\\.venv-phd\\Scripts\\Activate.ps1` on Windows PowerShell.

## 10. Expert decision dashboard

A human expert chooses the maintenance action cycle by cycle, seeing the cycles
since the last maintenance and inspection. From the repository root:

```bash
python -m src.phd_simulation.expert_dashboard
```

I open <http://127.0.0.1:8790>. It runs only on this computer. The defaults are
4 cases (2 ID and 2 OOD, 40 decisions each) from seed 301, which is separate
from the evaluation seeds. Progress is saved after every decision, and starting
again with the same participant code resumes it.

The expert sees sensor readings, the model's urgency estimate and uncertainty,
production load, resource availability and the maintenance history. The expert
does not see the simulator's latent urgency, hazard, residual risk or failure
flag, nor any recommendation from ORCHESTRA or the simulated expert.

After at least two cases are recorded, I train a policy from the decisions:

```bash
python -m src.phd_simulation.expert_policy
```

It fits a shallow decision tree, so the learned thresholds can be read. It
reports accuracy on cases the tree did not see, against always choosing the most
frequent action, and prints an exploratory comparison on fresh cases (seed 401).
Treating that comparison as evidence needs an agreed protocol first.

Before any session with a real person:

- Check that the approved ethics protocol and Participant Information Sheet in
  `docs/01_Ethics_Proposal_and_Approvals/` cover recording decisions and
  training a model from them. Changes need approval in advance.
- Use a code such as `P01`, never a name. Keep the code-to-person list outside
  the repository.
- Decision logs are written to `data/expert_sessions/`, which Git ignores.

The cases are simulated, so the learned policy reflects how an expert reads
this simulator, not a real welding cell.
