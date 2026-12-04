# Scripts

Run from the repository root. All of them are read-only except `pull_models.py`, which downloads models.

| Script | When | What it does |
|---|---|---|
| `check_env.py` | on each laptop, until it says READY | Checks tools, Python packages, Ollama, the models this machine should have, the classifier download and API keys. Installs nothing. |
| `pull_models.py` | once per laptop, with internet | Downloads the models that fit this machine's RAM (from `settings/models.yaml`). `--dry-run` shows the plan and sizes. |
| `bench_models.py` | after pulling models | Measures speed, memory, JSON reliability and triage accuracy per model. Writes `bench_results/`. |
| `validate_settings.py` | after every settings or skill edit | Catches unknown tiers or aliases, bad thresholds, missing `requires`, dependency cycles. |

## Setup order on a fresh laptop

1. Install Python 3.11+, git, Node.js LTS, Ollama.
2. `pip install -r requirements.txt`
3. Install the binary scanners (gitleaks, osv-scanner, trivy, ripgrep) and the npm tools (`npm install -g knip depcheck`).
4. `python scripts/check_env.py` and fix what it reports.
5. `python scripts/pull_models.py --dry-run`, then without `--dry-run`.
6. `cp .env.example .env` and add the API keys.
7. `python scripts/bench_models.py --classifier` and keep the report.
8. `python scripts/validate_settings.py`

On the 16 GB laptop, to use the 24 GB laptop's big model, copy `settings/models.local.example.yaml` to `settings/models.local.yaml` and set the LAN address.
