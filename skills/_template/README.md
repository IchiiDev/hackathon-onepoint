# Skill template

A skill is one folder under `skills/`. Adding a capability to the pipeline means adding a folder, not editing the runner.

## Add a skill in five steps

1. Copy this folder: `cp -r skills/_template skills/<skill_name>`
2. Edit `skill.yaml`: name (same as the folder), axis, kind, `requires`, model, settings. Set `enabled: true`.
3. Edit `run.py`: keep the example body that matches your `kind`, delete the other, adjust.
4. LLM skills only: edit `prompt.md`. Scanners delete it.
5. Add the skill name to the relevant axis in `settings/pipeline.yaml` if it is not enabled by default, then run the pipeline.

## Files

| File | Purpose |
|---|---|
| `skill.yaml` | Everything the runner needs to schedule the skill: identity, dependencies, model, parallelism, default settings. |
| `run.py` | `run(ctx) -> SkillResult`. The skill's logic. |
| `prompt.md` | Jinja2 prompt for LLM skills. One finding in, one small JSON verdict out. |

## Kinds

| Kind | Uses LLM | What it does |
|---|---|---|
| `scanner` | no | Deterministic checks. Produces candidate findings with file and line. |
| `triage` | yes, one finding per call | Decides confirmed / dismissed / uncertain. Never deletes findings. |
| `discovery` | yes, per file or chunk | Finds problems scanners cannot. Most expensive, run last. |
| `severity` | yes or rules | Normalizes severity per axis from evidence and the thresholds in `pipeline.yaml`. |
| `fix` | yes | Writes a tailored remediation, replacing the template one. |

## Choosing a model

- `model: null` for scanners.
- `model: {tier: small-fast}` to use whatever `settings/models.yaml` maps that tier to.
- `model: {pin: [...], fallback_tier: ...}` for a specific model or a specialist. Without `fallback_tier`, an unavailable pinned model means the skill is skipped, and the manifest records that.

Never hard-code a model name in `run.py`.

## Finding conventions

- `status` starts as `candidate`. Triage sets `confirmed` or `dismissed`.
- `confidence` is the confidence that the issue is real. It is separate from `severity`.
- `basis` is `measured` for things you counted or parsed, `estimated` for anything inferred (energy impact, for example). Never present an estimate as a measurement.
- Scanners and triage skills attach a template `remediation`. Only `fix` skills write `remediation_source: llm`.
- Evidence must never contain a raw secret. Use `ctx.tools.redact()`.

## Checklist before enabling a skill

- [ ] `name` equals the folder name and is unique
- [ ] `requires` lists every skill whose output you read
- [ ] `applies_when` skips the skill when it cannot work (for example web-only checks on a CLI tool)
- [ ] Per-item errors are caught and counted, not raised
- [ ] File and line numbers come from tool output
- [ ] The skill never writes to the target repo
- [ ] `settings` holds every threshold and rule, so they can be tuned without editing code

