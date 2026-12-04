from html.parser import HTMLParser
from pathlib import Path

from core.schema import Finding, SkillResult, make_id


VALID_ROLES = {
    "alert", "alertdialog", "application", "article", "banner", "blockquote", "button",
    "caption", "cell", "checkbox", "code", "columnheader", "combobox", "command",
    "complementary", "composite", "contentinfo", "definition", "dialog", "directory",
    "document", "feed", "figure", "form", "generic", "grid", "gridcell", "group",
    "heading", "img", "link", "list", "listbox", "listitem", "log", "main", "marquee",
    "math", "menu", "menubar", "menuitem", "menuitemcheckbox", "menuitemradio",
    "meter", "navigation", "none", "note", "option", "presentation", "progressbar",
    "radio", "radiogroup", "region", "row", "rowgroup", "rowheader", "scrollbar",
    "search", "searchbox", "separator", "slider", "spinbutton", "status", "switch",
    "tab", "table", "tablist", "tabpanel", "term", "textbox", "timer", "toolbar",
    "tooltip", "tree", "treegrid", "treeitem",
}
IMPLICIT_ROLE = {
    "button": "button", "nav": "navigation", "main": "main", "aside": "complementary",
    "header": "banner", "footer": "contentinfo", "img": "img", "h1": "heading",
    "h2": "heading", "h3": "heading", "h4": "heading", "h5": "heading", "h6": "heading",
}
FOCUSABLE_TAGS = {"button", "input", "select", "textarea", "summary"}


class AriaParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.issues: list[tuple[str, int, str, str]] = []

    def handle_starttag(self, tag, raw_attrs):
        attrs = {key.lower(): value for key, value in raw_attrs}
        line = self.getpos()[0]
        evidence = self.get_starttag_text()
        role = (attrs.get("role") or "").strip().lower()
        role_values = role.split()
        if role and not any(value in VALID_ROLES for value in role_values):
            self.issues.append(("A11Y-ARIA-ROLE", line, evidence, f"Unrecognized role value: {role}"))
        elif role and len(role_values) == 1 and IMPLICIT_ROLE.get(tag) == role:
            self.issues.append(("A11Y-ARIA-REDUNDANT", line, evidence, f"The role '{role}' is implicit on {tag}."))
        focusable = (
            tag in FOCUSABLE_TAGS or (tag == "a" and "href" in attrs)
            or (attrs.get("tabindex") is not None and attrs.get("tabindex") != "-1")
        )
        if attrs.get("aria-hidden", "").strip().lower() == "true" and focusable:
            self.issues.append(("A11Y-ARIA-HIDDEN-FOCUS", line, evidence,
                                "A focusable element is hidden from the accessibility tree."))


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
            parser = AriaParser()
            parser.feed("\n".join(lines))
            rel = str(Path(path).as_posix())
            for rule_id, line, evidence, detail in parser.issues:
                title = {
                    "A11Y-ARIA-ROLE": "Invalid ARIA role",
                    "A11Y-ARIA-REDUNDANT": "Redundant ARIA role",
                    "A11Y-ARIA-HIDDEN-FOCUS": "Focusable element is aria-hidden",
                }[rule_id]
                findings.append(Finding(
                    id=make_id(ctx.name, rule_id, rel, line), axis=ctx.axis, rule_id=rule_id,
                    title=title, severity="major", confidence=1.0, basis="measured",
                    file=rel, line_start=line, line_end=line,
                    evidence=ctx.tools.redact(evidence.strip())[:200], explanation=detail,
                    remediation="Use valid, necessary ARIA only; preserve keyboard focus and accessible semantics.",
                    remediation_source="template", status="candidate", produced_by=f"{ctx.name}:tool",
                ))
        except Exception as exc:
            errors.append(f"{path}: {type(exc).__name__}: {exc}")
    return SkillResult(findings=findings, status="failed" if errors and not findings else "ok",
                       notes="\n".join(errors[:20]),
                       stats={"files_scanned": files_scanned, "findings": len(findings), "errors": len(errors)})
