"""Inventory committed repository weight without changing the target tree."""

from __future__ import annotations

import hashlib
import re
import subprocess
from collections import defaultdict
from pathlib import Path

from core.schema import Finding, SkillResult, make_id


LOCKFILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "bun.lockb",
             "bun.lock", "poetry.lock", "Pipfile.lock", "Cargo.lock", "Gemfile.lock",
             "composer.lock", "uv.lock"}
DOCKER_FROM = re.compile(r"^\s*FROM\s+(?:--platform=\S+\s+)?(\S+)", re.IGNORECASE)
HEAVY_BASES = {"node", "python", "ruby", "openjdk", "eclipse-temurin", "golang", "ubuntu", "debian"}


def _tracked_paths(repo: Path) -> list[str] | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), "ls-files", "--cached", "-z", "--full-name"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=15,
        )
        return [path.decode("utf-8", "surrogateescape") for path in result.stdout.split(b"\0") if path]
    except (OSError, subprocess.SubprocessError):
        return None


def _severity(size: int, thresholds: dict[str, int]) -> str | None:
    return next((level for level in ("critical", "major", "minor") if size >= thresholds[level]), None)


def _digest(path: Path) -> bytes:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.digest()


def _generated_group(rel: str, directories: set[str], suffixes: set[str]) -> str | None:
    parts = Path(rel).parts
    return next(("/".join(parts[:index + 1]) for index, part in enumerate(parts[:-1])
                 if part in directories), rel if Path(rel).suffix.lower() in suffixes else None)


def _docker_base(image: str) -> bool:
    name = image.split("/", 1)[-1].split(":", 1)[0].split("@", 1)[0]
    tag = image.split(":", 1)[1].split("@", 1)[0].lower() if ":" in image.rsplit("/", 1)[-1] else ""
    return name in HEAVY_BASES and not any(word in tag for word in ("alpine", "slim", "minimal", "distroless", "jre"))


def run(ctx) -> SkillResult:
    cfg = ctx.settings or {}
    try:
        raw = cfg.get("thresholds_bytes") or {}
        thresholds = {key: int(raw.get(key, default)) for key, default in
                      (("minor", 1000000), ("major", 5000000), ("critical", 25000000))}
        duplicate_min = int(cfg.get("duplicate_min_bytes", thresholds["minor"]))
        if not 0 < thresholds["minor"] <= thresholds["major"] <= thresholds["critical"] or duplicate_min <= 0:
            raise ValueError("thresholds must be positive and ascending")
    except (TypeError, ValueError) as exc:
        return SkillResult(status="failed", notes=f"Invalid size settings: {exc}")

    repo = Path(ctx.repo).resolve()
    tracked = _tracked_paths(repo)
    if tracked is None:
        return SkillResult(status="skipped", notes="Git tracked-file inventory is unavailable.")

    generated_dirs = set(cfg.get("generated_dirs", []))
    generated_suffixes = set(cfg.get("generated_suffixes", []))
    groups: dict[str, list[tuple[str, int]]] = defaultdict(list)
    size_buckets: dict[int, list[tuple[str, Path]]] = defaultdict(list)
    findings: list[Finding] = []
    errors: list[str] = []
    scanned = total_bytes = 0

    def add(rule: str, title: str, rel: str, severity: str, evidence: str,
            explanation: str, remediation: str, *, line: int = 0,
            basis: str = "measured", confidence: float = 1.0) -> None:
        findings.append(Finding(
            id=make_id(ctx.name, rule, rel, line), axis=ctx.axis, rule_id=rule,
            title=title, severity=severity, confidence=confidence, basis=basis,
            file=rel, line_start=line, line_end=line, evidence=ctx.tools.redact(evidence),
            explanation=explanation, remediation=remediation, remediation_source="template",
            status="candidate", produced_by=f"{ctx.name}:tool",
        ))

    for rel in tracked:
        try:
            path = repo / rel
            if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(repo):
                continue
            size = path.stat().st_size
            scanned += 1
            total_bytes += size
            level = _severity(size, thresholds)
            if level:
                add("GREEN-REPO-LARGE-FILE", "Large file tracked by Git", rel, level,
                    f"{rel}: {size} bytes", "This file adds to checkout size.",
                    "Reduce the file size or store generated artifacts outside Git when appropriate.")
            if path.name in LOCKFILES and level:
                add("GREEN-REPO-LOCKFILE", "Large dependency lockfile", rel, level,
                    f"{rel}: {size} bytes", "The committed lockfile exceeds the configured size threshold.",
                    "Review stale dependencies and lockfile churn; keep the lockfile if required for reproducible builds.")
            group = _generated_group(rel, generated_dirs, generated_suffixes)
            if group:
                groups[group].append((rel, size))
            if size >= duplicate_min:
                size_buckets[size].append((rel, path))
            if path.name == "Dockerfile" or path.name.startswith("Dockerfile."):
                lines = ctx.tools.read_lines(Path(rel))
                for number, line in enumerate(lines or [], 1):
                    match = DOCKER_FROM.match(line)
                    if match and _docker_base(match.group(1)):
                        add("GREEN-REPO-DOCKER-BASE", "Potentially heavy Docker base image", rel,
                            "minor", f"{rel}:{number}: {match.group(1)}",
                            "The image name suggests a general-purpose base; its actual size was not measured.",
                            "Compare image sizes and consider a slim or minimal runtime base if compatible.",
                            line=number, basis="estimated", confidence=0.6)
        except (OSError, ValueError) as exc:
            errors.append(f"{rel}: {type(exc).__name__}: {exc}")

    for group, members in groups.items():
        size = sum(item_size for _, item_size in members)
        add("GREEN-REPO-GENERATED", "Generated output tracked by Git", members[0][0],
            _severity(size, thresholds) or "minor",
            f"{group}: {len(members)} tracked files, {size} bytes",
            "Generated or local output is committed to the repository.",
            "Remove generated output from version control if builds can reproduce it, and add an ignore rule.")

    duplicate_groups = 0
    for size, members in size_buckets.items():
        if len(members) < 2:
            continue
        by_hash: dict[bytes, list[str]] = defaultdict(list)
        for rel, path in members:
            try:
                by_hash[_digest(path)].append(rel)
            except OSError as exc:
                errors.append(f"{rel}: {type(exc).__name__}: {exc}")
        for duplicates in by_hash.values():
            if len(duplicates) < 2:
                continue
            duplicate_groups += 1
            wasted = size * (len(duplicates) - 1)
            add("GREEN-REPO-DUPLICATE", "Duplicate tracked file content", duplicates[1],
                _severity(wasted, thresholds) or "minor",
                f"{len(duplicates)} identical files, {size} bytes each; {wasted} duplicate bytes: " + ", ".join(duplicates[:5]),
                "These tracked files have identical SHA-256 content.",
                "Share one source asset where references and packaging requirements allow it.")

    return SkillResult(findings=findings, status="failed" if errors and not scanned else "ok",
                       notes="\n".join(errors[:20]), stats={"files_scanned": scanned,
                       "tracked_bytes": total_bytes, "generated_groups": len(groups),
                       "duplicate_groups": duplicate_groups, "findings": len(findings), "errors": len(errors)})
