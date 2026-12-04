"""
Skill template: run.py

Copy the whole _template folder to skills/<your_skill_name>/ and edit.

A skill is ONE function, `run(ctx) -> SkillResult`. This file contains two complete
example bodies. Keep the one that matches the `kind` in skill.yaml and delete the other:

    run_scanner      kind: scanner                   deterministic, no LLM, produces candidates
    run_per_finding  kind: triage | severity | fix   LLM judges findings one at a time

(`discovery` skills look like run_per_finding, but loop over files or chunks instead of findings.)

Rules that keep skills portable (and keep the option of switching the runner to LangGraph):
  1. Import only data types from core.schema. NEVER import core.runner or anything else from core.
  2. Reach the repo, the LLM, the settings and other skills' results ONLY through `ctx`.
  3. Never modify the target repo. All repo access goes through ctx.tools (read-only).
  4. Never invent file paths or line numbers. Take them from tool output (scanner match, parser node).
  5. Never put a raw secret in `evidence`. Pass any text that may contain one through ctx.tools.redact().
     Reports are committed to GitHub; a leaked secret in the report is a finding against ourselves.
  6. Triage skills change `status`; they never delete findings.
  7. Handle per-item errors yourself and keep going: one bad item must not fail the whole skill.

The ctx object (provided by core/runner.py):
    ctx.name, ctx.axis, ctx.kind      from skill.yaml
    ctx.repo                          Path of the target repository (read-only)
    ctx.profile                       dict from repo_profiler (None for the profiler itself)
    ctx.requires                      list of required skill names
    ctx.settings                      skill.yaml defaults merged with pipeline.yaml overrides
    ctx.workdir                       Path for this skill's private scratch files
    ctx.findings_from(skill_name)     list[Finding] as they stand AFTER that required skill: its own output merged
                                      over everything it required (by id, later wins). Raises if not in `requires`.
    ctx.data_from(skill_name)         the non-finding `data` dict returned by a required skill
    ctx.tools.iter_files(include, exclude)   yields repo-relative Paths
    ctx.tools.read_lines(path)        list[str], or None if the file is binary or unreadable
    ctx.tools.match_any(path, globs)  True if the path matches any glob (** crosses directories)
    ctx.tools.git(*args)              read-only git query (stdout) or None; ctx.tools.run(cmd) runs an external scanner
    ctx.tools.read_context(path, line, radius)   code around a line, redacted
    ctx.tools.redact(text)            masks anything that looks like a secret
    ctx.llm(prompt, *, system=None, schema=None, tier=None, text=None)
                                      -> object with .text, .data (validated `schema` instance
                                      when schema is given), .model (name actually used).
                                      Model choice, fallbacks and logging are handled for you.
                                      `text` = raw snippet for a pinned classifier (it ignores the prompt).
                                      Raises NoModelAvailable / AllModelsFailed: catch per item (rule 7).
    SkillResult.data                  free-form dict for non-finding output (the profiler's profile)
    ctx.render_prompt(name, **vars)   renders a Jinja2 file from this skill's folder
    ctx.map(fn, items)                applies fn to items honouring fan_out.max_parallel;
                                      returns results in the same order
    ctx.log(message)                  line in the run trace
"""
import re
from typing import Literal

from pydantic import BaseModel

from core.schema import Finding, SkillResult, make_id  # data types only; see rule 1


def run(ctx) -> SkillResult:
    # Switch to run_per_finding(ctx) for triage / severity / fix skills.
    return run_scanner(ctx)


