from typing import Literal

from pydantic import BaseModel, Field

from core.schema import Finding, SkillResult


class Verdict(BaseModel):
    verdict: Literal["confirmed", "dismissed", "uncertain"]
    confidence: float = Field(ge=0, le=1)
    reason: str = Field(min_length=1, max_length=400)


def _judge(ctx, finding: Finding):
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
        response = ctx.llm(prompt, schema=Verdict)
        verdict = response.data
        tier = ctx.settings.get("escalation_tier")
        threshold = float(ctx.settings.get("escalate_below_confidence", 0.7))
        if tier and (verdict.verdict == "uncertain" or verdict.confidence < threshold):
            response = ctx.llm(prompt, schema=Verdict, tier=tier)
            verdict = response.data
        confidence = verdict.confidence if verdict.verdict == "confirmed" else (
            1.0 - verdict.confidence if verdict.verdict == "dismissed" else finding.confidence
        )
        updated = finding.model_copy(update={
            "status": verdict.verdict if verdict.verdict != "uncertain" else "candidate",
            "confidence": confidence,
            "evidence": evidence,
            "explanation": f"{finding.explanation}\nAccessibility triage: {ctx.tools.redact(verdict.reason).strip()}".strip(),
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
                by_id[finding.id] = finding
        except Exception as exc:
            errors.append(f"{dependency}: {type(exc).__name__}: {exc}")
    candidates = [finding for finding in by_id.values() if finding.status == "candidate"]
    if not candidates:
        return SkillResult(
            status="failed" if errors else "skipped",
            notes="\n".join(errors[:20]) if errors else "No accessibility candidates to triage.",
            stats={"confirmed": 0, "dismissed": 0, "uncertain": 0, "errors": len(errors)},
        )
    outcomes = ctx.map(lambda finding: _judge(ctx, finding), candidates)
    findings = [finding for finding, error in outcomes if finding is not None]
    errors.extend(error for _, error in outcomes if error)
    return SkillResult(
        findings=findings, status="failed" if errors and not findings else "ok",
        notes="\n".join(errors[:20]),
        stats={
            "confirmed": sum(f.status == "confirmed" for f in findings),
            "dismissed": sum(f.status == "dismissed" for f in findings),
            "uncertain": sum(f.status == "uncertain" for f in findings),
            "errors": len(errors),
        },
    )
