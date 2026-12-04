from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib import error, request

from core.schema import Finding, SkillResult, make_id

REQ_NAME_RE = re.compile(r"^\s*([A-Za-z0-9_.\-]+)")


def _extract_declared_deps(rel_str: str, lines: list[str]) -> list[tuple[str, str, int]]:
    """Retourne (ecosystem, package_name, lineno) pour PyPI et npm."""
    name = Path(rel_str).name.lower()
    items: list[tuple[str, str, int]] = []

    if name == "package.json":
        try:
            data = json.loads("\n".join(lines))
            for section in ("dependencies", "devDependencies"):
                block = data.get(section)
                if isinstance(block, dict):
                    for pkg_name in block.keys():
                        items.append(("npm", str(pkg_name), 1))
        except Exception:
            pass
        return items

    if name.startswith("requirements") and name.endswith(".txt"):
        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", "-")):
                continue
            m = REQ_NAME_RE.match(stripped)
            if m:
                items.append(("PyPI", m.group(1), idx))
        return items

    return items


def _check_npm_health(pkg: str, timeout: int) -> tuple[bool, str]:
    url = f"https://registry.npmjs.org/{pkg}"
    req = request.Request(url, headers={"Accept": "application/json"})
    with request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    dist_tags = data.get("dist-tags") or {}
    latest_ver = dist_tags.get("latest")
    versions = data.get("versions") or {}
    if latest_ver and isinstance(versions.get(latest_ver), dict):
        dep_msg = versions[latest_ver].get("deprecated")
        if dep_msg:
            return True, f"npm package '{pkg}' ({latest_ver}) is marked deprecated: {dep_msg}"
    return False, ""


def _check_pypi_health(pkg: str, timeout: int) -> tuple[bool, str]:
    url = f"https://pypi.org/pypi/{pkg}/json"
    req = request.Request(url, headers={"Accept": "application/json"})
    with request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    info = data.get("info") or {}
    classifiers = info.get("classifiers") or []
    for c in classifiers:
        if "Development Status :: 7 - Inactive" in str(c):
            return True, f"PyPI package '{pkg}' has classifier 'Development Status :: 7 - Inactive'."
    return False, ""


def run(ctx) -> SkillResult:
    cfg = ctx.settings or {}
    allow_network = bool(cfg.get("allow_network", False))
    if not allow_network:
        return SkillResult(
            status="skipped",
            notes="Registry health checks require network access (set settings.allow_network: true).",
        )

    include = cfg.get("include", ["**/package.json", "**/requirements*.txt"])
    exclude = cfg.get("exclude", [])
    max_chars = int(cfg.get("max_evidence_chars", 200))
    max_pkgs = int(cfg.get("max_packages_per_repo", 50))
    timeout = int(cfg.get("request_timeout_seconds", 6))

    candidates: list[tuple[str, str, str, int]] = []
    seen_pkg: set[tuple[str, str]] = set()
    files_scanned = 0
    errors: list[str] = []

    for rel_path in ctx.tools.iter_files(include=include, exclude=exclude):
        try:
            lines = ctx.tools.read_lines(rel_path)
            if lines is None:
                continue
            files_scanned += 1
            rel_str = str(Path(rel_path).as_posix())
            for eco, pkg, lineno in _extract_declared_deps(rel_str, lines):
                key = (eco, pkg.lower())
                if key in seen_pkg:
                    continue
                seen_pkg.add(key)
                candidates.append((rel_str, eco, pkg, lineno))
                if len(candidates) >= max_pkgs:
                    break
        except Exception as exc:
            errors.append(f"{rel_path}: {type(exc).__name__}: {exc}")
        if len(candidates) >= max_pkgs:
            break

    findings: list[Finding] = []
    for rel_str, eco, pkg, lineno in candidates:
        try:
            if eco == "npm":
                unhealthy, reason = _check_npm_health(pkg, timeout=timeout)
            elif eco == "PyPI":
                unhealthy, reason = _check_pypi_health(pkg, timeout=timeout)
            else:
                unhealthy, reason = False, ""

            if unhealthy:
                fid = make_id(ctx.name, "DEP-HEALTH-001", f"{rel_str}:{pkg}", lineno)
                findings.append(
                    Finding(
                        id=fid,
                        axis=ctx.axis,
                        rule_id="DEP-HEALTH-001",
                        title=f"Deprecated or inactive dependency: {pkg}",
                        severity="minor",
                        confidence=0.8,
                        basis="measured",
                        file=rel_str,
                        line_start=lineno,
                        line_end=lineno,
                        evidence=ctx.tools.redact(f"{eco}:{pkg}")[:max_chars],
                        explanation=reason[:400],
                        remediation=f"Replace or migrate away from deprecated/inactive package '{pkg}' to an actively maintained alternative.",
                        remediation_source="template",
                        status="candidate",
                        produced_by=f"{ctx.name}:registry",
                    )
                )
        except (error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            errors.append(f"{eco}:{pkg}: {type(exc).__name__}: {exc}")

    status = "failed" if errors and not findings else "ok"
    return SkillResult(
        findings=findings,
        status=status,
        notes="\n".join(errors[:20]),
        stats={
            "files_scanned": files_scanned,
            "packages_checked": len(candidates),
            "findings": len(findings),
            "errors": len(errors),
        },
    )