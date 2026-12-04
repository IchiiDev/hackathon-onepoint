# USAGE

How to set up a machine, configure the settings, launch the pipeline and read the results.

**Status of this document.** Sections 1 to 5 describe setup and settings. Accessibility skills now include static
scanners and model-assisted stages with offline unit tests; the rendered audit requires a runner-provided tool hook.
The `core/` runner is not written, so no end-to-end pipeline run has been verified. Sections 6 to 9 describe the
**planned interface** of the runner, and every command there is marked `[planned]`.

## 1. Prerequisites

| Need | Notes |
|-|-|
| Python 3.11+, git, Node.js LTS | core runtime |
| Ollama | local models; https://ollama.com/download |
| ripgrep | fast search used by the repo tools |
| gitleaks, osv-scanner, trivy | release binaries; security scanners |
| knip, depcheck | `npm install -g knip depcheck`; Green IT scanners |
| API keys | Anthropic and xAI. A chat subscription is not API access: you need keys with credits |

Optional: `eslint` with `eslint-plugin-jsx-a11y`, `playwright` with axe-core, `lighthouse` (all stretch).

## 2. Install

From the repository root:

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

The specialist classifier is heavy (it pulls PyTorch) and is installed separately:

```bash
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install setfit sentence-transformers
```

Semgrep's native Windows support has been limited. If it does not install, use WSL.

## 3. Check the machine

```bash
python scripts/check_env.py
```

It lists every missing tool with an install hint and ends with `READY` or `NOT READY`. Run it on both laptops until it
says `READY`. Useful flags: `--required-only` hides optional items, `--json` for machine output, `--ram-gb 24` to
simulate another machine.

## 4. Download the models

```bash
python scripts/pull_models.py --dry-run     # show the plan and download sizes
python scripts/pull_models.py               # download what fits this machine's RAM
```

Ollama must be running (`ollama serve`). Models are chosen from `settings/models.yaml` by `min_ram_gb`, so the 16 GB
laptop skips `gpt-oss:20b`. Finished downloads are skipped when you run it again. Other options: `--only <alias>`,
`--all` (ignore RAM limits), `--skip-classifier`.

Measure real numbers before relying on them:

```bash
python scripts/bench_models.py --classifier
```

It reports speed, memory, JSON validity with and without schema-constrained output, and accuracy on six triage cases,
and saves a report in `bench_results/`. Keep the report from each laptop and use it to adjust tier order in
`settings/models.yaml`.

## 5. Configure

### 5.1 API keys

```bash
cp .env.example .env
```

Fill in `ANTHROPIC_API_KEY` and `XAI_API_KEY`. `.env` is gitignored. Optionally set `OLLAMA_HOST` if Ollama does not
listen on `http://localhost:11434`.

### 5.2 The settings files

| File | Committed | Purpose |
|-|-|-|
| `settings/pipeline.yaml` | yes | what runs, run mode, scan limits, privacy, report options, skill catalog |
| `settings/models.yaml` | yes | model registry, tiers, failover |
| `settings/pipeline.local.yaml` | no | this machine's overrides of the pipeline settings |
| `settings/models.local.yaml` | no | this machine's overrides of the models (LAN endpoint, models that do not fit) |

Precedence, later wins: `skill.yaml` defaults, `pipeline.yaml`, `pipeline.local.yaml`, then `--set key=value` on the
command line. Dicts merge key by key; lists are replaced. Values may use `${NAME}` or `${NAME:-default}`.
After any edit:

```bash
python scripts/validate_settings.py
```

### 5.3 Point the pipeline at a target

In `settings/pipeline.yaml` (or better, in `pipeline.local.yaml`):

```yaml
target:
  path: ./target_repo
  # url: https://github.com/ORG/REPO.git   # cloned if `path` does not exist
  ref: null                                 # branch, tag or commit; null = whatever is checked out
```

Clone the repository to audit into `target_repo/`. It is treated as read-only.

### 5.4 Choose the run mode

```yaml
run:
  mode: hybrid        # hybrid | local_only | cloud_only
```

`hybrid` follows the tier lists. `local_only` drops every cloud entry, which is the failsafe when online tokens run
out. `cloud_only` drops local entries.

### 5.5 Enable or disable skills

```yaml
skills:
  secrets_scan: {enabled: true}
  hot_path_review: {enabled: false}      # stretch skill, off until implemented
```

