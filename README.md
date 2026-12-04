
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