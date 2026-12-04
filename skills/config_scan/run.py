"""config_scan: per-rule file globs and regexes (data in skill.yaml). Deterministic, no model."""
import re

from core.schema import Finding, SkillResult, make_id


def run(ctx) -> SkillResult:
    cfg, t = ctx.settings, ctx.tools
    rules = [(r, re.compile(r["regex"])) for r in cfg["rules"]]
    findings, files_scanned = {}, 0
    for rel in t.iter_files(exclude=cfg["exclude"]):
        applicable = [(r, rx) for r, rx in rules if t.match_any(rel, r["files"])]
        if not applicable:
            continue
        lines = t.read_lines(rel)
        if lines is None:
            continue
        files_scanned += 1
        low = t.match_any(rel, cfg["low_confidence_paths"])
        for lineno, line in enumerate(lines, start=1):
            if len(line) > cfg["max_line_chars"]:
                continue
            for r, rx in applicable:
                if not rx.search(line):
                    continue
                key = (str(rel), lineno, r["rule_id"])
                findings[key] = Finding(
                    id=make_id(ctx.name, r["rule_id"], str(rel), lineno), axis="security", rule_id=r["rule_id"],
                    title=r["title"], severity=r["severity"],
                    confidence=round(r["confidence"] * (cfg["low_confidence_factor"] if low else 1.0), 2),
                    basis="measured", file=str(rel), line_start=lineno, line_end=lineno,
                    evidence=t.redact(line.strip())[: cfg["max_evidence_chars"]],
                    explanation=r.get("explanation", ""), remediation=r.get("remediation", ""),
                    remediation_source="template", status="candidate", produced_by=f"{ctx.name}:tool")
    out = list(findings.values())
    return SkillResult(findings=out, stats={"files_scanned": files_scanned, "rules": len(rules), "findings": len(out)})
