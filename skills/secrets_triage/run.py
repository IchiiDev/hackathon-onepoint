from typing import Literal

from pydantic import BaseModel

from core.schema import Finding, SkillResult


class Verdict(BaseModel):
    verdict: Literal["confirmed", "dismissed", "uncertain"]
    confidence: float
    reason: str


def run(ctx) -> SkillResult:
    candidates = [
        f
        for dep in ctx.requires
        for f in ctx.findings_from(dep)
        if f.status == "candidate"
    ]
    if not candidates:
        return SkillResult(status="skipped", notes="No candidate findings to triage.")

    outcomes = ctx.map(lambda f: _judge(ctx, f), candidates)

    updated: list[Finding] = []
    errors: list[str] = []
    counts = {"confirmed": 0, "dismissed": 0, "uncertain": 0}

    for original, new_finding, err in outcomes:
        if err or new_finding is None:
            errors.append(f"{original.id}: {err}")
            continue
        updated.append(new_finding)
        bucket = new_finding.status if new_finding.status in counts else "uncertain"
        counts[bucket] += 1

    status = "failed" if errors and not updated else "ok"
    return SkillResult(
        findings=updated,
        status=status,
        notes="\n".join(errors[:20]),
        stats={**counts, "errors": len(errors)},
    )


def _needs_escalation(ctx, verdict: Verdict) -> bool:
    tier = ctx.settings.get("escalation_tier")
    if not tier:
        return False
    threshold = float(ctx.settings.get("escalate_below_confidence", 0.7))
    return verdict.verdict == "uncertain" or verdict.confidence < threshold


def _judge(ctx, finding: Finding):
    try:
        radius = int(ctx.settings.get("context_lines", 6))
        raw_context = ctx.tools.read_context(finding.file, finding.line_start, radius)
        safe_context = ctx.tools.redact(raw_context or "")
        safe_evidence = ctx.tools.redact(finding.evidence or "")

        prompt = ctx.render_prompt(
            "prompt.md",
            finding=finding,
            safe_evidence=safe_evidence,
            code_context=safe_context,
            settings=ctx.settings,
        )

        resp = ctx.llm(prompt, schema=Verdict)
        verdict: Verdict = resp.data
        model_used = resp.model

        if _needs_escalation(ctx, verdict):
            escalated = ctx.llm(prompt, schema=Verdict, tier=ctx.settings["escalation_tier"])
            verdict = escalated.data
            model_used = escalated.model

        status = {
            "confirmed": "confirmed",
            "dismissed": "dismissed",
            "uncertain": "uncertain",
        }.get(verdict.verdict, "uncertain")

        clamped_conf = max(0.0, min(1.0, float(verdict.confidence)))
        confidence = clamped_conf if verdict.verdict == "confirmed" else (
            1.0 - clamped_conf if verdict.verdict == "dismissed" else finding.confidence
        )

        safe_reason = ctx.tools.redact(verdict.reason).strip()
        updated = finding.model_copy(
            update={
                "status": status,
                "confidence": confidence,
                "evidence": safe_evidence,
                "explanation": (
                    f"{finding.explanation}\n"
                    f"Triage ({verdict.verdict}, conf={clamped_conf:.2f}): {safe_reason}"
                ).strip(),
                "produced_by": f"{finding.produced_by} > {ctx.name}:{model_used}",
            }
        )
        return finding, updated, None
    except Exception as exc:  # rule 7: one bad item must not fail the skill
        return finding, None, f"{type(exc).__name__}: {exc}"