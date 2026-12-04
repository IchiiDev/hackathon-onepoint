# audit-pipeline

An agentic workflow that audits a code repository and writes a report. Small, specialised skills explore the repo,
detect bad practices on three axes (security, Green IT, accessibility, plus general project practices as a bonus),
and a report builder turns the verified findings into a document with a severity and a suggested fix for every item.

It was designed for a one-day hackathon on hardware without a GPU, so it is built around three ideas:

1. **Many small skills instead of a few big agents.** Each skill does one narrow job with a tiny context. On a weak
   laptop the skills simply run slower; on a strong machine or a cloud API they run in parallel.
2. **Deterministic tools find, models judge.** Scanners (Gitleaks, Semgrep, OSV-Scanner, parsers) produce concrete
   candidates with a file and a line. Language models then triage, explain and prioritise one candidate at a time.
3. **Everything is configuration.** Which skills run, in which order, with which model, and how strict the report is
   all live in YAML files. Adding a capability means adding a folder, not editing the runner.

## How it works

```
target repo (read-only)
   |
   v
pass 0  repo_profiler         what is this repo? languages, frameworks, web or native
   |
   v
pass 1  scanners              deterministic checks -> candidate findings (file, line, evidence)
   |
   v
pass 2  triage                one small LLM call per candidate: confirmed / dismissed / uncertain
   |
   v
pass 3  discovery             LLM-assisted search for what scanners cannot see (most expensive, last)
   |
   v
pass 4  severity, fix         normalise severity from evidence, then write tailored remediations
   |
   v
report  Markdown + findings.json, committed under results/
```

The order is not hard-coded: each skill declares `requires`, and the runner derives the passes from that graph and
runs independent skills in parallel. Every skill reads its inputs from, and writes its outputs to, a run directory
(`runs/<run_id>/`) as JSON, so any skill can be re-run later with a different model and a run can resume after a crash
or after cloud tokens run out.

## Axes and skills

The catalog holds 44 skills; the 20 marked MVP are enabled by default. The rest are stretch skills, switched on in
`settings/pipeline.yaml` as they are implemented. Axis priority is security, then Green IT, then accessibility, then
general practices.

| Axis | What it looks for | MVP skills |
|-|-|-|
| Security | committed secrets, vulnerable dependencies, injection patterns, permissive configuration | secrets, SAST, dependency vulnerabilities, config scans, with secret and SAST triage |
| Green IT | heavy assets, committed bloat, unused and oversized dependencies, third-party scripts | asset weight, repo bloat, unused and heavy dependencies, third-party scans, with dependency triage |
| Accessibility | missing alt text and labels, heading structure, keyboard operability | markup, heading and keyboard scans, with a11y triage |
| General practices | docs, tests and CI, repository hygiene, architecture | stretch only |

Every axis also has a `*_severity` skill (MVP) and a `*_fix` skill (stretch). Findings the scanners flag but no triage
skill reviewed are kept and marked *unverified* in the report instead of being silently dropped or silently trusted.

## Models

Skills never name a model. They ask for a **tier**, or pin a **registry alias** for a specialist:

| Tier | Intent | Default candidates |
|-|-|-|
| `small-fast` | triage and severity, small JSON answers | Qwen3 4B locally, Claude Haiku as fallback |
| `mid-local` | heavier local reasoning, the offline fallback | gpt-oss 20B (24 GB machine), Qwen3 8B |
| `strong-reasoning` | discovery, fixes, escalations | Claude Sonnet and Grok, alternating, then local models |

`run.mode` switches the whole run between `hybrid`, `local_only` and `cloud_only`. When a cloud provider hits a quota
or rate limit, the call falls through to the next candidate in the tier, so a run can finish entirely on local models.
The report records which model produced each verdict. Details: [`settings/models.yaml`](settings/models.yaml).

## Repository layout

```
settings/        pipeline.yaml, models.yaml, per-machine overrides, README
skills/          one folder per skill (skill.yaml, run.py, prompt.md); _template/ to copy from
core/            runner, registry, model routing, schema, repo tools, report builder   (not written yet)
scripts/         check_env, pull_models, bench_models, validate_settings
runs/            work directory, one folder per run (gitignored)
results/         the committed output: report and findings.json
target_repo/     local clone of the repository being audited (gitignored)
```

## Status

- [x] Settings: `pipeline.yaml`, `models.yaml`, per-machine overrides, validator
- [x] Scripts: environment check, model download, benchmark, settings validation
- [x] Skill template and the skill contract
- [x] Accessibility skill modules (MVP and stretch) with focused offline tests
- [ ] `core/`: schema, runner, registry, model routing, repo tools, report builder
- [ ] MVP skills (security first)
- [ ] Stretch skills
- [ ] First end-to-end run and committed report in `results/`

