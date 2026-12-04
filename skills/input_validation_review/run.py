from typing import Literal

from pydantic import BaseModel, Field

from core.schema import Finding, SkillResult, make_id


class ValidationReview(BaseModel):
    missing_validation: bool
    severity: Literal["critical", "major", "minor"] = "major"
    confidence: float = Field(default=0.6, ge=0.0, le=1.0)
    reason: str


def _review_entry(ctx, entry: Finding):
    try:
        radius = int(ctx.settings.get("context_lines", 18))
        raw_ctx = ctx.tools.read_context(entry.file, entry.line_start, radius)
        safe_ctx = ctx.tools.redact(raw_ctx or "")
        safe_ev = ctx.tools.redact(entry.evidence or "")

        prompt = ctx.render_prompt(
            "prompt.md",
            entry=entry,
            safe_evidence=safe_ev,
            code_context=safe_ctx,
            settings=ctx.settings,
        )
        resp = ctx.llm(prompt, schema=ValidationReview)
        review: ValidationReview = resp.data
        model_used = resp.model

        tier = ctx.settings.get("escalation_tier")
        threshold = float(ctx.settings.get("escalate_below_confidence", 0.7))
        if tier and review.confidence < threshold:
            esc = ctx.llm(prompt, schema=ValidationReview, tier=tier)
            review = esc.data
            model_used = esc.model

        if not review.missing_validation:
            return entry, None, None

        fid = make_id(ctx.name, "VAL-INPUT-001", entry.file, entry.line_start)
        safe_reason = ctx.tools.redact(review.reason).strip()
        finding = Finding(
            id=fid,
            axis=ctx.axis,
            rule_id="VAL-INPUT-001",
            title=f"Potentially unvalidated input at {entry.file}:{entry.line_start}",
            severity=review.severity,
            confidence=max(0.0, min(1.0, float(review.confidence))),
            basis="estimated",
            file=entry.file,
            line_start=entry.line_start,
            line_end=entry.line_end,
            evidence=safe_ev,
            explanation=f"Entry point review ({model_used}): {safe_reason}",
            remediation="Validate and constrain all external inputs with a strict schema (e.g., Pydantic, Zod, or explicit type/range checks) before processing.",
            remediation_source="llm",
            status="candidate",
            produced_by=f"{ctx.name}:{model_used}",
        )
        return entry, finding, None
    except Exception as exc:
        return entry, None, f"{type(exc).__name__}: {exc}"


def run(ctx) -> SkillResult:
    entries = [
        f
        for dep in ctx.requires
        for f in ctx.findings_from(dep)
        if f.status in {"candidate", "confirmed"}
    ]
    if not entries:
        return SkillResult(status="skipped", notes="No entry points found to review for input validation.")

    outcomes = ctx.map(lambda e: _review_entry(ctx, e), entries)
    findings: list[Finding] = []
    errors: list[str] = []

    for entry, created, err in outcomes:
        if err:
            errors.append(f"{entry.id}: {err}")
            continue
        if created is not None:
            findings.append(created)

    status = "failed" if errors and not findings else "ok"
    return SkillResult(
        findings=findings,
        status=status,
        notes="\n".join(errors[:20]),
        stats={
            "entry_points_reviewed": len(entries),
            "validation_gaps": len(findings),
            "errors": len(errors),
        },
    )