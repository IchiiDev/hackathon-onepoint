"""security_severity: deterministic adjustments from evidence. Returns only the findings whose severity changed."""
from core.schema import SkillResult

LEVELS = ["minor", "major", "critical"]


def run(ctx) -> SkillResult:
    cfg, t = ctx.settings, ctx.tools
    seen, changed = {}, []
    for dep in ctx.requires:
        for f in ctx.findings_from(dep):
            seen[f.id] = f  # later skills in `requires` order override: they carry the triage verdicts
    for f in seen.values():
        if f.status == "dismissed":
            continue
        sev, why = f.severity, []
        forced = cfg["severity_by_rule"].get(f.rule_id)
        if forced and forced != sev:
            sev, why = forced, [f"severity set to {forced} for rule {f.rule_id} in the settings"]
        elif f.file and t.match_any(f.file, cfg["downgrade_paths"]) and LEVELS.index(sev) > 0:
            sev = LEVELS[LEVELS.index(sev) - 1]
            why = ["located in a test, doc or example path"]
        elif f.status == "candidate" and f.confidence < cfg["downgrade_unverified_below_confidence"] and LEVELS.index(sev) > 0:
            sev = LEVELS[LEVELS.index(sev) - 1]
            why = [f"not verified by triage and confidence {f.confidence:.2f} is low"]
        if sev != f.severity:
            changed.append(f.model_copy(update={
                "severity": sev,
                "explanation": f"{f.explanation}\nSeverity {f.severity} -> {sev}: {why[0]}.".strip(),
                "produced_by": f"{f.produced_by} > {ctx.name}:rules"}))
    return SkillResult(findings=changed, stats={"reviewed": len(seen), "adjusted": len(changed)})
