import re
from pathlib import Path

from core.schema import Finding, SkillResult, make_id


def run(ctx) -> SkillResult:
    cfg = ctx.settings or {}
    raw_rules = cfg.get("rules", [])
    if not raw_rules:
        return SkillResult(status="skipped", notes="No config rules configured in settings.rules.")

    compiled_rules = [
        (
            r,
            re.compile(r.get("file_regex", ".*")),
            re.compile(r["regex"]),
            bool(r.get("stop_after_first_match", False)),
        )
        for r in raw_rules
    ]

    include = cfg.get("include", ["**/*"])
    exclude = cfg.get("exclude", [])
    max_chars = int(cfg.get("max_evidence_chars", 200))

    findings: list[Finding] = []
    seen_ids: set[str] = set()
    files_scanned = 0
    errors: list[str] = []

    for rel_path in ctx.tools.iter_files(include=include, exclude=exclude):
        try:
            lines = ctx.tools.read_lines(rel_path)
            if lines is None:
                continue
            files_scanned += 1
            rel_str = str(Path(rel_path).as_posix())

            for rule, file_pat, line_pat, stop_after_first in compiled_rules:
                if not file_pat.search(rel_str):
                    continue
                matched_in_file = False
                for lineno, line in enumerate(lines, start=1):
                    if not line_pat.search(line):
                        continue
                    fid = make_id(ctx.name, rule["rule_id"], rel_str, lineno)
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
                            confidence=float(rule.get("confidence", 0.75)),
                            basis=rule.get("basis", "measured"),
                            file=rel_str,
                            line_start=lineno,
                            line_end=lineno,
                            evidence=ctx.tools.redact(line.strip())[:max_chars],
                            explanation=rule.get("explanation", ""),
                            remediation=rule.get(
                                "remediation",
                                "Harden configuration according to least-privilege and safe defaults.",
                            ),
                            remediation_source="template",
                            status="candidate",
                            produced_by=f"{ctx.name}:tool",
                        )
                    )
                    matched_in_file = True
                    if stop_after_first:
                        break
                if matched_in_file and stop_after_first:
                    break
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