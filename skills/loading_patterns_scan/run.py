"""Static loading-pattern hints; report only directly visible evidence."""

from __future__ import annotations

import re

from core.schema import Finding, SkillResult, make_id


TAG = re.compile(r"<(script|img|iframe|video)\b([^>]*)>", re.I | re.S)
ATTR = re.compile(r"([\w:-]+)(?:\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+)))?", re.I)
NO_CACHE = re.compile(r"\b(?:Cache-Control\s*(?:[:=]|\s)\s*['\"]?no-store|expires\s+off\s*;)", re.I)
NO_COMPRESSION = re.compile(r"\b(?:gzip|brotli)\s+off\s*;", re.I)


def _attributes(source: str) -> dict[str, str | None]:
    return {match.group(1).lower(): next((value for value in match.groups()[1:] if value is not None), None)
            for match in ATTR.finditer(source)}


def _issue(tag: str, attrs: dict[str, str | None]) -> tuple[str, str, str] | None:
    if tag == "script" and "src" in attrs and not ({"async", "defer", "nomodule"} & attrs.keys()) and attrs.get("type") != "module":
        return "GREEN-BLOCKING-SCRIPT", "Script may block HTML parsing", "Add defer or async when execution order permits."
    if tag in {"img", "iframe"} and "src" in attrs and "loading" not in attrs:
        return "GREEN-EAGER-MEDIA", f"{tag} lacks lazy loading", "Use loading=lazy for below-the-fold content after checking layout behavior."
    if tag == "video" and "autoplay" in attrs:
        return "GREEN-AUTOPLAY-VIDEO", "Autoplaying video", "Start playback on user intent or provide a lightweight poster."
    return None


def run(ctx) -> SkillResult:
    cfg = ctx.settings or {}
    findings: list[Finding] = []
    errors: list[str] = []
    scanned = 0
    for path in ctx.tools.iter_files(include=cfg.get("include", ["**/*"]), exclude=cfg.get("exclude", [])):
        try:
            lines = ctx.tools.read_lines(path)
            if lines is None:
                continue
            scanned += 1
            text = "\n".join(lines)
            for match in TAG.finditer(text):
                tag = match.group(1).lower()
                issue = _issue(tag, _attributes(match.group(2)))
                if issue is None:
                    continue
                rule, title, remediation = issue
                line = text.count("\n", 0, match.start()) + 1
                findings.append(Finding(
                    id=make_id(ctx.name, rule, f"{path}:{match.start()}", line), axis=ctx.axis,
                    rule_id=rule, title=title, severity="minor", confidence=0.65,
                    basis="measured", file=str(path), line_start=line, line_end=line,
                    evidence=ctx.tools.redact(match.group(0)[:200]),
                    explanation="Static markup contains this loading pattern; runtime impact depends on placement and use.",
                    remediation=remediation, remediation_source="template", status="candidate",
                    produced_by=f"{ctx.name}:tool",
                ))
            for number, line in enumerate(lines, 1):
                rule = "GREEN-NO-CACHE" if NO_CACHE.search(line) else "GREEN-NO-COMPRESSION" if NO_COMPRESSION.search(line) else None
                if rule:
                    findings.append(Finding(
                        id=make_id(ctx.name, rule, str(path), number), axis=ctx.axis,
                        rule_id=rule, title="Caching disabled" if rule == "GREEN-NO-CACHE" else "Compression disabled",
                        severity="minor", confidence=0.75, basis="measured", file=str(path),
                        line_start=number, line_end=number, evidence=ctx.tools.redact(line.strip()),
                        explanation="Configuration explicitly disables this transfer optimization.",
                        remediation="Review whether this setting is necessary for the affected responses.",
                        remediation_source="template", status="candidate", produced_by=f"{ctx.name}:tool",
                    ))
        except (OSError, ValueError) as exc:
            errors.append(f"{path}: {type(exc).__name__}: {exc}")
    return SkillResult(findings=findings, status="failed" if errors and not scanned else "ok",
                       notes="\n".join(errors[:20]), stats={"files_scanned": scanned,
                       "findings": len(findings), "errors": len(errors)})