A catalog entry without a skill folder is not an error: it is reported as "not implemented" in the manifest. Disabling
an axis under `axes:` disables all its skills.

### 5.6 Change the model of one skill

```yaml
skills:
  secret_triage:
    enabled: true
    model: {pin: [code-risk-classifier], fallback_tier: small-fast}
```

`pin` names aliases from `models.yaml`; `tier` names a tier. Without `fallback_tier`, an unavailable pinned model means
the skill is skipped and the manifest says so.

### 5.7 Use the 24 GB laptop from the 16 GB laptop

On the 24 GB laptop, start Ollama so it listens on the network (`OLLAMA_HOST=0.0.0.0:11434 ollama serve`) and allow the
port in the firewall. On the 16 GB laptop:

```bash
cp settings/models.local.example.yaml settings/models.local.yaml
```

Set the 24 GB laptop's address in the `ollama_lan` endpoint and point `local-mid-oss` at it.

### 5.8 Tune severity and the report

Green IT severity comes from measured values. Example:

```yaml
skills:
  asset_weight_scan:
    settings:
      thresholds_bytes: {minor: 300000, major: 1000000, critical: 5000000}
```

Report options live under `report:` in `pipeline.yaml`: `min_severity`, `include_statuses`, `dismissed_appendix`
(`false` keeps dismissed findings in the trace only), `show_confidence`, `show_model_attribution`, `show_skipped_skills`,
`language`. The default report language is English; whether to use French is an open decision.

## 6. Launch the pipeline `[planned]`

```bash
python -m core run                                      # [planned] run with the current settings
python -m core run --set run.mode=local_only            # [planned] override one value
python -m core run --only secrets_scan,secret_triage    # [planned] run selected skills and what they require
python -m core plan                                     # [planned] print the execution order, run nothing
```

Before launching, run `check_env.py`, `validate_settings.py`, and a quick dry run of `plan` to see the order.

A run creates `runs/<run_id>/` containing:

```
manifest.json          settings snapshot, status per skill (ok, skipped, failed), timings, models used
profile.json           output of repo_profiler
artifacts/<skill>/     findings.json per skill
llm_log.jsonl          every model call: model, tokens, fallback taken
report/                the generated report
```

## 7. Resume, and switching to local models `[planned]`

A skill counts as done when the manifest says `ok`, so an interrupted run resumes without redoing it.

When cloud tokens run out mid-run:

1. Set `run.mode: local_only` in `pipeline.local.yaml`.
2. Set `run.run_id` to the interrupted run's id.
3. Optionally list skills whose cloud answers you want redone locally or vice versa under `run.rerun`.
4. Launch again. The report shows which model produced each verdict, so a degraded run is visible.

## 8. Results `[planned]`

The runner writes the report and `findings.json` under `results/`. Commit them to the same GitHub repository as the
pipeline code, as the hackathon requires. Every finding shows its axis, severity (critical, major, minor), file and
line where known, evidence (redacted), a confidence, whether it is measured or estimated, whether it was verified by
triage, and a suggested fix. Findings no triage skill reviewed are marked unverified.

Before committing, check that the report contains no secrets and read the coverage section, which lists skills that were
skipped or failed.

## 9. Add a skill

```bash
cp -r skills/_template skills/my_skill
```

Edit `skill.yaml`, `run.py` and `prompt.md`, add `my_skill` to `settings/pipeline.yaml`, then run
`python scripts/validate_settings.py`. See [`skills/_template/README.md`](skills/_template/README.md) and the rules in
[`AGENTS.md`](AGENTS.md).

## 10. Troubleshooting

| Symptom | Likely cause and fix |
|-|-|
| `check_env.py` says Ollama unreachable | start `ollama serve`, or fix `OLLAMA_HOST` or the endpoint URL in `models.local.yaml` |
| A local model is extremely slow | it does not fit in RAM and is swapping; use a smaller model or the other laptop's endpoint |
| Triage answers are invalid JSON | confirm schema-constrained output works for that model in the benchmark; try another model for `small-fast` |
| Qwen3 repeats itself | keep temperature between 0.5 and 0.7 (the default in `models.yaml`) |
| `validate_settings.py` reports an unknown tier or alias | fix the name, or add it to `models.yaml` |
| Cloud calls fail with an auth error | the key is missing or the account has no API credits; a chat subscription is not enough |
| Semgrep will not install on Windows | use WSL |
| Dependency scanners find nothing offline | OSV-Scanner and Trivy need to download their databases once; run them once with internet |