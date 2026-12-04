from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib import error, request

from core.schema import Finding, SkillResult, make_id

REQ_LINE_RE = re.compile(r"^\s*([A-Za-z0-9_.\-]+)\s*==\s*([^\s;#]+)")


def _extract_packages_from_lockfile(rel_str: str, lines: list[str]) -> list[tuple[str, str, str, int]]:
    """Retourne une liste de (ecosystem, package_name, version, lineno)."""
    name = Path(rel_str).name.lower()
    packages: list[tuple[str, str, str, int]] = []

    if name == "package-lock.json":
        try:
            data = json.loads("\n".join(lines))
            deps = data.get("packages") or data.get("dependencies") or {}
            if isinstance(deps, dict):
                for pkg_path, meta in deps.items():
                    if not isinstance(meta, dict):
                        continue
                    version = str(meta.get("version") or "").strip()
                    if not version:
                        continue
                    clean_name = pkg_path.split("node_modules/")[-1].strip("/")
                    if clean_name:
                        packages.append(("npm", clean_name, version, 1))
        except Exception:
            pass
        return packages

    if name.startswith("requirements") and name.endswith(".txt"):
        for idx, line in enumerate(lines, start=1):
            m = REQ_LINE_RE.match(line)
            if m:
                packages.append(("PyPI", m.group(1), m.group(2), idx))
        return packages

    if name == "cargo.lock":
        current_pkg: str | None = None
        current_line = 1
        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            if stripped == "[[package]]":
                current_pkg = None
                current_line = idx
            elif stripped.startswith("name = "):
                current_pkg = stripped.split("=", 1)[1].strip().strip('"').strip("'")
            elif stripped.startswith("version = ") and current_pkg:
                ver = stripped.split("=", 1)[1].strip().strip('"').strip("'")
                packages.append(("crates.io", current_pkg, ver, current_line))
                current_pkg = None
        return packages

    if name == "go.mod":
        for idx, line in enumerate(lines, start=1):
            parts = line.strip().split()
            if len(parts) >= 2 and parts[0] != "module" and parts[0] != "go" and parts[1].startswith("v"):
                packages.append(("Go", parts[0], parts[1], idx))
        return packages

    return packages