Update this list as work lands; it should always describe what is true.

## Documentation

| File | Read it to |
|---|---|
| [`USAGE.md`](USAGE.md) | set up a machine, configure the settings, launch the pipeline, read the results |
| [`AGENTS.md`](AGENTS.md) | work on the project with an AI coding assistant (conventions and rules) |
| [`settings/README.md`](settings/README.md) | understand the settings files and common changes |
| [`skills/_template/README.md`](skills/_template/README.md) | add a skill |
| [`scripts/README.md`](scripts/README.md) | use the helper scripts |

## Safety and privacy

- The audited repository is read-only. Skills never modify it.
- Code from the audited repository is treated as untrusted data, never as instructions to a model.
- Findings never contain a raw secret: evidence is redacted before it is stored or reported.
- Before any snippet goes to a cloud model, secrets are masked in a way that keeps their shape, and the amount of code sent is capped (`privacy` section of `pipeline.yaml`).
- Green IT findings are labelled *measured* (a byte count, a number of unused packages) or *estimated*. An estimate is never presented as a measurement.


### 1. Repo layout

```
audit-pipeline/
  README.md                 # approach + how to run + how to add a skill (graded)
  AGENTS.md                 # conventions for the AI harness (written later)
  settings/
    pipeline.yaml           # what runs, where, thresholds, report options
    models.yaml             # tiers, pinned-model registry, fallbacks
  skills/
    _template/              # copy this to add a skill
    repo_profiler/
      skill.yaml
      prompt.md             # only if the skill uses an LLM
      run.py
    secrets_scan/ ...
  core/
    runner.py               # reads skills, builds the order, executes, resumes
    registry.py             # discovers skill folders
    llm.py                  # model resolution, fallbacks, logging (via LiteLLM)
    schema.py               # Finding, SkillResult, artifacts
    repo_tools.py           # read-only helpers: list, read, grep, git
    report/                 # report builder + templates
  runs/                     # work directory (gitignored)
  results/                  # committed output: report + findings.json
  tests/
```

The rule that keeps the LangGraph option open is that skills never import from core/runner.py. They only use schema.py, llm.py and repo_tools.py.

---

### 2. Skill contract

Each skill exposes one function, run(ctx) -> SkillResult. The context object provides:

the target repo path (read-only);
the artifacts of the skills it requires;
ctx.llm(...), which calls the model resolved for this skill, with fallbacks;
the skill's merged settings.

skill.yaml would look like this:

```yaml
name: secret_triage
axis: security
kind: triage                  # scanner | triage | discovery | severity | fix
requires: [secrets_scan]
applies_when: {}              # conditions on the profile, e.g. {stack: [web]}
model:
  tier: small-fast            # or: pin: [...] and fallback_tier: ...
fan_out: {batch_size: 1, max_parallel: 2}   # triage works per candidate
enabled: true
settings: {context_lines: 8}  # defaults, overridable in pipeline.yaml
```

---

### 3. Finding schema

It has the fields from the ChatGPT draft plus the things we've since agreed on:

| Field                             | Purpose                                               |
|-|-|
| id, axis, rule_id, title          | identity                                              |
| severity                          | critical, major, minor (the subject's three levels)   |
| confidence                        | 0 to 1, kept separate from severity                   |
| basis                             | measured or estimated (the Green IT honesty rule)     |
| file, line_start, line_end        | location, never invented by an LLM                    |
| evidence, explanation             | the proof and the reasoning                           |
| remediation, remediation_source   | the fix, and whether it is a template or LLM-written  |
| status                            | candidate, confirmed or dismissed                     |
| produced_by                       | skill and model, so a degraded local run is visible   |

Triage skills change status and never delete findings. That keeps everything traceable, and the report can decide what to show.

---

### 4. Run directory
runs/<run_id>/
  manifest.json        # config snapshot, per-skill status (ok/skipped/failed), timings, models used
  profile.json
  artifacts/<skill>/findings.json
  llm_log.jsonl        # every model call: model, tokens, fallback taken
  report/

This is what delivers your failsafe. A skill is done when the manifest says so, so a run can resume after tokens run out, and you can switch to local and re-run only what is missing or weak.

---

### 5. Settings files

pipeline.yaml holds:

the target repo;
mode: hybrid | local_only | cloud_only;
enabled axes and skills, plus per-skill overrides;
severity thresholds (for example, the asset weight limits);
concurrency limits;
report options (minimum severity, whether to show dismissed findings, format).

models.yaml holds the tier lists, the registry of pinned models (source, backend, how to call it), and the endpoint URLs, so the laptops can share one inference server.