from core.schema import Finding, SkillResult, make_id


def run(ctx) -> SkillResult:
    cfg = ctx.settings or {}
    audit = getattr(ctx.tools, "run_accessibility_audit", None)
    if not callable(audit):
        return SkillResult(
            status="skipped",
            notes="Rendered audit requires a runner-provided run_accessibility_audit tool.",
            stats={"findings": 0, "errors": 0},
        )
    try:
        items = audit(ctx.repo, cfg) or []
    except Exception as exc:
        return SkillResult(status="failed", notes=f"Rendered audit failed: {type(exc).__name__}: {exc}",
                           stats={"findings": 0, "errors": 1})

    try:
        max_findings = int(cfg.get("max_findings", 200))
        max_chars = int(cfg.get("max_evidence_chars", 200))
        if max_findings < 1 or max_chars < 1:
            raise ValueError("max_findings and max_evidence_chars must be positive")
    except (TypeError, ValueError) as exc:
        return SkillResult(status="failed", notes=f"Invalid settings: {exc}",
                           stats={"findings": 0, "errors": 1})
    findings: list[Finding] = []
    seen: set[str] = set()
    errors: list[str] = []
    for item in items:
        try:
            rule_id = str(item.get("rule_id") or item.get("id") or "")
            path = str(item.get("file") or item.get("url") or "")
            if not rule_id or not path:
                errors.append("Skipped audit result without a rule id and source file or page URL.")
                continue
            line = int(item.get("line_start", item.get("line", 0)) or 0)
            fid = make_id(ctx.name, rule_id, path, line)
            if fid in seen:
                continue
            seen.add(fid)
            impact = str(item.get("impact") or item.get("severity") or "moderate").lower()
            severity = "critical" if impact in {"critical", "serious", "high"} else (
                "major" if impact in {"moderate", "medium"} else "minor"
            )
            findings.append(Finding(
                id=fid, axis=ctx.axis, rule_id=rule_id,
                title=ctx.tools.redact(str(item.get("title") or item.get("help") or rule_id)),
                severity=severity, confidence=0.95, basis="measured",
                file=path, line_start=line, line_end=int(item.get("line_end", line) or line),
                evidence=ctx.tools.redact(str(item.get("evidence") or item.get("help") or rule_id).strip())[:max_chars],
                explanation=ctx.tools.redact(str(item.get("explanation") or item.get("description") or "").strip())[:500],
                remediation=ctx.tools.redact(str(item.get("remediation") or item.get("help") or "Review the rendered accessibility issue."))[:500],
                remediation_source="tool", status="candidate", produced_by=f"{ctx.name}:axe",
            ))
            if len(findings) >= max_findings:
                break
        except (AttributeError, TypeError, ValueError) as exc:
            errors.append(f"Invalid rendered audit item: {type(exc).__name__}: {exc}")
    return SkillResult(
        findings=findings, status="failed" if errors and not findings else "ok",
        notes="\n".join(errors[:20]),
        stats={"findings": len(findings), "errors": len(errors)},
    )