def _query_osv_batch(
    packages: list[tuple[str, str, str, str, int]],
    api_url: str,
    timeout: int,
) -> dict[int, list[dict[str, Any]]]:
    """Interroge l'API batch OSV.dev pour les paquets (ecosystem, name, version)."""
    queries = [
        {
            "package": {"ecosystem": eco, "name": pkg},
            "version": ver,
        }
        for _, eco, pkg, ver, _ in packages
    ]
    payload = json.dumps({"queries": queries}).encode("utf-8")
    req = request.Request(
        api_url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8"))

    vulns_by_idx: dict[int, list[dict[str, Any]]] = {}
    results = body.get("results") or []
    for idx, entry in enumerate(results):
        if isinstance(entry, dict) and entry.get("vulns"):
            vulns_by_idx[idx] = entry["vulns"]
    return vulns_by_idx


def _map_osv_severity(vuln: dict[str, Any]) -> str:
    db_sev = ((vuln.get("database_specific") or {}).get("severity") or "").upper()
    if db_sev in {"CRITICAL"}:
        return "critical"
    if db_sev in {"HIGH", "MODERATE", "MEDIUM"}:
        return "major"
    return "minor"


def run(ctx) -> SkillResult:
    cfg = ctx.settings or {}
    include = cfg.get("include", ["**/package-lock.json", "**/requirements*.txt", "**/Cargo.lock", "**/go.mod"])
    exclude = cfg.get("exclude", [])
    max_chars = int(cfg.get("max_evidence_chars", 200))
    allow_network = bool(cfg.get("allow_network", False))
    api_url = str(cfg.get("osv_api_url", "https://api.osv.dev/v1/querybatch"))
    timeout = int(cfg.get("request_timeout_seconds", 8))

    findings: list[Finding] = []
    seen_ids: set[str] = set()
    lockfiles_scanned = 0
    errors: list[str] = []

    # 1. Hook optionnel OSV-Scanner fourni par l'environnement/runner (local ou DB offline)
    osv_hook = getattr(ctx.tools, "run_osv_scanner", None)
    if callable(osv_hook):
        try:
            for item in osv_hook(ctx.repo, cfg) or []:
                file_path = str(item.get("file", ""))
                lineno = int(item.get("line_start", item.get("line", 1)) or 1)
                vuln_id = str(item.get("rule_id", item.get("id", "OSV-UNKNOWN")))
                if not file_path:
                    continue
                fid = make_id(ctx.name, vuln_id, file_path, lineno)
                if fid in seen_ids:
                    continue
                seen_ids.add(fid)
                findings.append(
                    Finding(
                        id=fid,
                        axis=ctx.axis,
                        rule_id=vuln_id,
                        title=str(item.get("title", f"Vulnerable dependency ({vuln_id})")),
                        severity=str(item.get("severity", "major")),
                        confidence=float(item.get("confidence", 0.9)),
                        basis="measured",
                        file=file_path,
                        line_start=lineno,
                        line_end=int(item.get("line_end", lineno) or lineno),
                        evidence=ctx.tools.redact(str(item.get("evidence", vuln_id)).strip())[:max_chars],
                        explanation=str(item.get("explanation", f"Known vulnerability {vuln_id} reported by OSV-Scanner.")),
                        remediation=str(item.get("remediation", "Upgrade the affected package to a patched version.")),
                        remediation_source="tool",
                        status="candidate",
                        produced_by=f"{ctx.name}:osv_scanner",
                    )
                )
        except Exception as exc:
            errors.append(f"osv_scanner hook: {type(exc).__name__}: {exc}")

    # 2. Analyse des lockfiles/manifests et requête OSV optionnelle si réseau autorisé
    extracted: list[tuple[str, str, str, str, int]] = []
    for rel_path in ctx.tools.iter_files(include=include, exclude=exclude):
        try:
            lines = ctx.tools.read_lines(rel_path)
            if lines is None:
                continue
            lockfiles_scanned += 1
            rel_str = str(Path(rel_path).as_posix())
            for eco, pkg, ver, lineno in _extract_packages_from_lockfile(rel_str, lines):
                extracted.append((rel_str, eco, pkg, ver, lineno))
        except Exception as exc:
            errors.append(f"{rel_path}: {type(exc).__name__}: {exc}")

    if allow_network and extracted:
        try:
            vulns_map = _query_osv_batch(extracted, api_url=api_url, timeout=timeout)
            for idx, vulns in vulns_map.items():
                rel_str, eco, pkg, ver, lineno = extracted[idx]
                for v in vulns:
                    vuln_id = str(v.get("id") or "OSV-VULN")
                    fid = make_id(ctx.name, vuln_id, f"{rel_str}:{pkg}@{ver}", lineno)
                    if fid in seen_ids:
                        continue
                    seen_ids.add(fid)
                    summary = str(v.get("summary") or v.get("details") or f"Vulnerability {vuln_id} in {pkg}@{ver}").strip()
                    ev = ctx.tools.redact(f"{eco}:{pkg}=={ver} ({vuln_id})")[:max_chars]
                    findings.append(
                        Finding(
                            id=fid,
                            axis=ctx.axis,
                            rule_id=vuln_id,
                            title=f"{vuln_id} in {pkg} ({ver})",
                            severity=_map_osv_severity(v),
                            confidence=0.85,
                            basis="measured",
                            file=rel_str,
                            line_start=lineno,
                            line_end=lineno,
                            evidence=ev,
                            explanation=summary[:400],
                            remediation=f"Update {pkg} from {ver} to a non-vulnerable release tracked by {vuln_id}.",
                            remediation_source="template",
                            status="candidate",
                            produced_by=f"{ctx.name}:osv_api",
                        )
                    )
        except (error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            errors.append(f"osv_api network error: {type(exc).__name__}: {exc}")

    status = "failed" if errors and not findings and not allow_network else "ok"
    return SkillResult(
        findings=findings,
        status=status,
        notes="\n".join(errors[:20]),
        stats={
            "lockfiles_scanned": lockfiles_scanned,
            "packages_parsed": len(extracted),
            "findings": len(findings),
            "network_enabled": allow_network,
            "errors": len(errors),
        },
    )