from html.parser import HTMLParser
from pathlib import Path

from core.schema import Finding, SkillResult, make_id


class HeadingParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.headings: list[tuple[int, int, str]] = []

    def handle_starttag(self, tag, attrs):
        if len(tag) == 2 and tag[0] == "h" and tag[1] in "123456":
            self.headings.append((int(tag[1]), self.getpos()[0], self.get_starttag_text()))


def run(ctx) -> SkillResult:
    cfg = ctx.settings or {}
    findings: list[Finding] = []
    errors: list[str] = []
    files_scanned = 0
    for path in ctx.tools.iter_files(
        include=cfg.get("include", ["**/*.html", "**/*.htm", "**/*.jsx", "**/*.tsx", "**/*.vue"]),
        exclude=cfg.get("exclude", []),
    ):
        try:
            lines = ctx.tools.read_lines(path)
            if lines is None:
                continue
            files_scanned += 1
            parser = HeadingParser()
            parser.feed("\n".join(lines))
            rel = str(Path(path).as_posix())
            h1 = [heading for heading in parser.headings if heading[0] == 1]
            issues: list[tuple[str, int, str]] = []
            if not h1 and Path(path).suffix.lower() in {".html", ".htm"}:
                issues.append(("A11Y-HEADING-H1", "Page has no level-one heading", 1))
            elif len(h1) > 1:
                issues.extend(("A11Y-HEADING-MULTIPLE-H1", "Page has multiple level-one headings", item[1])
                              for item in h1[1:])
            previous = 0
            for level, line, evidence in parser.headings:
                if previous and level > previous + 1:
                    issues.append(("A11Y-HEADING-SKIP", "Heading levels skip a level", line))
                previous = level
            for rule_id, title, line in issues:
                evidence = lines[line - 1] if line <= len(lines) else ""
                findings.append(Finding(
                    id=make_id(ctx.name, rule_id, rel, line), axis=ctx.axis, rule_id=rule_id,
                    title=title, severity="major", confidence=1.0, basis="measured",
                    file=rel, line_start=line, line_end=line,
                    evidence=ctx.tools.redact(evidence.strip())[:200],
                    explanation="A predictable heading outline helps users navigate page sections.",
                    remediation="Use one page-level h1 and do not skip heading levels.",
                    remediation_source="template", status="candidate", produced_by=f"{ctx.name}:tool",
                ))
        except Exception as exc:
            errors.append(f"{path}: {type(exc).__name__}: {exc}")
    return SkillResult(findings=findings, status="failed" if errors and not findings else "ok",
                       notes="\n".join(errors[:20]),
                       stats={"files_scanned": files_scanned, "findings": len(findings), "errors": len(errors)})
