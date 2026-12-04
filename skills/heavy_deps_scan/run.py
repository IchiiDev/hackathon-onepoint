"""Offline hints about potentially heavy dependencies; no size claims."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

from core.schema import Finding, SkillResult, make_id


SOURCE_SUFFIXES = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".py"}
PY_PACKAGE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9._-]*)")


def _declared(path: Path, lines: list[str]) -> set[str]:
    text = "\n".join(lines)
    if path.name == "package.json":
        data = json.loads(text)
        return set().union(*(data.get(key, {}) for key in ("dependencies", "devDependencies", "optionalDependencies")))
    if path.name == "pyproject.toml":
        data = tomllib.loads(text)
        project = data.get("project", {})
        specs = list(project.get("dependencies", []))
        specs.extend(spec for group in project.get("optional-dependencies", {}).values() for spec in group)
        specs.extend(data.get("tool", {}).get("poetry", {}).get("dependencies", {}))
        return {match.group(1) for spec in specs if (match := PY_PACKAGE.match(spec))}
    return {match.group(1) for line in lines if (match := PY_PACKAGE.match(line)) and "://" not in line}


def _uses(name: str, source: str, python: bool) -> set[str]:
    module = name.replace("-", "_") if python else re.escape(name)
    if python:
        pattern = rf"\b(?:from|import)\s+({re.escape(module)}(?:\.[A-Za-z_]\w*)?)"
    else:
        pattern = rf"(?:from\s*|import\s*\(?\s*|require\s*\(\s*)['\"]({module}(?:/[^'\"]*)?)['\"]"
    return set(re.findall(pattern, source))


def run(ctx) -> SkillResult:
    cfg = ctx.settings or {}
    catalog = {name.lower(): advice for name, advice in cfg.get("packages", {}).items()}
    if not catalog:
        return SkillResult(status="skipped", notes="No package catalog configured.")
    limit = int(cfg.get("max_named_imports", 2))
    if limit < 1:
        return SkillResult(status="failed", notes="max_named_imports must be positive.")
    paths = sorted(map(Path, ctx.tools.iter_files(include=cfg.get("include", ["**/*"]),
                                                 exclude=cfg.get("exclude", []))), key=str)
    manifests = [p for p in paths if p.name in {"package.json", "pyproject.toml"}
                 or p.name.startswith("requirements") and p.suffix == ".txt"]
    findings: list[Finding] = []
    errors: list[str] = []
    for manifest in manifests:
        try:
            lines = ctx.tools.read_lines(manifest)
            if lines is None:
                continue
            names = _declared(manifest, lines)
            python = manifest.name != "package.json"
            sources = [p for p in paths if p.is_relative_to(manifest.parent)
                       and p.suffix in ({".py"} if python else SOURCE_SUFFIXES - {".py"})]
            chunks = ["\n".join(ctx.tools.read_lines(path) or []) for path in sources]
            source = "\n".join(chunks)
            for name in sorted(names):
                advice = catalog.get(name.lower())
                if advice is None:
                    continue
                uses = _uses(name, source, python)
                if not uses or len(uses) > limit:
                    continue
                line = next((i for i, text in enumerate(lines, 1) if name.lower() in text.lower()), 1)
                findings.append(Finding(
                    id=make_id(ctx.name, "GREEN-HEAVY-DEP", f"{manifest}:{name}", line),
                    axis=ctx.axis, rule_id="GREEN-HEAVY-DEP", title=f"Review dependency footprint: {name}",
                    severity="minor", confidence=0.45, basis="estimated", file=str(manifest),
                    line_start=line, line_end=line, evidence=ctx.tools.redact(lines[line - 1].strip()),
                    explanation=f"Known potentially heavy package with {len(uses)} distinct import paths. Installed or bundled bytes were not measured.",
                    remediation=advice, remediation_source="template", status="candidate",
                    produced_by=f"{ctx.name}:tool",
                ))
        except (OSError, ValueError, UnicodeError) as exc:
            errors.append(f"{manifest}: {type(exc).__name__}: {exc}")
    return SkillResult(findings=findings, status="failed" if errors and not findings else "ok",
                       notes="\n".join(errors[:20]), stats={"manifests_scanned": len(manifests),
                       "findings": len(findings), "errors": len(errors)})
