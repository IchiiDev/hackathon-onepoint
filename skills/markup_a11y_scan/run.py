from html.parser import HTMLParser
from pathlib import Path

from core.schema import Finding, SkillResult, make_id


SKIP_INPUT_TYPES = {"hidden", "submit", "reset", "button"}


class MarkupParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.html_line = 1
        self.has_html = False
        self.has_lang = False
        self.has_title = False
        self.title_text = ""
        self.ids: dict[str, list[int]] = {}
        self.controls: list[dict] = []
        self.labels: set[str] = set()
        self.label_stack: list[tuple[str | None, int]] = []
        self.name_stack: list[dict] = []
        self.images: list[tuple[int, str]] = []
        self.elements: list[tuple[str, int, str]] = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        line = self.getpos()[0]
        self.elements.append((tag, line, self.get_starttag_text()))
        if tag == "html":
            self.has_html = True
            self.html_line = line
            self.has_lang = bool((attrs.get("lang") or "").strip())
        if tag == "title":
            self.has_title = True
        if attrs.get("id"):
            self.ids.setdefault(attrs["id"], []).append(line)
        if tag == "img":
            self.images.append((line, attrs.get("alt")))

        if tag == "label":
            self.label_stack.append((attrs.get("for"), len(self.controls)))
        elif tag in {"input", "select", "textarea"}:
            input_type = (attrs.get("type") or "").lower()
            if tag != "input" or input_type not in SKIP_INPUT_TYPES:
                self.controls.append({
                    "line": line,
                    "id": attrs.get("id"),
                    "labelled": bool(self.label_stack and self.label_stack[-1][0] is None)
                        or bool((attrs.get("aria-label") or "").strip()
                                or (attrs.get("aria-labelledby") or "").strip()
                                or (attrs.get("title") or "").strip()
                                or (input_type == "image" and (attrs.get("alt") or "").strip())),
                })

        if tag in {"a", "button", "title", "label"}:
            self.name_stack.append({
                "tag": tag, "line": line, "attrs": attrs, "text": "",
            })
        if tag == "img" and attrs.get("alt"):
            for item in self.name_stack:
                item["text"] += attrs["alt"]

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_data(self, data):
        for item in self.name_stack:
            item["text"] += data

    def handle_endtag(self, tag):
        if tag == "label" and self.label_stack:
            target, control_start = self.label_stack.pop()
            if target:
                self.labels.add(target)
            else:
                for control in self.controls[control_start:]:
                    control["labelled"] = True
        for idx in range(len(self.name_stack) - 1, -1, -1):
            if self.name_stack[idx]["tag"] != tag:
                continue
            item = self.name_stack.pop(idx)
            if tag == "title":
                self.title_text = item["text"].strip()
            elif tag in {"a", "button"}:
                attrs = item["attrs"]
                interactive_anchor = tag == "a" and (
                    "href" in attrs or (attrs.get("role") or "").strip().lower() == "link"
                )
                if tag == "button" or interactive_anchor:
                    if not (item["text"].strip() or (attrs.get("aria-label") or "").strip()
                            or (attrs.get("aria-labelledby") or "").strip()
                            or (attrs.get("title") or "").strip()):
                        self.elements.append((f"empty-{tag}", item["line"], tag))
            break


def _finding(ctx, rule_id, title, path, line, evidence, explanation, remediation, confidence=1.0):
    return Finding(
        id=make_id(ctx.name, rule_id, path, line),
        axis=ctx.axis,
        rule_id=rule_id,
        title=title,
        severity="major",
        confidence=confidence,
        basis="measured",
        file=path,
        line_start=line,
        line_end=line,
        evidence=ctx.tools.redact(evidence.strip())[:int((ctx.settings or {}).get("max_evidence_chars", 200))],
        explanation=explanation,
        remediation=remediation,
        remediation_source="template",
        status="candidate",
        produced_by=f"{ctx.name}:tool",
    )


