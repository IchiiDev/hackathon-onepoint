# USAGE

How to set up a machine, configure the settings, launch the pipeline and read the results.

**Status.** The runner and 5 of the 20 MVP skills are implemented and tested against a mocked model server. Nothing has been run yet against real Ollama, real cloud keys or the external scanners (Semgrep, OSV-Scanner, Gitleaks). Run `python scripts/check_env.py` and the benchmark on your machines first.

## 1. Prerequisites

| Need | Notes |
|---|---|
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
|---|---|---|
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

## 6. Launch the pipeline

```bash
python -m core plan                                   # execution order and which skills will run; runs nothing
python -m core plan --check-models                    # also probes Ollama and keys: which skills would be skipped for lack of a model
python -m core run                                    # run with the current settings
python -m core run --set run.mode=local_only          # override any pipeline.yaml value (YAML syntax for the value)
python -m core run --only secrets_scan                # run selected skills plus what they require
python -m core skills                                 # list the catalog: enabled, disabled, not implemented
python -m core report --run-id <id>                   # rebuild the report of an existing run
```

`python -m core run` prints one line per skill as it finishes, then the report location. The exit code is 1 if a skill failed.
Before launching: `check_env.py`, `validate_settings.py`, and `plan --check-models`.

What a run does:

1. Plans the order from `requires`. Skills with all their requirements unavailable are skipped; skills with only some
   unavailable run with the rest. Catalog entries without a folder are reported as `not_implemented`.
2. Checks Ollama and API keys once at startup (`models_unavailable` in the manifest).
3. Runs independent skills in parallel (`run.max_parallel_skills`), each reading and writing JSON in the run directory.
4. Writes `runs/<run_id>/findings.json`, then the report into `runs/<run_id>/report/` and `results/`.

With a git repository, only files tracked by git are scanned (`scan.tracked_only`), which is what a fresh clone contains.

The run directory:

```
manifest.json          settings snapshot, status per skill (ok, skipped, failed, not_implemented), timings, models and token usage
profile.json           output of repo_profiler
artifacts/<skill>/result.json   each skill's output
findings.json          all findings, including dismissed ones
llm_log.jsonl          every model call: skill, model alias, tokens, failures, replies
trace.log              messages written by skills through ctx.log
report/                the generated report
```

## 7. Resume, rerun, and switching to local models

A skill counts as done when the manifest says `ok`. Launch again with the same run id and finished skills are reused with no
model calls; skills that were skipped or failed are retried.

```bash
python -m core run --run-id 20261204-101500                      # resume
python -m core run --run-id 20261204-101500 --rerun secret_triage  # redo it and everything downstream of it
```

When cloud tokens run out mid-run:

1. `python -m core run --run-id <id> --set run.mode=local_only --rerun <skills whose cloud answers you want redone>`
2. Skills that needed only cloud tiers are skipped with the reason; tiers with local fallbacks continue on local models.

Failover also happens inside a run: a rate limit or exhausted quota moves the call to the next model in the tier and
pauses that provider for `failover.provider_cooldown_s`. The report's coverage section shows which models were used and
which were unavailable, and every finding records the models that touched it.

## 8. Results

The report and `findings.json` are written to `results/`. Commit them to the same GitHub repository as the pipeline code,
as the hackathon requires. Each finding shows its axis, severity (critical, major, minor), file and line where known,
redacted evidence, confidence, measured or estimated, whether triage verified it, and a suggested fix. Findings no triage
skill reviewed are marked *unverified*. An axis whose skills did not complete says *Not assessed* rather than "No finding".

`results/findings.json` holds what the report shows. Dismissed findings stay only in `runs/<id>/findings.json`, unless
`report.dismissed_appendix` is true.

Before committing, read the coverage section (skipped and failed skills) and skim the report for anything sensitive.
The tests assert that fixture secrets never appear in reports, logs or manifests, but they cannot know your target.

## 9. Add a skill

```bash
cp -r skills/_template skills/my_skill
```

Edit `skill.yaml`, `run.py` and `prompt.md`, add `my_skill` to `settings/pipeline.yaml`, then run
`python scripts/validate_settings.py`. See [`skills/_template/README.md`](skills/_template/README.md) and the rules in
[`AGENTS.md`](AGENTS.md).

## 10. Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| `check_env.py` says Ollama unreachable | start `ollama serve`, or fix `OLLAMA_HOST` or the endpoint URL in `models.local.yaml` |
| A local model is extremely slow | it does not fit in RAM and is swapping; use a smaller model or the other laptop's endpoint |
| Triage answers are invalid JSON | confirm schema-constrained output works for that model in the benchmark; try another model for `small-fast` |
| Qwen3 repeats itself | keep temperature between 0.5 and 0.7 (the default in `models.yaml`) |
| `validate_settings.py` reports an unknown tier or alias | fix the name, or add it to `models.yaml` |
| Cloud calls fail with an auth error | the key is missing or the account has no API credits; a chat subscription is not enough |
| Semgrep will not install on Windows | use WSL |
| Dependency scanners find nothing offline | OSV-Scanner and Trivy need to download their databases once; run them once with internet |
