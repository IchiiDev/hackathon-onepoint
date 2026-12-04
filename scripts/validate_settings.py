#!/usr/bin/env python3
"""
validate_settings.py - catch configuration mistakes before a run.

Checks settings/pipeline.yaml, settings/models.yaml (with their .local overrides) and every skills/*/skill.yaml:
  - required sections and legal values
  - every tier / pinned alias / endpoint / provider reference exists
  - severity thresholds are ordered
  - skill folders match their name, `requires` exist, and there are no dependency cycles
Exit code 1 if there are errors. Warnings do not fail the check.

Usage:  python scripts/validate_settings.py
"""
import sys
from pathlib import Path

from _common import SKILLS, load_layered, load_yaml

AXES = {"security", "green_it", "accessibility", "general_practices"}
SKILL_AXES = AXES | {"core"}
KINDS = {"scanner", "triage", "discovery", "severity", "fix"}
MODES = {"hybrid", "local_only", "cloud_only"}
SEVERITIES = ["minor", "major", "critical"]
BACKENDS = {"ollama", "cloud", "setfit"}
VERDICTS = {"confirmed", "dismissed", "uncertain"}
FALLBACK_ON = {"rate_limit", "quota_exhausted", "auth_error", "timeout", "server_error",
               "model_unavailable", "invalid_output"}
REPORT_FORMATS = {"markdown", "json"}

errors, warnings = [], []


def err(msg):
    errors.append(msg)


def warn(msg):
    warnings.append(msg)


def check_model_ref(where, model, tiers, registry):
    if model in (None, {}):
        return
    if not isinstance(model, dict):
        return err(f"{where}: model must be a mapping")
    if "tier" in model and model["tier"] not in tiers:
        err(f"{where}: unknown tier '{model['tier']}' (known: {', '.join(sorted(tiers))})")
    for alias in model.get("pin", []) or []:
        if alias not in registry:
            err(f"{where}: pinned alias '{alias}' is not in models.yaml")
    if "fallback_tier" in model and model["fallback_tier"] not in tiers:
        err(f"{where}: unknown fallback_tier '{model['fallback_tier']}'")
    if "tier" not in model and "pin" not in model:
        err(f"{where}: model needs 'tier' or 'pin'")


def check_models(models):
    registry = models.get("models", {}) or {}
    tiers = models.get("tiers", {}) or {}
    endpoints = models.get("endpoints", {}) or {}
    providers = models.get("providers", {}) or {}
    if not registry:
        err("models.yaml: 'models' registry is empty")
    for alias, m in registry.items():
        w = f"models.yaml: model '{alias}'"
        backend = m.get("backend")
        if backend not in BACKENDS:
            err(f"{w}: backend must be one of {sorted(BACKENDS)}")
        if not m.get("id"):
            err(f"{w}: missing id")
        if backend == "ollama" and m.get("endpoint") not in endpoints:
            err(f"{w}: unknown endpoint '{m.get('endpoint')}'")
        if backend == "cloud" and m.get("provider") not in providers:
            err(f"{w}: unknown provider '{m.get('provider')}'")
        if backend == "setfit":
            mapping = m.get("label_to_verdict") or {}
            if not mapping:
                err(f"{w}: setfit model needs label_to_verdict")
            for label, verdict in mapping.items():
                if verdict not in VERDICTS:
                    err(f"{w}: label {label} maps to unknown verdict '{verdict}'")
    for name, t in tiers.items():
        for key in ("prefer", "fallback"):
            for alias in t.get(key, []) or []:
                if alias not in registry:
                    err(f"models.yaml: tier '{name}' {key} lists unknown model '{alias}'")
                elif registry[alias].get("backend") == "setfit":
                    err(f"models.yaml: tier '{name}' lists classifier '{alias}'; classifiers can only be pinned")
        if not (t.get("prefer") or t.get("fallback")):
            err(f"models.yaml: tier '{name}' is empty")
    for cond in (models.get("failover", {}) or {}).get("fallback_on", []) or []:
        if cond not in FALLBACK_ON:
            err(f"models.yaml: unknown failover condition '{cond}'")
    on_fail = (models.get("failover", {}) or {}).get("on_all_failed", "skip")
    if on_fail not in ("skip", "fail"):
        err("models.yaml: failover.on_all_failed must be skip or fail")
    return registry, tiers