def run(ctx) -> SkillResult:
    cfg = ctx.settings or {}
    try:
        if int(cfg.get("max_evidence_chars", 200)) < 1:
            raise ValueError("max_evidence_chars must be positive")
    except (TypeError, ValueError) as exc:
        return SkillResult(status="failed", notes=f"Invalid settings: {exc}")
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
            parser = MarkupParser()
            parser.feed("\n".join(lines))
            rel = str(Path(path).as_posix())
            source = lines
            is_document = parser.has_html or Path(rel).suffix.lower() in {".html", ".htm"}
            if is_document and not parser.has_lang:
                line = parser.html_line
                findings.append(_finding(ctx, "A11Y-DOC-LANG", "Document language is missing",
                    rel, line, source[line - 1] if source else "<html>", ctx.tools.redact("The page does not declare its primary language."),
                    "Set a valid lang attribute on the html element."))
            if is_document and (not parser.has_title or not parser.title_text):
                line = next((ln for tag, ln, _ in parser.elements if tag == "title"), 1)
                findings.append(_finding(ctx, "A11Y-DOC-TITLE", "Document title is missing or empty",
                    rel, line, source[line - 1] if source else "", ctx.tools.redact("A page title helps users identify and navigate the page."),
                    "Add a concise, descriptive title element."))

            weak_alt_values = {
                str(value).strip().lower()
                for value in cfg.get("generic_alt_text", ["image", "picture", "photo", "graphic", "img"])
            }
            filename_extensions = {
                str(value).lower() for value in cfg.get(
                    "filename_alt_extensions", [".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp"]
                )
            }
            for line, alt in parser.images:
                if alt is None:
                    findings.append(_finding(ctx, "A11Y-IMG-ALT-MISSING", "Image has no alt attribute",
                        rel, line, source[line - 1], "Images without an alt attribute may be announced as filenames or URLs.",
                        "Add meaningful alternative text, or alt=\"\" for a decorative image."))
                elif alt.strip().lower() in weak_alt_values or Path(alt.strip()).suffix.lower() in filename_extensions:
                    findings.append(_finding(ctx, "A11Y-IMG-ALT-WEAK", "Image alt text may be uninformative",
                        rel, line, source[line - 1], "The alt text is a generic label or appears to be a filename.",
                        "Describe the image's relevant information, or use empty alt text if it is decorative.",
                        confidence=0.7))

            labels_by_id = parser.labels
            for control in parser.controls:
                if not control["labelled"] and not (control["id"] and control["id"] in labels_by_id):
                    line = control["line"]
                    findings.append(_finding(ctx, "A11Y-FORM-LABEL", "Form control has no accessible label",
                        rel, line, source[line - 1], "No associated label, aria-label, or title was found for this form control.",
                        "Associate a label element with the control or provide an accessible name."))

            for tag, line, evidence in parser.elements:
                if tag.startswith("empty-"):
                    element = tag.removeprefix("empty-")
                    findings.append(_finding(ctx, "A11Y-NAME-EMPTY", f"{element.capitalize()} has no accessible name",
                        rel, line, source[line - 1] if source else evidence,
                        "The interactive element has no text or accessible-name attribute.",
                        "Provide visible text or an appropriate aria-label."))
            for element_id, lines_for_id in parser.ids.items():
                for line in lines_for_id[1:]:
                    findings.append(_finding(ctx, "A11Y-ID-DUPLICATE", "Duplicate id attribute",
                        rel, line, source[line - 1], ctx.tools.redact(f"The id '{element_id}' is repeated in this document."),
                        "Use a unique id for each element."))
        except Exception as exc:
            errors.append(f"{path}: {type(exc).__name__}: {exc}")

    return SkillResult(
        findings=findings,
        status="failed" if errors and not findings else "ok",
        notes="\n".join(errors[:20]),
        stats={"files_scanned": files_scanned, "findings": len(findings), "errors": len(errors)},
    )
