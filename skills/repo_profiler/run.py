from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from core.schema import Finding, SkillResult, make_id

EXTENSION_TO_LANGUAGE: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".kt": "kotlin",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".rb": "ruby",
    ".php": "php",
    ".swift": "swift",
    ".sh": "shell",
    ".bash": "shell",
    ".ps1": "powershell",
    ".sql": "sql",
    ".html": "html",
    ".css": "css",
    ".scss": "scss",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".md": "markdown",
    ".dockerfile": "dockerfile",
}

MANIFEST_FILENAMES: dict[str, str] = {
    "pyproject.toml": "python",
    "requirements.txt": "python",
    "setup.py": "python",
    "Pipfile": "python",
    "poetry.lock": "python",
    "package.json": "javascript",
    "tsconfig.json": "typescript",
    "go.mod": "go",
    "Cargo.toml": "rust",
    "pom.xml": "java",
    "build.gradle": "java",
    "build.gradle.kts": "kotlin",
    "Gemfile": "ruby",
    "composer.json": "php",
    "Package.swift": "swift",
    "Dockerfile": "dockerfile",
    "docker-compose.yml": "docker",
    "docker-compose.yaml": "docker",
}

FRAMEWORK_MARKERS: dict[str, list[str]] = {
    "fastapi": ["fastapi"],
    "flask": ["flask"],
    "django": ["django"],
    "react": ["\"react\"", "'react'"],
    "next": ["\"next\"", "'next'", "next.config."],
    "vue": ["\"vue\"", "'vue'"],
    "angular": ["@angular/core", "angular.json"],
    "express": ["\"express\"", "'express'"],
    "nestjs": ["@nestjs/core"],
    "spring": ["org.springframework"],
    "tokio": ["tokio"],
    "gin": ["github.com/gin-gonic/gin"],
}

WEB_MARKERS = {
    "react", "next", "vue", "angular", "express", "nestjs",
    "fastapi", "flask", "django", "html", "css", "scss",
}

NATIVE_LANGUAGES = {"c", "cpp", "rust", "go", "swift", "kotlin", "java", "csharp"}


def _detect_frameworks_from_text(text: str, filename: str, detected: set[str]) -> None:
    lowered = text.lower()
    for fw, markers in FRAMEWORK_MARKERS.items():
        if any(m.lower() in lowered or m.lower() in filename.lower() for m in markers):
            detected.add(fw)


def _classify_app_type(
    languages: list[str],
    frameworks: list[str],
    files: list[str],
) -> str:
    fw_set = set(frameworks)
    lang_set = set(languages)
    has_web = bool(fw_set & WEB_MARKERS) or any(
        f.endswith((".html", ".css", ".scss", ".tsx", ".jsx")) for f in files
    )
    has_native = bool(lang_set & NATIVE_LANGUAGES) or any(
        f.endswith(("Cargo.toml", "go.mod", "CMakeLists.txt")) for f in files
    )
    has_cli = any(
        re.search(r"(cli|argparse|typer|click|cobra|clap)", f, re.IGNORECASE)
        for f in files
    )

    if has_web and has_native:
        return "mixed"
    if has_web:
        return "web"
    if has_native:
        return "native"
    if has_cli:
        return "cli"
    return "library"


