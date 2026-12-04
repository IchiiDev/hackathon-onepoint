"""Per-asset LLM judgement that preserves measured evidence."""

from typing import Literal

from pydantic import BaseModel, Field

from core.schema import Finding, SkillResult


class Verdict(BaseModel):
    verdict: Literal["confirmed", "dismissed", "uncertain"]
    confidence: float = Field(ge=0, le=1)
    reason: str = Field(min_length=1, max_length=400)
    remediation: str = Field(default="", max_length=500)


def _judge(ctx, finding: Finding):
    try:
        evidence = ctx.tools.redact(finding.evidence or "")
        prompt = ctx.render_prompt("prompt.md", finding=finding, safe_evidence=evidence,
                                   settings=ctx.settings)
        response = ctx.llm(prompt, schema=Verdict)
        verdict = response.data
        tier = ctx.settings.get("escalation_tier")
        if tier and (verdict.verdict == "uncertain" or verdict.confidence < float(ctx.settings.get("escalate_below_confidence", 0.65))):
            response = ctx.llm(prompt, schema=Verdict, tier=tier)
            verdict = response.data
        confidence = verdict.confidence if verdict.verdict == "confirmed" else (
            1 - verdict.confidence if verdict.verdict == "dismissed" else finding.confidence)
        update = {
            "status": verdict.verdict, "confidence": confidence, "evidence": evidence,
            "explanation": f"{finding.explanation}\nTriage: {ctx.tools.redact(verdict.reason)}",
            "produced_by": f"{finding.produced_by} > {ctx.name}:{response.model}",
        }
        if verdict.verdict == "confirmed" and verdict.remediation.strip():
            update["remediation"] = ctx.tools.redact(verdict.remediation.strip())
            update["remediation_source"] = "llm"
        return finding.model_copy(update=update), None
    except Exception as exc:
        return None, f"{finding.id}: {type(exc).__name__}: {exc}"


def run(ctx) -> SkillResult:
    candidates = [finding for finding in ctx.findings_from("asset_weight_scan")
                  if finding.status == "candidate"]
    if not candidates:
        return SkillResult(status="skipped", notes="No asset candidates to triage.")
    outcomes = ctx.map(lambda finding: _judge(ctx, finding), candidates)
    findings = [finding for finding, _ in outcomes if finding is not None]
    errors = [error for _, error in outcomes if error]
    return SkillResult(findings=findings, status="failed" if errors and not findings else "ok",
                       notes="\n".join(errors[:20]), stats={"reviewed": len(candidates),
                       "confirmed": sum(f.status == "confirmed" for f in findings),
                       "dismissed": sum(f.status == "dismissed" for f in findings),
                       "uncertain": sum(f.status == "uncertain" for f in findings), "errors": len(errors)})
