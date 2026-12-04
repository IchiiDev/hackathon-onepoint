"""Bounded LLM discovery with validated, source-grounded locations."""

import re
from dataclasses import dataclass

from pydantic import BaseModel, Field

from core.schema import Finding, SkillResult, make_id


HOT_MARKER = re.compile(r"\b(?:for|while|map|filter|reduce|sort|sorted|groupby|collect|parallelStream)\b")


class Issue(BaseModel):
    line: int
    title: str = Field(min_length=1, max_length=120)
    explanation: str = Field(min_length=1, max_length=500)
    remediation: str = Field(min_length=1, max_length=500)
    confidence: float = Field(ge=0, le=1)


class Review(BaseModel):
    issues: list[Issue] = Field(max_length=1)


@dataclass(frozen=True)
class Candidate:
    path: str
    line: int
    numbered_code: str
    evidence_by_line: dict[int, str]


def _candidates(ctx, cfg, errors: list[str]) -> tuple[list[Candidate], int]:
    radius = int(cfg.get("context_radius", 12))
    max_lines = int(cfg.get("max_file_lines", 1500))
    max_files = int(cfg.get("max_files", 100))
    max_reviews = int(cfg.get("max_reviews", 30))
    selected: list[Candidate] = []
    scanned = 0
    for path in ctx.tools.iter_files(include=cfg.get("include", ["**/*"]), exclude=cfg.get("exclude", [])):
        if scanned >= max_files or len(selected) >= max_reviews:
            break
        try:
            lines = ctx.tools.read_lines(path)
            if lines is None or len(lines) > max_lines:
                continue
            scanned += 1
            last_end = 0
            for number, line in enumerate(lines, 1):
                if number <= last_end or not HOT_MARKER.search(line):
                    continue
                start, end = max(1, number - radius), min(len(lines), number + radius)
                evidence = {i: ctx.tools.redact(lines[i - 1]).strip()[:200]
                            for i in range(start, end + 1)}
                snippet = "\n".join(f"{i}: {evidence[i]}" for i in evidence)
                selected.append(Candidate(str(path), number, snippet, evidence))
                last_end = end
                if len(selected) >= max_reviews:
                    break
        except (OSError, ValueError) as exc:
            errors.append(f"{path}: {type(exc).__name__}: {exc}")
    return selected, scanned


def _review(ctx, candidate: Candidate, threshold: float):
    try:
        prompt = ctx.render_prompt("prompt.md", file=candidate.path,
                                   candidate_line=candidate.line, code=candidate.numbered_code,
                                   settings=ctx.settings)
        response = ctx.llm(prompt, schema=Review)
        findings = []
        for issue in response.data.issues:
            if issue.line not in candidate.evidence_by_line or issue.confidence < threshold:
                continue
            findings.append(Finding(
                id=make_id(ctx.name, "GREEN-HOT-PATH", candidate.path, issue.line),
                axis=ctx.axis, rule_id="GREEN-HOT-PATH", title=ctx.tools.redact(issue.title),
                severity="minor", confidence=issue.confidence, basis="estimated",
                file=candidate.path, line_start=issue.line, line_end=issue.line,
                evidence=candidate.evidence_by_line[issue.line], explanation=ctx.tools.redact(issue.explanation),
                remediation=ctx.tools.redact(issue.remediation), remediation_source="llm",
                status="candidate", produced_by=f"{ctx.name}:{response.model}",
            ))
        return findings, None
    except Exception as exc:
        return [], f"{candidate.path}:{candidate.line}: {type(exc).__name__}: {exc}"


def run(ctx) -> SkillResult:
    cfg = ctx.settings or {}
    try:
        limits = ("context_radius", "max_file_lines", "max_files", "max_reviews")
        if any(int(cfg.get(key, 1)) < 1 for key in limits):
            raise ValueError("review limits must be positive")
        threshold = float(cfg.get("min_confidence", 0.65))
        if not 0 <= threshold <= 1:
            raise ValueError("min_confidence must be between 0 and 1")
    except (TypeError, ValueError) as exc:
        return SkillResult(status="failed", notes=f"Invalid settings: {exc}")
    errors: list[str] = []
    candidates, scanned = _candidates(ctx, cfg, errors)
    if not candidates:
        return SkillResult(status="failed" if errors else "skipped",
                           notes="\n".join(errors[:20]) if errors else "No bounded hot-path candidates found.",
                           stats={"files_scanned": scanned, "reviews": 0, "findings": 0, "errors": len(errors)})
    outcomes = ctx.map(lambda item: _review(ctx, item, threshold), candidates)
    findings: list[Finding] = []
    for discovered, error in outcomes:
        findings.extend(discovered)
        if error:
            errors.append(error)
    unique = {finding.id: finding for finding in findings}
    return SkillResult(findings=list(unique.values()), status="failed" if errors and not unique else "ok",
                       notes="\n".join(errors[:20]), stats={"files_scanned": scanned,
                       "reviews": len(candidates), "findings": len(unique), "errors": len(errors)})
