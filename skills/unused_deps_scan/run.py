"""Conservative static dependency usage scan; findings require human triage."""

from __future__ import annotations

import ast
import json
import re
import tomllib
from collections import defaultdict
from pathlib import Path

from core.schema import Finding, SkillResult, make_id


JS_SUFFIXES = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts"}
JS_IMPORT = re.compile(
    r"\b(?:from\s*|import\s*\(?\s*|require\s*\(\s*|jest\.mock\s*\(\s*)"
    r"['\"]([^'\"]+)['\"]"
)
PY_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
NORMALIZE = re.compile(r"[-_.]+")


def _package_name(spec: str) -> str | None:
    match = PY_NAME.match(spec)
    return match.group(1) if match and not spec.lstrip().startswith(("-", "#")) else None


def _declared(path: Path, lines: list[str]) -> list[tuple[str, int, str]]:
    """Return dependency, real source line, and ecosystem."""
    text = "\n".join(lines)
    if path.name == "package.json":
        data = json.loads(text)
        names = set().union(*(data.get(key, {}) for key in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")))
        return [(name, next((i for i, line in enumerate(lines, 1) if re.search(r'"' + re.escape(name) + r'"\s*:', line)), 1), "js")
                for name in sorted(names) if not name.startswith("@types/")]
    if path.name == "pyproject.toml":
        data = tomllib.loads(text)
        project = data.get("project", {})
        specs = list(project.get("dependencies", []))
        specs.extend(spec for group in project.get("optional-dependencies", {}).values() for spec in group)
        poetry = data.get("tool", {}).get("poetry", {})
        specs.extend(name for name in poetry.get("dependencies", {}) if name.lower() != "python")
        specs.extend(name for group in poetry.get("group", {}).values() for name in group.get("dependencies", {}))
        names = {_package_name(spec) for spec in specs}
        return [(name, next((i for i, line in enumerate(lines, 1) if re.search(r'(?<![\w.-])' + re.escape(name) + r'(?![\w.-])', line, re.I)), 1), "py")
                for name in sorted(names - {None})]
    if path.name.startswith("requirements") and path.suffix == ".txt":
        return [(name, number, "py") for number, line in enumerate(lines, 1)
                if (name := _package_name(line)) and "://" not in line]
    return []


def _python_imports(lines: list[str]) -> set[str]:
    tree = ast.parse("\n".join(lines))
    names = {alias.name.split(".", 1)[0] for node in ast.walk(tree)
             if isinstance(node, ast.Import) for alias in node.names}
    names.update(node.module.split(".", 1)[0] for node in ast.walk(tree)
                 if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module)
    names.update(node.args[0].value.split(".", 1)[0] for node in ast.walk(tree)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                 and node.func.attr == "import_module" and node.args
                 and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str))
    return names


def _js_imports(lines: list[str]) -> set[str]:
    text = "\n".join(lines)
    return {match.group(1) for match in JS_IMPORT.finditer(text)}


def _js_package(import_path: str) -> str | None:
    if import_path.startswith((".", "/", "#", "node:")):
        return None
    parts = import_path.split("/")
    return "/".join(parts[:2]) if import_path.startswith("@") and len(parts) > 1 else parts[0]


def _scope(manifest: Path, source: Path) -> bool:
    return source.is_relative_to(manifest.parent)


def run(ctx) -> SkillResult:
    cfg = ctx.settings or {}
    max_bytes = int(cfg.get("max_file_bytes", 1000000))
    if max_bytes <= 0:
        return SkillResult(status="failed", notes="max_file_bytes must be positive.")
    paths = sorted(map(Path, ctx.tools.iter_files(
        include=cfg.get("include", ["**/*"]), exclude=cfg.get("exclude", []))), key=str)
    manifests = [p for p in paths if p.name in {"package.json", "pyproject.toml"}
                 or p.name.startswith("requirements") and p.suffix == ".txt"]
    sources = [p for p in paths if p.suffix in JS_SUFFIXES | {".py"}]
    errors: list[str] = []
    usage: dict[Path, set[str]] = defaultdict(set)
    source_count = 0
    for path in sources:
        try:
            lines = ctx.tools.read_lines(path)
            if lines is None or sum(len(line) + 1 for line in lines) > max_bytes:
                continue
            names = _python_imports(lines) if path.suffix == ".py" else _js_imports(lines)
            ecosystem = "py" if path.suffix == ".py" else "js"
            owners = [p for p in manifests if _scope(p, path) and
                      (p.name != "package.json") == (ecosystem == "py")]
            if owners:
                depth = max(len(p.parts) for p in owners)
                imported = names if ecosystem == "py" else set(filter(None, map(_js_package, names)))
                for manifest in owners:
                    if len(manifest.parts) == depth:
                        usage[manifest].update(imported)
            source_count += 1
        except (OSError, SyntaxError, UnicodeError, ValueError) as exc:
            errors.append(f"{path}: {type(exc).__name__}: {exc}")

    overrides = {NORMALIZE.sub("-", name.lower()): {module.lower() for module in modules}
                 for name, modules in cfg.get("import_name_overrides", {}).items()}
    findings: list[Finding] = []
    for manifest in manifests:
        try:
            lines = ctx.tools.read_lines(manifest)
            if lines is None:
                continue
            for name, line, ecosystem in _declared(manifest, lines):
                normalized = NORMALIZE.sub("-", name.lower())
                expected = overrides.get(normalized, {name.replace("-", "_").split(".", 1)[0].lower()})
                used = {value.lower() for value in usage[manifest]}
                if ecosystem == "js":
                    expected = {name.lower()}
                if expected & used:
                    continue
                findings.append(Finding(
                    id=make_id(ctx.name, "GREEN-UNUSED-DEP", f"{manifest}:{name}", line),
                    axis=ctx.axis, rule_id="GREEN-UNUSED-DEP", title=f"Possibly unused dependency: {name}",
                    severity="minor", confidence=0.55, basis="estimated",
                    file=str(manifest), line_start=line, line_end=line,
                    evidence=ctx.tools.redact(lines[line - 1].strip()),
                    explanation=f"No matching static import of {name} was found in the project scope; dynamic, CLI, plugin, and config use may be missed.",
                    remediation="Confirm runtime and tool usage before removing the dependency; then update the manifest and lockfile.",
                    remediation_source="template", status="candidate", produced_by=f"{ctx.name}:tool",
                ))
        except (OSError, ValueError, UnicodeError, tomllib.TOMLDecodeError, json.JSONDecodeError) as exc:
            errors.append(f"{manifest}: {type(exc).__name__}: {exc}")
    return SkillResult(findings=findings, status="failed" if errors and not source_count else "ok",
                       notes="\n".join(errors[:20]), stats={"manifests_scanned": len(manifests),
                       "source_files_scanned": source_count, "findings": len(findings), "errors": len(errors)})
