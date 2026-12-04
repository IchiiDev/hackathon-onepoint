"""Report external resource references without fetching them."""

from __future__ import annotations

import re
from urllib.parse import urlparse

from core.schema import Finding, SkillResult, make_id


URL = re.compile(r"(?P<url>(?:https?:)?//[^\s'\"<>),;]+)", re.IGNORECASE)
RESOURCE = re.compile(r"(?:<script|<link|@import|url\(|src\s*=|href\s*=|import\s|require\s*\(|fonts?|analytics|tracker|gtag|pixel|cdn)", re.I)
TRACKER = re.compile(r"(?:google-analytics|googletagmanager|facebook\.com/tr|connect\.facebook|hotjar|segment\.com|mixpanel|plausible|clarity\.ms)", re.I)
FONT = re.compile(r"(?:fonts\.googleapis|fonts\.gstatic|fontawesome|typekit|fonts\.adobe)", re.I)
CDN = re.compile(r"(?:cdn|unpkg|jsdelivr|cdnjs|cloudflare|static)", re.I)


def _kind(url: str) -> str:
    if TRACKER.search(url):
        return "tracker"
    if FONT.search(url):
        return "font"
    if CDN.search(url):
        return "CDN"
    return "external resource"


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
            for number, line in enumerate(lines, 1):
                if not RESOURCE.search(line):
                    continue
                for match in URL.finditer(line):
                    url = match.group("url")
                    host = urlparse("https:" + url if url.startswith("//") else url).hostname
                    if not host or host.lower() in {"localhost", "127.0.0.1", "::1"}:
                        continue
                    kind = _kind(url)
                    findings.append(Finding(
                        id=make_id(ctx.name, "GREEN-THIRD-PARTY", str(path), number * 10000 + match.start()),
                        axis=ctx.axis, rule_id="GREEN-THIRD-PARTY", title=f"External {kind} reference",
                        severity="minor", confidence=0.8 if kind != "external resource" else 0.6,
                        basis="measured", file=str(path), line_start=number, line_end=number,
                        evidence=ctx.tools.redact(line.strip())[:int(cfg.get("max_evidence_chars", 200))],
                        explanation=f"Source references {host}; transfer volume and runtime requests were not measured.",
                        remediation="Review necessity, caching, and self-hosting options where license and maintenance allow.",
                        remediation_source="template", status="candidate", produced_by=f"{ctx.name}:tool",
                    ))
        except (OSError, ValueError) as exc:
            errors.append(f"{path}: {type(exc).__name__}: {exc}")
    return SkillResult(findings=findings, status="failed" if errors and not scanned else "ok",
                       notes="\n".join(errors[:20]), stats={"files_scanned": scanned,
                       "findings": len(findings), "errors": len(errors)})