def check_pipeline(pipe, tiers, registry):
    for key in ("target", "run", "axes", "report", "skills"):
        if key not in pipe:
            err(f"pipeline.yaml: missing section '{key}'")
    mode = (pipe.get("run") or {}).get("mode")
    if mode not in MODES:
        err(f"pipeline.yaml: run.mode must be one of {sorted(MODES)}, got {mode!r}")
    for axis in (pipe.get("axes") or {}):
        if axis not in AXES:
            err(f"pipeline.yaml: unknown axis '{axis}'")
    rep = pipe.get("report") or {}
    if "language" in rep and rep["language"] != "en":
        err("pipeline.yaml: report.language was removed; the report is English only")
    for f in rep.get("formats", []) or []:
        if f not in REPORT_FORMATS:
            err(f"pipeline.yaml: unknown report format '{f}'")
    if rep.get("min_severity") not in SEVERITIES:
        err(f"pipeline.yaml: report.min_severity must be one of {SEVERITIES}")
    for sev in rep.get("include_statuses", []) or []:
        if sev not in ("confirmed", "candidate", "dismissed"):
            err(f"pipeline.yaml: unknown status '{sev}' in report.include_statuses")
    skills = pipe.get("skills") or {}
    for name, entry in skills.items():
        w = f"pipeline.yaml: skill '{name}'"
        if not isinstance(entry, dict) or not isinstance(entry.get("enabled"), bool):
            err(f"{w}: needs a mapping with a boolean 'enabled'")
            continue
        check_model_ref(w, entry.get("model"), tiers, registry)
        for key, val in ((entry.get("settings") or {}).items()):
            if key.startswith("thresholds"):
                try:
                    vals = [val[s] for s in SEVERITIES]
                except (KeyError, TypeError):
                    err(f"{w}: {key} needs minor, major and critical")
                    continue
                if not (vals[0] < vals[1] < vals[2]):
                    err(f"{w}: {key} must increase from minor to critical, got {vals}")
    return skills


def load_skill_folders():
    found = {}
    if not SKILLS.exists():
        return found
    for d in sorted(SKILLS.iterdir()):
        if d.is_dir() and not d.name.startswith("_") and (d / "skill.yaml").exists():
            found[d.name] = (d, load_yaml(d / "skill.yaml"))
    return found


def check_skill_folders(folders, catalog, tiers, registry):
    names = set(folders)
    for folder, (path, sk) in folders.items():
        w = f"skills/{folder}"
        if sk.get("name") != folder:
            err(f"{w}: skill.yaml name '{sk.get('name')}' must equal the folder name")
        if sk.get("axis") not in SKILL_AXES:
            err(f"{w}: axis must be one of {sorted(SKILL_AXES)}")
        if sk.get("kind") not in KINDS:
            err(f"{w}: kind must be one of {sorted(KINDS)}")
        if not (path / "run.py").exists():
            err(f"{w}: missing run.py")
        if sk.get("kind") in ("triage", "discovery", "fix") and not sk.get("model"):
            warn(f"{w}: kind '{sk.get('kind')}' normally declares a model ")
        if sk.get("kind") == "scanner" and sk.get("model"):
            warn(f"{w}: scanners do not use an LLM; the model block is ignored")
        if sk.get("model") and not (path / "prompt.md").exists():
            warn(f"{w}: declares a model but has no prompt.md")
        check_model_ref(w, sk.get("model"), tiers, registry)
        for dep in sk.get("requires", []) or []:
            if dep not in names:
                (warn if dep in catalog else err)(
                    f"{w}: requires '{dep}' which has no folder yet"
                    + (" (it is in the catalog: the runner ignores it until it exists and runs with the other requirements)" if dep in catalog else ""))
        if folder not in catalog:
            warn(f"{w}: not listed in pipeline.yaml skills, so it is disabled unless skill.yaml enables it")
    # cycle detection
    graph = {n: [d for d in (folders[n][1].get("requires") or []) if d in names] for n in names}
    state = {}

    def visit(n, stack):
        if state.get(n) == 1:
            err("dependency cycle: " + " -> ".join(stack + [n]))
            return
        if state.get(n) == 2:
            return
        state[n] = 1
        for d in graph[n]:
            visit(d, stack + [n])
        state[n] = 2

    for n in graph:
        visit(n, [])


def main():
    pipe = load_layered("pipeline")
    models = load_layered("models")
    registry, tiers = check_models(models)
    catalog = check_pipeline(pipe, tiers, registry)
    folders = load_skill_folders()
    check_skill_folders(folders, set(catalog), tiers, registry)

    missing = [n for n in catalog if n not in folders]
    enabled = [n for n, e in catalog.items() if isinstance(e, dict) and e.get("enabled")]
    print(f"models: {len(registry)} registered, {len(tiers)} tiers")
    print(f"skills: {len(catalog)} in catalog, {len(enabled)} enabled, {len(folders)} implemented "
          f"({len(missing)} catalog entries without a folder yet)")
    for w in warnings:
        print(f"WARNING  {w}")
    for e in errors:
        print(f"ERROR    {e}")
    print("OK" if not errors else f"FAILED: {len(errors)} error(s)")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