# =============================================================================
# EXAMPLE 1: scanner (kind: scanner). No LLM. Rules come from settings, not code.
# =============================================================================
def run_scanner(ctx) -> SkillResult:
    cfg = ctx.settings
    rules = [(r, re.compile(r["regex"])) for r in cfg.get("rules", [])]
    if not rules:
        return SkillResult(status="skipped", notes="No rules configured in settings.rules.")

    max_chars = cfg.get("max_evidence_chars", 200)
    findings: list[Finding] = []
    files_scanned = 0

    for path in ctx.tools.iter_files(include=cfg["include"], exclude=cfg["exclude"]):
        lines = ctx.tools.read_lines(path)
        if lines is None:  # binary or unreadable
            continue
        files_scanned += 1
        for lineno, line in enumerate(lines, start=1):
            for rule, pattern in rules:
                if not pattern.search(line):
                    continue
                findings.append(
                    Finding(
                        id=make_id(ctx.name, rule["rule_id"], str(path), lineno),
                        axis=ctx.axis,
                        rule_id=rule["rule_id"],
                        title=rule["title"],
                        severity=rule["severity"],
                        confidence=rule.get("confidence", 0.5),
                        basis=rule.get("basis", "measured"),
                        file=str(path),
                        line_start=lineno,
                        line_end=lineno,
                        evidence=ctx.tools.redact(line.strip())[:max_chars],
                        explanation=rule.get("explanation", ""),
                        # Deterministic remediation, so every finding has a fix even without LLM skills.
                        remediation=rule.get("remediation", ""),
                        remediation_source="template",
                        status="candidate",
                        produced_by=f"{ctx.name}:tool",
                    )
                )

    return SkillResult(
        findings=findings,
        stats={"files_scanned": files_scanned, "findings": len(findings)},
    )


# =============================================================================
# EXAMPLE 2: per-finding LLM skill (kind: triage). One small prompt per finding.
# =============================================================================
class Verdict(BaseModel):
    """What the model must return. Keep it tiny: small models handle small schemas well."""

    verdict: Literal["confirmed", "dismissed", "uncertain"]
    confidence: float  # the model's confidence in its OWN verdict (0 to 1)
    reason: str


def run_per_finding(ctx) -> SkillResult:
    candidates = [
        f
        for dep in ctx.requires
        for f in ctx.findings_from(dep)
        if f.status == "candidate"
    ]
    if not candidates:
        return SkillResult(status="skipped", notes="No candidate findings to triage.")

    outcomes = ctx.map(lambda f: _judge(ctx, f), candidates)  # honours fan_out.max_parallel

    updated, errors = [], []
    counts = {"confirmed": 0, "dismissed": 0, "uncertain": 0}
    for original, new, err in outcomes:
        if err:
            errors.append(f"{original.id}: {err}")
            continue  # leave the finding untouched: it stays a candidate
        updated.append(new)
        counts[new.status if new.status in counts else "uncertain"] += 1

    # Return only the findings this skill touched; later passes override earlier ones by id.
    status = "failed" if errors and not updated else "ok"
    return SkillResult(
        findings=updated,
        status=status,
        notes="\n".join(errors[:20]),
        stats={**counts, "errors": len(errors)},
    )


def _judge(ctx, finding: Finding):
    """Returns (original, updated_or_None, error_or_None). Never raises."""
    try:
        code = ctx.tools.read_context(finding.file, finding.line_start, ctx.settings.get("context_lines", 8))
        prompt = ctx.render_prompt("prompt.md", finding=finding, code_context=code, settings=ctx.settings)
        resp = ctx.llm(prompt, schema=Verdict)
        verdict: Verdict = resp.data

        if _needs_escalation(ctx, verdict):
            resp = ctx.llm(prompt, schema=Verdict, tier=ctx.settings["escalation_tier"])
            verdict = resp.data

        status = {"confirmed": "confirmed", "dismissed": "dismissed"}.get(verdict.verdict, "candidate")
        confidence = finding.confidence
        if verdict.verdict == "confirmed":
            confidence = verdict.confidence
        elif verdict.verdict == "dismissed":
            confidence = 1.0 - verdict.confidence  # Finding.confidence = confidence the issue is REAL

        updated = finding.model_copy(
            update={
                "status": status,
                "confidence": confidence,
                "explanation": f"{finding.explanation}\nTriage ({verdict.verdict}): {verdict.reason}".strip(),
                "produced_by": f"{finding.produced_by} > {ctx.name}:{resp.model}",
            }
        )
        return finding, updated, None
    except Exception as e:  # rule 7: one bad item must not fail the skill
        return finding, None, f"{type(e).__name__}: {e}"


def _needs_escalation(ctx, verdict: Verdict) -> bool:
    """Hook for re-asking a stronger tier. Off unless settings.escalation_tier is set.

    Policy for dismissing high-severity findings is still to be decided with the team;
    when it is, it belongs here.
    """
    tier = ctx.settings.get("escalation_tier")
    if not tier:
        return False
    threshold = ctx.settings.get("escalate_below_confidence", 0.7)
    return verdict.verdict == "uncertain" or verdict.confidence < threshold
