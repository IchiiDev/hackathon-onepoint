import re
from pathlib import Path

from core.schema import Finding, SkillResult, make_id


def _run_optional_tool_hook(ctx, tool_attr: str, findings: list[Finding], seen_ids: set[str]) -> None:
    """Appelle un helper optionnel exposé sur ctx.tools (ex: semgrep / bandit) sans jamais modifier le dépôt."""
    fn = getattr(ctx.tools, tool_attr, None)
    if not callable(fn):
        return
    try:
        raw_items = fn(ctx.repo, ctx.settings)
        for item in raw_items or []:
            file_path = str(item.get("file", ""))
            line_no = int(item.get("line_start", item.get("line", 1)) or 1)
            rule_id = str(item.get("rule_id", f"{tool_attr.upper()}-001"))
            if not file_path:
                continue
            fid = make_id(ctx.name, rule_id, file_path, line_no)
            if fid in seen_ids:
                continue
            seen_ids.add(fid)
            max_chars = int(ctx.settings.get("max_evidence_chars", 200))
            findings.append(
                Finding(
                    id=fid,
                    axis=ctx.axis,
                    rule_id=rule_id,
                    title=str(item.get("title", f"{tool_attr} finding")),
                    severity=str(item.get("severity", "major")),
                    confidence=float(item.get("confidence", 0.75)),
                    basis=str(item.get("basis", "measured")),
                    file=file_path,
                    line_start=line_no,
                    line_end=int(item.get("line_end", line_no) or line_no),
                    evidence=ctx.tools.redact(str(item.get("evidence", "")).strip())[:max_chars],
                    explanation=str(item.get("explanation", "")),
                    remediation=str(
                        item.get(
                            "remediation",
                            "Review and sanitize inputs or use safe APIs for this pattern.",
                        )
                    ),
                    remediation_source="tool",
                    status="candidate",
                    produced_by=f"{ctx.name}:{tool_attr}",
                )
            )
    except Exception as exc:
        ctx.log(f"[{ctx.name}] optional tool '{tool_attr}' skipped: {type(exc).__name__}: {exc}")


def run(ctx) -> SkillResult:
    cfg = ctx.settings or {}
    raw_rules = cfg.get("rules", [])
    if not raw_rules:
        return SkillResult(status="skipped", notes="No SAST rules configured in settings.rules.")

    compiled_rules = [(r, re.compile(r["regex"])) for r in raw_rules]
    include = cfg.get("include", ["**/*.py", "**/*.js", "**/*.ts", "**/*.html"])
    exclude = cfg.get("exclude", [])
    max_chars = int(cfg.get("max_evidence_chars", 200))

    findings: list[Finding] = []
    seen_ids: set[str] = set()
    files_scanned = 0
    errors: list[str] = []

    if cfg.get("use_external_tools_if_available", True):
        _run_optional_tool_hook(ctx, "run_semgrep", findings, seen_ids)
        _run_optional_tool_hook(ctx, "run_bandit", findings, seen_ids)

    for rel_path in ctx.tools.iter_files(include=include, exclude=exclude):
        try:
            lines = ctx.tools.read_lines(rel_path)
            if lines is None:
                continue
            files_scanned += 1
            file_str = str(Path(rel_path).as_posix())

            for lineno, line in enumerate(lines, start=1):
                for rule, pattern in compiled_rules:
                    if not pattern.search(line):
                        continue
                    fid = make_id(ctx.name, rule["rule_id"], file_str, lineno)
                    if fid in seen_ids:
                        continue
                    seen_ids.add(fid)

                    findings.append(
                        Finding(
                            id=fid,
                            axis=ctx.axis,
                            rule_id=rule["rule_id"],
                            title=rule["title"],
                            severity=rule.get("severity", "major"),
                            confidence=float(rule.get("confidence", 0.7)),
                            basis=rule.get("basis", "measured"),
                            file=file_str,
                            line_start=lineno,
                            line_end=lineno,
                            evidence=ctx.tools.redact(line.strip())[:max_chars],
                            explanation=rule.get("explanation", ""),
                            remediation=rule.get(
                                "remediation",
                                "Use safe parameterized interfaces and validate untrusted inputs.",
                            ),
                            remediation_source="template",
                            status="candidate",
                            produced_by=f"{ctx.name}:tool",
                        )
                    )
        except Exception as exc:
            errors.append(f"{rel_path}: {type(exc).__name__}: {exc}")

    status = "failed" if errors and not findings else "ok"
    return SkillResult(
        findings=findings,
        status=status,
        notes="\n".join(errors[:20]),
        stats={
            "files_scanned": files_scanned,
            "findings": len(findings),
            "errors": len(errors),
        },
    )