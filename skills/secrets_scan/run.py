import math
import re

from core.schema import Finding, SkillResult, make_id


def _shannon_entropy(value: str) -> float:
    if not value:
        return 0.0
    length = len(value)
    return -sum(
        (value.count(ch) / length) * math.log2(value.count(ch) / length)
        for ch in set(value)
    )


def _extract_candidate_secret(match: re.Match[str]) -> str:
    """Retourne le groupe capturé si présent, sinon le match complet."""
    if match.groups():
        for grp in match.groups():
            if grp:
                return grp
    return match.group(0)


def run(ctx) -> SkillResult:
    cfg = ctx.settings
    raw_rules = cfg.get("rules", [])
    if not raw_rules:
        return SkillResult(status="skipped", notes="No rules configured in settings.rules.")

    compiled_rules: list[tuple[dict, re.Pattern[str], float]] = []
    for r in raw_rules:
        min_entropy = float(r.get("min_entropy", 0.0))
        compiled_rules.append((r, re.compile(r["regex"]), min_entropy))

    max_chars = int(cfg.get("max_evidence_chars", 200))
    include = cfg.get("include", ["**/*"])
    exclude = cfg.get("exclude", [])

    findings: list[Finding] = []
    files_scanned = 0
    skipped_low_entropy = 0
    errors: list[str] = []

    for path in ctx.tools.iter_files(include=include, exclude=exclude):
        try:
            lines = ctx.tools.read_lines(path)
            if lines is None:  # binary or unreadable
                continue
            files_scanned += 1

            for lineno, line in enumerate(lines, start=1):
                for rule, pattern, min_entropy in compiled_rules:
                    match = pattern.search(line)
                    if not match:
                        continue

                    if min_entropy > 0.0:
                        candidate_val = _extract_candidate_secret(match)
                        if _shannon_entropy(candidate_val) < min_entropy:
                            skipped_low_entropy += 1
                            continue

                    safe_evidence = ctx.tools.redact(line.strip())[:max_chars]
                    findings.append(
                        Finding(
                            id=make_id(ctx.name, rule["rule_id"], str(path), lineno),
                            axis=ctx.axis,
                            rule_id=rule["rule_id"],
                            title=rule["title"],
                            severity=rule.get("severity", "high"),
                            confidence=float(rule.get("confidence", 0.6)),
                            basis=rule.get("basis", "measured"),
                            file=str(path),
                            line_start=lineno,
                            line_end=lineno,
                            evidence=safe_evidence,
                            explanation=rule.get("explanation", ""),
                            remediation=rule.get(
                                "remediation",
                                "Remove hardcoded secret and load it from environment variables or a secret manager.",
                            ),
                            remediation_source=rule.get("remediation_source", "template"),
                            status="candidate",
                            produced_by=f"{ctx.name}:tool",
                        )
                    )
        except Exception as exc:  # rule 7: one bad file must not fail the skill
            errors.append(f"{path}: {type(exc).__name__}: {exc}")

    status = "failed" if errors and not findings else "ok"
    return SkillResult(
        findings=findings,
        status=status,
        notes="\n".join(errors[:20]),
        stats={
            "files_scanned": files_scanned,
            "findings": len(findings),
            "skipped_low_entropy": skipped_low_entropy,
            "errors": len(errors),
        },
    )