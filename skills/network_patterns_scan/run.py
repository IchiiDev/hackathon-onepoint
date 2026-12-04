"""Conservative source-level hints for repeated network and database work."""

from __future__ import annotations

import ast
import re
from collections import defaultdict

from core.schema import Finding, SkillResult, make_id


JS_LOOP = re.compile(r"\b(?:for\s*\(|while\s*\(|\.forEach\s*\(|\.map\s*\()")
JS_REQUEST = re.compile(r"\b(?:fetch|axios\.(?:get|post|put|delete)|\w+\.query|\w+\.execute)\s*\(")
JS_POLL = re.compile(r"\bsetInterval\s*\(")
LITERAL_REQUEST = re.compile(r"\b(?:fetch|axios\.(?:get|post)|requests\.(?:get|post))\s*\(\s*['\"]([^'\"]+)['\"]")
PY_NETWORK = {"get", "post", "put", "delete", "request", "urlopen"}
PY_QUERY = {"execute", "query", "fetchall", "fetchone"}


def _python_patterns(text: str) -> list[tuple[str, int, str]]:
    tree = ast.parse(text)
    found: list[tuple[str, int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.For, ast.AsyncFor, ast.While, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            continue
        for child in ast.walk(node):
            if not isinstance(child, ast.Call) or not isinstance(child.func, ast.Attribute):
                continue
            name = child.func.attr
            if name in PY_QUERY:
                found.append(("GREEN-N-PLUS-ONE", child.lineno, "Database query inside loop"))
            elif name in PY_NETWORK:
                found.append(("GREEN-REQUEST-IN-LOOP", child.lineno, "Network request inside loop"))
    return found


def _javascript_patterns(lines: list[str], min_interval: int) -> list[tuple[str, int, str]]:
    found: list[tuple[str, int, str]] = []
    loop_depth: int | None = None
    depth = 0
    for number, line in enumerate(lines, 1):
        if JS_LOOP.search(line):
            loop_depth = depth
        if loop_depth is not None and JS_REQUEST.search(line):
            rule = "GREEN-N-PLUS-ONE" if re.search(r"\.\s*(?:query|execute)\s*\(", line) else "GREEN-REQUEST-IN-LOOP"
            found.append((rule, number, "Query inside loop" if rule == "GREEN-N-PLUS-ONE" else "Request inside loop"))
        if JS_POLL.search(line):
            interval = re.search(r",\s*(\d+)\s*\)\s*;?", line)
            if interval and int(interval.group(1)) < min_interval:
                found.append(("GREEN-FAST-POLL", number, "Short polling interval"))
        depth += line.count("{") - line.count("}")
        if loop_depth is not None and depth <= loop_depth and ("}" in line or "{" not in line):
            loop_depth = None
    return found


def run(ctx) -> SkillResult:
    cfg = ctx.settings or {}
    min_interval = int(cfg.get("min_poll_interval_ms", 5000))
    if min_interval <= 0:
        return SkillResult(status="failed", notes="min_poll_interval_ms must be positive.")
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
            patterns = _python_patterns(text) if str(path).endswith(".py") else _javascript_patterns(lines, min_interval)
            endpoints: dict[str, list[int]] = defaultdict(list)
            for number, line in enumerate(lines, 1):
                for match in LITERAL_REQUEST.finditer(line):
                    endpoints[match.group(1)].append(number)
            patterns.extend(("GREEN-REPEATED-ENDPOINT", numbers[1], "Repeated literal request endpoint")
                            for numbers in endpoints.values() if len(numbers) > 1)
            for rule, number, title in sorted(set(patterns), key=lambda item: (item[1], item[0])):
                findings.append(Finding(
                    id=make_id(ctx.name, rule, str(path), number), axis=ctx.axis,
                    rule_id=rule, title=title, severity="minor", confidence=0.5,
                    basis="estimated", file=str(path), line_start=number, line_end=number,
                    evidence=ctx.tools.redact(lines[number - 1].strip())[:200],
                    explanation="Static pattern suggests repeated work; execution frequency and intent were not measured.",
                    remediation="Review call frequency and consider batching, caching, or event-driven updates where appropriate.",
                    remediation_source="template", status="candidate", produced_by=f"{ctx.name}:tool",
                ))
        except (OSError, SyntaxError, ValueError) as exc:
            errors.append(f"{path}: {type(exc).__name__}: {exc}")
    return SkillResult(findings=findings, status="failed" if errors and not scanned else "ok",
                       notes="\n".join(errors[:20]), stats={"files_scanned": scanned,
                       "findings": len(findings), "errors": len(errors)})
