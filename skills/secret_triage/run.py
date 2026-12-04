"""secret_triage: one finding per model call. Returns only the findings it touched (the runner merges by id)."""
from typing import Literal

from pydantic import BaseModel

from core.schema import Finding, SkillResult


class Verdict(BaseModel):
    verdict: Literal["confirmed", "dismissed", "uncertain"]
    confidence: float
    reason: str


def run(ctx) -> SkillResult:
    candidates = [f for dep in ctx.requires for f in ctx.findings_from(dep) if f.status == "candidate"]
    if not candidates:
        return SkillResult(status="skipped", notes="No candidate findings to triage.")
    outcomes = ctx.map(lambda f: _judge(ctx, f), candidates)
    updated, errors, counts = [], [], {"confirmed": 0, "dismissed": 0, "uncertain": 0}
    for original, new, err in outcomes:
        if err:
            errors.append(f"{original.id}: {err}")
            continue
        updated.append(new)
        counts[new.status if new.status in counts else "uncertain"] += 1
    return SkillResult(findings=updated, status="failed" if errors and not updated else "ok",
                       notes="\n".join(errors[:20]), stats={**counts, "errors": len(errors)})


def _judge(ctx, finding: Finding):
    """Returns (original, updated_or_None, error_or_None). Never raises."""
    try:
        code = ctx.tools.read_context(finding.file, finding.line_start, ctx.settings["context_lines"])
        prompt = ctx.render_prompt("prompt.md", finding=finding, code_context=code, settings=ctx.settings)
        resp = ctx.llm(prompt, schema=Verdict, text=f"{finding.rule_id}: {finding.evidence}")
        v: Verdict = resp.data
        note = ""
        if _needs_escalation(ctx, finding, v):
            try:
                resp2 = ctx.llm(prompt, schema=Verdict, tier=ctx.settings["escalation_tier"], text=None)
                v, resp = resp2.data, resp2
                note = " (escalated)"
            except Exception as e:  # escalation failed: stay conservative
                if v.verdict == "dismissed":
                    v = Verdict(verdict="uncertain", confidence=0.5,
                                reason=f"dismissal could not be confirmed by a stronger model ({type(e).__name__})")
                elif v.verdict == "uncertain":
                    pass
        status = {"confirmed": "confirmed", "dismissed": "dismissed"}.get(v.verdict, "candidate")
        conf = finding.confidence
        if v.verdict == "confirmed":
            conf = max(v.confidence, 0.0)
        elif v.verdict == "dismissed":
            conf = round(1.0 - v.confidence, 2)
        updated = finding.model_copy(update={
            "status": status, "confidence": min(max(conf, 0.0), 1.0),
            "explanation": f"{finding.explanation}\nTriage ({v.verdict}{note}): {v.reason}".strip(),
            "produced_by": f"{finding.produced_by} > {ctx.name}:{resp.model}"})
        return finding, updated, None
    except Exception as e:
        return finding, None, f"{type(e).__name__}: {e}"


def _needs_escalation(ctx, finding: Finding, v: Verdict) -> bool:
    """Policy hook. A stronger tier re-checks unsure verdicts and, by default, every dismissal of a serious finding."""
    if not ctx.settings.get("escalation_tier"):
        return False
    if v.verdict == "uncertain" or v.confidence < ctx.settings.get("escalate_below_confidence", 0.7):
        return True
    return v.verdict == "dismissed" and finding.severity in ctx.settings.get("confirm_dismissal_severities", [])
