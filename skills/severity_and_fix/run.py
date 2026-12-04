from typing import Literal

from pydantic import BaseModel, Field

from core.schema import Finding, SkillResult


class SeverityAndFix(BaseModel):
    severity: Literal["critical", "major", "minor"]
    remediation: str = Field(min_length=5)
    rationale: str = Field(min_length=3)


def _collect_targets(ctx) -> list[Finding]:
    include_candidates = bool(ctx.settings.get("include_candidates_if_untriaged", True))
    allowed_statuses = {"confirmed"} | ({"candidate"} if include_candidates else set())

    by_id: dict[str, Finding] = {}
    for dep in ctx.requires:
        try:
            for f in ctx.findings_from(dep):
                if f.status == "dismissed":
                    by_id.pop(f.id, None)
                    continue
                if f.status in allowed_statuses:
                    by_id[f.id] = f
        except Exception as exc:
            ctx.log(f"[{ctx.name}] skipped dependency '{dep}': {type(exc).__name__}: {exc}")
    return list(by_id.values())


def _enrich_finding(ctx, finding: Finding):
    try:
        radius = int(ctx.settings.get("context_lines", 8))
        raw_ctx = ctx.tools.read_context(finding.file, finding.line_start, radius)
        safe_ctx = ctx.tools.redact(raw_ctx or "")
        safe_ev = ctx.tools.redact(finding.evidence or "")

        prompt = ctx.render_prompt(
            "prompt.md",
            finding=finding,
            safe_evidence=safe_ev,
            code_context=safe_ctx,
            settings=ctx.settings,
        )
        resp = ctx.llm(prompt, schema=SeverityAndFix)
        out: SeverityAndFix = resp.data

        safe_fix = ctx.tools.redact(out.remediation).strip()
        safe_rationale = ctx.tools.redact(out.rationale).strip()

        updated = finding.model_copy(
            update={
                "severity": out.severity,
                "remediation": safe_fix,
                "remediation_source": "llm",
                "explanation": (
                    f"{finding.explanation}\n"
                    f"Severity ({out.severity}): {safe_rationale}"
                ).strip(),
                "produced_by": f"{finding.produced_by} > {ctx.name}:{resp.model}",
            }
        )
        return finding, updated, None
    except Exception as exc:
        return finding, None, f"{type(exc).__name__}: {exc}"


def run(ctx) -> SkillResult:
    targets = _collect_targets(ctx)
    if not targets:
        return SkillResult(status="skipped", notes="No active findings to normalize severity and fix.")

    outcomes = ctx.map(lambda f: _enrich_finding(ctx, f), targets)
    updated: list[Finding] = []
    errors: list[str] = []

    for original, new_finding, err in outcomes:
        if err or new_finding is None:
            errors.append(f"{original.id}: {err}")
            continue
        updated.append(new_finding)

    status = "failed" if errors and not updated else "ok"
    return SkillResult(
        findings=updated,
        status=status,
        notes="\n".join(errors[:20]),
        stats={
            "processed": len(updated),
            "errors": len(errors),
        },
    )