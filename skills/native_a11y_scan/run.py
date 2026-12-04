import re
from pathlib import Path

from core.schema import Finding, SkillResult, make_id


def run(ctx) -> SkillResult:
    cfg = ctx.settings or {}
    try:
        rules = [(rule, re.compile(rule["regex"])) for rule in cfg.get("rules", [])]
        max_chars = int(cfg.get("max_evidence_chars", 200))
        if max_chars < 1:
            raise ValueError("max_evidence_chars must be positive")
    except (TypeError, ValueError, re.error, KeyError) as exc:
        return SkillResult(status="failed", notes=f"Invalid settings: {exc}")

    if not rules:
        return SkillResult(status="skipped", notes="No native accessibility rules configured.")

    findings: list[Finding] = []
    errors: list[str] = []
    files_scanned = 0
    include = cfg.get("include", ["**/*.xml", "**/*.swift", "**/*.dart", "**/*.kt", "**/*.java", "**/*.jsx", "**/*.tsx"])
    for path in ctx.tools.iter_files(include=include, exclude=cfg.get("exclude", [])):
        try:
            lines = ctx.tools.read_lines(path)
            if lines is None:
                continue
            files_scanned += 1
            rel = str(Path(path).as_posix())
            for line_no, line in enumerate(lines, start=1):
                for rule, pattern in rules:
                    if not pattern.search(line):
                        continue
                    findings.append(Finding(
                        id=make_id(ctx.name, rule["rule_id"], rel, line_no),
                        axis=ctx.axis, rule_id=rule["rule_id"], title=rule["title"],
                        severity=rule.get("severity", "major"),
                        confidence=float(rule.get("confidence", 0.65)), basis="estimated",
                        file=rel, line_start=line_no, line_end=line_no,
                        evidence=ctx.tools.redact(line.strip())[:max_chars],
                        explanation=rule.get("explanation", ""),
                        remediation=rule.get("remediation", "Add an accessible name and equivalent interaction."),
                        remediation_source="template", status="candidate",
                        produced_by=f"{ctx.name}:tool",
                    ))
        except Exception as exc:
            errors.append(f"{path}: {type(exc).__name__}: {exc}")
    return SkillResult(findings=findings, status="failed" if errors and not findings else "ok",
                       notes="\n".join(errors[:20]),
                       stats={"files_scanned": files_scanned, "findings": len(findings), "errors": len(errors)})