def run(ctx) -> SkillResult:
    cfg = ctx.settings or {}
    include = cfg.get("include", ["**/*"])
    exclude = cfg.get("exclude", [])
    max_files = int(cfg.get("max_files", 5000))
    max_file_bytes = int(cfg.get("max_file_bytes", 524_288))
    max_inventory = int(cfg.get("max_inventory_files", 200))
    emit_manifest_findings = bool(cfg.get("emit_manifest_findings", True))

    lang_counts: dict[str, int] = {}
    frameworks_set: set[str] = set()
    manifests: list[str] = []
    inventory_files: list[str] = []
    findings: list[Finding] = []
    errors: list[str] = []

    total_files = 0
    total_lines = 0
    skipped_binary = 0

    for rel_path in ctx.tools.iter_files(include=include, exclude=exclude):
        if total_files >= max_files:
            break
        try:
            rel_str = str(rel_path)
            lines = ctx.tools.read_lines(rel_path)
            if lines is None:
                skipped_binary += 1
                continue

            total_files += 1
            total_lines += len(lines)

            if len(inventory_files) < max_inventory:
                inventory_files.append(rel_str)

            name = Path(rel_str).name
            ext = Path(rel_str).suffix.lower()
            if name.lower() == "dockerfile":
                ext = ".dockerfile"

            lang = EXTENSION_TO_LANGUAGE.get(ext) or MANIFEST_FILENAMES.get(name)
            if lang:
                lang_counts[lang] = lang_counts.get(lang, 0) + 1

            joined_preview = "\n".join(lines[:120])
            if len(joined_preview.encode("utf-8", errors="ignore")) <= max_file_bytes:
                _detect_frameworks_from_text(joined_preview, name, frameworks_set)

            if name in MANIFEST_FILENAMES:
                manifests.append(rel_str)
                if emit_manifest_findings:
                    safe_line = ctx.tools.redact(lines[0].strip() if lines else name)[:200]
                    findings.append(
                        Finding(
                            id=make_id(ctx.name, "PROF-MANIFEST", rel_str, 1),
                            axis=ctx.axis,
                            rule_id="PROF-MANIFEST",
                            title=f"Detected project manifest ({name})",
                            severity="minor",
                            confidence=0.95,
                            basis="measured",
                            file=rel_str,
                            line_start=1,
                            line_end=1,
                            evidence=safe_line,
                            explanation=f"Project manifest '{rel_str}' detected during repository profiling.",
                            remediation="Ensure dependency lockfiles and manifest versions are kept consistent.",
                            remediation_source="template",
                            status="candidate",
                            produced_by=f"{ctx.name}:tool",
                        )
                    )
        except Exception as exc:  # rule 7: one bad file must not fail the skill
            errors.append(f"{rel_path}: {type(exc).__name__}: {exc}")

    sorted_languages = [
        k for k, _ in sorted(lang_counts.items(), key=lambda kv: kv[1], reverse=True)
    ]
    sorted_frameworks = sorted(frameworks_set)
    sorted_manifests = sorted(set(manifests))
    app_type = _classify_app_type(sorted_languages, sorted_frameworks, inventory_files)

    profile_payload: dict[str, Any] = {
        "repo_name": Path(ctx.repo).name if getattr(ctx, "repo", None) else "unknown",
        "language": sorted_languages[0] if sorted_languages else "unknown",
        "languages": sorted_languages,
        "language_file_counts": lang_counts,
        "frameworks": sorted_frameworks,
        "manifests": sorted_manifests,
        "stack": [app_type],
        "app_type": app_type,
        "is_web": app_type in {"web", "mixed"},
        "is_native": app_type in {"native", "mixed"},
        "file_count": total_files,
        "line_count": total_lines,
        "files": inventory_files,
    }

    # Expose profile on ctx when supported by the runner/mock without violating rule 1
    try:
        setattr(ctx, "profile", profile_payload)
    except Exception:
        pass

    # Write profile.json to skill workdir if available
    workdir = getattr(ctx, "workdir", None)
    if workdir is not None:
        try:
            Path(workdir).mkdir(parents=True, exist_ok=True)
            (Path(workdir) / "profile.json").write_text(
                json.dumps(profile_payload, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            errors.append(f"workdir profile.json: {type(exc).__name__}: {exc}")

    status = "failed" if errors and total_files == 0 else "ok"
    return SkillResult(
        findings=findings,
        status=status,
        notes="\n".join(errors[:20]),
        stats={
            "files_scanned": total_files,
            "total_lines": total_lines,
            "skipped_binary": skipped_binary,
            "languages_count": len(sorted_languages),
            "frameworks_count": len(sorted_frameworks),
            "manifests_count": len(sorted_manifests),
            "errors": len(errors),
        },
    )