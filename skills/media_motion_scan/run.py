import re
from html.parser import HTMLParser
from pathlib import Path

from core.schema import Finding, SkillResult, make_id


class MediaParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.media: list[dict] = []
        self.active_video: list[int] = []
        self.issues: list[tuple[str, int, str]] = []

    def handle_starttag(self, tag, raw_attrs):
        attrs = {key.lower(): value for key, value in raw_attrs}
        line = self.getpos()[0]
        evidence = self.get_starttag_text()
        if tag in {"video", "audio"}:
            item = {"tag": tag, "line": line, "evidence": evidence,
                    "autoplay": "autoplay" in attrs, "captions": False}
            self.media.append(item)
            if tag == "video":
                self.active_video.append(len(self.media) - 1)
            if item["autoplay"]:
                self.issues.append(("A11Y-MEDIA-AUTOPLAY", line, evidence))
        elif tag == "track" and (attrs.get("kind") or "").lower() == "captions" and self.active_video:
            self.media[self.active_video[-1]]["captions"] = True
        elif tag == "meta" and (attrs.get("name") or "").lower() == "viewport":
            content = (attrs.get("content") or "").lower().replace(" ", "")
            if "user-scalable=no" in content or re.search(r"maximum-scale=1(?:[;,]|$)", content):
                self.issues.append(("A11Y-VIEWPORT-ZOOM", line, evidence))

    def handle_endtag(self, tag):
        if tag == "video" and self.active_video:
            self.active_video.pop()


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
                has_reduced_motion = bool(re.search(r"prefers-reduced-motion", text, re.I))
                if not has_reduced_motion:
                    for match in re.finditer(r"\b(?:animation|transition)\s*:\s*[^;{}]+", text, re.I):
                        line = text.count("\n", 0, match.start()) + 1
                        findings.append(_finding(
                            ctx, "A11Y-MOTION-REDUCED", rel, line, match.group(0),
                            "Motion has no reduced-motion alternative",
                            "The stylesheet defines animation or transition without a prefers-reduced-motion override.",
                            "Provide a reduced-motion media query that disables or simplifies nonessential motion.",
                            confidence=0.7,
                        ))
                continue
            parser = MediaParser()
            parser.feed("\n".join(lines))
            for video in parser.media:
                if video["tag"] == "video" and not video["captions"]:
                    parser.issues.append(("A11Y-VIDEO-CAPTIONS", video["line"], video["evidence"]))
            for rule_id, line, evidence in parser.issues:
                if rule_id == "A11Y-MEDIA-AUTOPLAY":
                    title, explanation, fix = (
                        "Media starts automatically",
                        "Autoplay can disorient users or prevent them from controlling moving content.",
                        "Require an explicit user action before playback and provide a pause control.",
                    )
                elif rule_id == "A11Y-VIDEO-CAPTIONS":
                    title, explanation, fix = (
                        "Video has no captions track",
                        "A captions track was not found for this video element.",
                        "Provide synchronized captions for spoken content and meaningful sounds.",
                    )
                else:
                    title, explanation, fix = (
                        "Viewport prevents zooming",
                        "The viewport configuration disables user scaling or caps zoom at 1.",
                        "Allow users to zoom the page; remove user-scalable=no and restrictive maximum-scale.",
                    )
                findings.append(_finding(ctx, rule_id, rel, line, lines[line - 1], title, explanation, fix))
        except Exception as exc:
            errors.append(f"{path}: {type(exc).__name__}: {exc}")
    return SkillResult(findings=findings, status="failed" if errors and not findings else "ok",
                       notes="\n".join(errors[:20]),
                       stats={"files_scanned": files_scanned, "findings": len(findings), "errors": len(errors)})


def _finding(ctx, rule_id, path, line, evidence, title, explanation, remediation, confidence=1.0):
    return Finding(
        id=make_id(ctx.name, rule_id, path, line), axis=ctx.axis, rule_id=rule_id,
        title=title, severity="major", confidence=confidence,
        basis="estimated" if confidence < 1 else "measured",
        file=path, line_start=line, line_end=line,
        evidence=ctx.tools.redact(evidence.strip())[:200], explanation=explanation,
        remediation=remediation, remediation_source="template", status="candidate",
        produced_by=f"{ctx.name}:tool",
    )
