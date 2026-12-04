from typing import Literal

from pydantic import BaseModel, Field

from core.schema import Finding, SkillResult


class SeverityReview(BaseModel):
    severity: Literal["critical", "major", "minor"]
    rationale: str = Field(min_length=1, max_length=400)


def _review(ctx, finding: Finding):
    try:
        evidence = ctx.tools.redact(finding.evidence or "")
        context = ctx.tools.redact(
            ctx.tools.read_context(
                finding.file, finding.line_start, int(ctx.settings.get("context_lines", 6))
            ) or ""
        )
        safe_finding = finding.model_copy(update={
            "evidence": evidence,
            "explanation": ctx.tools.redact(finding.explanation or ""),
        })
        prompt = ctx.render_prompt(
            "prompt.md", finding=safe_finding, safe_evidence=evidence,
            code_context=context, settings=ctx.settings,
        )
        response = ctx.llm(prompt, schema=SeverityReview)
        updated = finding.model_copy(update={
            "severity": response.data.severity,
            "explanation": f"{finding.explanation}\nAccessibility impact: {ctx.tools.redact(response.data.rationale).strip()}".strip(),
            "produced_by": f"{finding.produced_by} > {ctx.name}:{response.model}",
        })
        return updated, None
    except Exception as exc:
        return None, f"{finding.id}: {type(exc).__name__}: {exc}"


def run(ctx) -> SkillResult:
    by_id: dict[str, Finding] = {}
    errors: list[str] = []
    for dependency in ctx.requires:
        try:
            for finding in ctx.findings_from(dependency):
                if finding.status in {"candidate", "confirmed"}:
                    by_id[finding.id] = finding
        except Exception as exc:
            errors.append(f"{dependency}: {type(exc).__name__}: {exc}")
    findings = list(by_id.values())
    if not findings:
        return SkillResult(status="failed" if errors else "skipped",
                           notes="\n".join(errors[:20]) if errors else "No active accessibility findings to prioritize.")
    outcomes = ctx.map(lambda finding: _review(ctx, finding), findings)
    updated = [finding for finding, error in outcomes if finding is not None]
    errors.extend(error for _, error in outcomes if error)
    return SkillResult(
        findings=updated, status="failed" if errors and not updated else "ok",
        notes="\n".join(errors[:20]),
        stats={"processed": len(updated), "errors": len(errors)},
    )
