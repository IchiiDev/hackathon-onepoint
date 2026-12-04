import re
from html.parser import HTMLParser
from pathlib import Path

from core.schema import Finding, SkillResult, make_id


CLICKABLE = {"div", "span"}


class KeyboardParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.issues: list[tuple[str, int, str]] = []

    def handle_starttag(self, tag, attrs):
        attrs = {key.lower(): value for key, value in attrs}
        line = self.getpos()[0]
        evidence = self.get_starttag_text()
        if tag in CLICKABLE and any(key in attrs for key in ("onclick", "@click", "onclickcapture")):
            role = (attrs.get("role") or "").strip()
            try:
                tab_index = int(attrs.get("tabindex") or "-1")
            except (TypeError, ValueError):
                tab_index = -1
            keyboard_handler = any(key in attrs for key in ("onkeydown", "onkeyup", "onkeypress"))
            if not role or tab_index < 0 or not keyboard_handler:
                self.issues.append(("A11Y-KEYBOARD-CLICK", line, evidence))
        try:
            tab_index = int(attrs.get("tabindex") or "0")
        except (TypeError, ValueError):
            tab_index = 0
        if "tabindex" in attrs and tab_index > 0:
            self.issues.append(("A11Y-KEYBOARD-TABINDEX", line, evidence))


def _finding(ctx, rule_id, path, line, evidence, title, explanation, remediation, confidence=1.0):
    return Finding(
        id=make_id(ctx.name, rule_id, path, line), axis=ctx.axis, rule_id=rule_id,
        title=title, severity="major", confidence=confidence, basis="measured",
        file=path, line_start=line, line_end=line, evidence=ctx.tools.redact(evidence.strip())[:200],
        explanation=explanation, remediation=remediation, remediation_source="template",
        status="candidate", produced_by=f"{ctx.name}:tool",
    )


def run(ctx) -> SkillResult:
    cfg = ctx.settings or {}
    findings: list[Finding] = []
    errors: list[str] = []
    files_scanned = 0
    include = cfg.get("include", ["**/*.html", "**/*.htm", "**/*.jsx", "**/*.tsx", "**/*.vue", "**/*.css", "**/*.scss"])
    for path in ctx.tools.iter_files(include=include, exclude=cfg.get("exclude", [])):
        try:
            lines = ctx.tools.read_lines(path)
            if lines is None:
                continue
            files_scanned += 1
            rel = str(Path(path).as_posix())
            if Path(rel).suffix.lower() in {".css", ".scss"}:
                text = "\n".join(lines)
                blocks = list(re.finditer(r"([^{}]+)\{([^{}]*)\}", text, re.DOTALL))
                replacement_selectors: set[str] = set()
                for block in blocks:
                    selectors, declarations = block.groups()
                    if re.search(r":focus(?:-visible)?\b", selectors, re.I) and (
                        re.search(r"\boutline\s*:\s*(?!none\b|0(?:\s*!important)?\b)[^;]+", declarations, re.I)
                        or re.search(r"\bbox-shadow\s*:\s*(?!none\b)[^;]+", declarations, re.I)
                    ):
                        replacement_selectors.add(
                            re.sub(r":focus(?:-visible)?\b", "", selectors, flags=re.I).strip()
                        )
                for match in blocks:
                    selectors, declarations = match.groups()
                    if re.search(r"\boutline\s*:\s*(?:none|0(?:\s*!important)?)", declarations, re.I) \
                            and not re.search(r":focus(?:-visible)?\b", selectors, re.I) \
                            and selectors.strip() not in replacement_selectors:
                        line = text.count("\n", 0, match.start()) + 1
                        findings.append(_finding(
                            ctx, "A11Y-KEYBOARD-FOCUS", rel, line, selectors.strip(),
                            "Focus indicator removed without a focus replacement",
                            "Keyboard users need a visible focus indicator to track their position.",
                            "Provide a clear :focus-visible style instead of removing the outline.",
                        ))
                continue
            parser = KeyboardParser()
            parser.feed("\n".join(lines))
            for rule_id, line, evidence in parser.issues:
                if rule_id == "A11Y-KEYBOARD-CLICK":
                    title = "Clickable non-interactive element may not be keyboard operable"
                    explanation = "A pointer handler on a div or span needs an interactive role, tab stop, and keyboard equivalent."
                    remediation = "Use a native button or link, or provide an appropriate role, tabindex, and keyboard handler."
                else:
                    title = "Positive tabindex disrupts natural focus order"
                    explanation = "Positive tabindex values create a custom focus order that can conflict with document order."
                    remediation = "Use tabindex=\"0\" or native focusable elements and preserve DOM order."
                findings.append(_finding(ctx, rule_id, rel, line, evidence, title, explanation, remediation))
        except Exception as exc:
            errors.append(f"{path}: {type(exc).__name__}: {exc}")
    return SkillResult(findings=findings, status="failed" if errors and not findings else "ok",
                       notes="\n".join(errors[:20]),
                       stats={"files_scanned": files_scanned, "findings": len(findings), "errors": len(errors)})
