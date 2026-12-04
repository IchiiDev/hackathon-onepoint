from typing import Literal

from pydantic import BaseModel, Field

from core.schema import Finding, SkillResult


class AltTextVerdict(BaseModel):
    verdict: Literal["confirmed", "dismissed", "uncertain"]
    confidence: float = Field(ge=0, le=1)
    reason: str = Field(min_length=1, max_length=400)
    remediation: str = Field(default="", max_length=500)


def _judge(ctx, finding: Finding):
    try:
        evidence = ctx.tools.redact(finding.evidence or "")
        context = ctx.tools.redact(
            ctx.tools.read_context(finding.file, finding.line_start, int(ctx.settings.get("context_lines", 3))) or ""
        )
        safe_finding = finding.model_copy(update={
            "evidence": evidence,
            "explanation": ctx.tools.redact(finding.explanation or ""),
        })
        prompt = ctx.render_prompt(
            "prompt.md", finding=safe_finding, safe_evidence=evidence, code_context=context, settings=ctx.settings,
        )
        response = ctx.llm(prompt, schema=AltTextVerdict)
        verdict = response.data
        tier = ctx.settings.get("escalation_tier")
        threshold = float(ctx.settings.get("escalate_below_confidence", 0.65))
        if tier and (verdict.verdict == "uncertain" or verdict.confidence < threshold):
            response = ctx.llm(prompt, schema=AltTextVerdict, tier=tier)
            verdict = response.data
        confidence = verdict.confidence if verdict.verdict == "confirmed" else (
            1.0 - verdict.confidence if verdict.verdict == "dismissed" else finding.confidence
        )
        update = {
            "status": verdict.verdict if verdict.verdict != "uncertain" else "candidate",
            "confidence": confidence,
            "evidence": evidence,
            "explanation": f"{finding.explanation}\nAlt text review: {ctx.tools.redact(verdict.reason).strip()}".strip(),
            "produced_by": f"{finding.produced_by} > {ctx.name}:{response.model}",
        }
        if verdict.verdict == "confirmed" and verdict.remediation.strip():
            update["remediation"] = ctx.tools.redact(verdict.remediation.strip())
            update["remediation_source"] = "llm"
        return finding.model_copy(update=update), None
    except Exception as exc:
        return None, f"{finding.id}: {type(exc).__name__}: {exc}"


def run(ctx) -> SkillResult:
    candidates = [
        finding for finding in ctx.findings_from("markup_a11y_scan")
        if finding.status == "candidate" and finding.rule_id == "A11Y-IMG-ALT-WEAK"
    ]
    if not candidates:
        return SkillResult(status="skipped", notes="No potentially weak image alt text to review.")
    outcomes = ctx.map(lambda finding: _judge(ctx, finding), candidates)
    findings = [finding for finding, error in outcomes if finding is not None]
    errors = [error for _, error in outcomes if error]
    return SkillResult(
        findings=findings, status="failed" if errors and not findings else "ok",
        notes="\n".join(errors[:20]),
        stats={"reviewed": len(candidates), "findings": len(findings), "errors": len(errors)},
    )
