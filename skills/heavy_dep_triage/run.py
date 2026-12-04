"""Per-finding LLM triage for dependency candidates."""

from typing import Literal

from pydantic import BaseModel, Field

from core.schema import Finding, SkillResult


class Verdict(BaseModel):
    verdict: Literal["confirmed", "dismissed", "uncertain"]
    confidence: float = Field(ge=0, le=1)
    reason: str = Field(min_length=1, max_length=400)


def _judge(ctx, finding: Finding):
    try:
        safe_evidence = ctx.tools.redact(finding.evidence or "")
        context = ctx.tools.read_context(finding.file, finding.line_start,
                                         int(ctx.settings.get("context_lines", 8)))
        prompt = ctx.render_prompt("prompt.md", finding=finding, safe_evidence=safe_evidence,
                                   code_context=ctx.tools.redact(context or ""), settings=ctx.settings)
        response = ctx.llm(prompt, schema=Verdict)
        verdict = response.data
        tier = ctx.settings.get("escalation_tier")
        if tier and (verdict.verdict == "uncertain" or verdict.confidence < float(ctx.settings.get("escalate_below_confidence", 0.65))):
            response = ctx.llm(prompt, schema=Verdict, tier=tier)
            verdict = response.data
        confidence = verdict.confidence if verdict.verdict == "confirmed" else (
            1 - verdict.confidence if verdict.verdict == "dismissed" else finding.confidence)
        updated = finding.model_copy(update={
            "status": verdict.verdict, "confidence": confidence, "evidence": safe_evidence,
            "explanation": f"{finding.explanation}\nTriage: {ctx.tools.redact(verdict.reason)}",
            "produced_by": f"{finding.produced_by} > {ctx.name}:{response.model}",
        })
        return updated, None
    except Exception as exc:
        return None, f"{finding.id}: {type(exc).__name__}: {exc}"


def run(ctx) -> SkillResult:
    candidates = [finding for dependency in ctx.requires for finding in ctx.findings_from(dependency)
                  if finding.status == "candidate"]
    if not candidates:
        return SkillResult(status="skipped", notes="No dependency candidates to triage.")
    outcomes = ctx.map(lambda finding: _judge(ctx, finding), candidates)
    findings = [finding for finding, _ in outcomes if finding is not None]
    errors = [error for _, error in outcomes if error]
    return SkillResult(findings=findings, status="failed" if errors and not findings else "ok",
                       notes="\n".join(errors[:20]), stats={"reviewed": len(candidates),
                       "confirmed": sum(f.status == "confirmed" for f in findings),
                       "dismissed": sum(f.status == "dismissed" for f in findings),
                       "uncertain": sum(f.status == "uncertain" for f in findings), "errors": len(errors)})
