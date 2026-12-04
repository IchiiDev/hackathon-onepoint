"""Read-only, deterministic asset inventory for the Green IT axis."""

from __future__ import annotations

import struct
import subprocess
from pathlib import Path

from core.schema import Finding, SkillResult, make_id


ASSET_TYPES = {
    suffix: kind
    for kind, suffixes in {
        "image": ".png .jpg .jpeg .gif .webp .avif .bmp .tif .tiff .svg .ico",
        "video": ".mp4 .webm .mov .m4v .avi .mkv",
        "audio": ".mp3 .wav .ogg .flac .aac",
        "font": ".woff .woff2 .ttf .otf .eot",
        "binary": ".pdf .zip .gz .wasm .exe .dll .so .dylib .bin .jar",
    }.items()
    for suffix in suffixes.split()
}
LEGACY_IMAGES = {".png", ".jpg", ".jpeg"}


def _fixed_dimensions(data: bytes, signature: bytes, offset: int, layout: str) -> tuple[int, int] | None:
    if not data.startswith(signature) or len(data) < offset + struct.calcsize(layout):
        return None
    width, height = struct.unpack_from(layout, data, offset)
    return abs(width), abs(height)


def _webp_extended(data: bytes) -> tuple[int, int]:
    return int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1


def _webp_lossy(data: bytes) -> tuple[int, int] | None:
    if data[23:26] != b"\x9d\x01\x2a":
        return None
    width, height = struct.unpack_from("<HH", data, 26)
    return width & 0x3fff, height & 0x3fff


def _webp_lossless(data: bytes) -> tuple[int, int] | None:
    if data[20] != 0x2f:
        return None
    bits = int.from_bytes(data[21:25], "little")
    return (bits & 0x3fff) + 1, ((bits >> 14) & 0x3fff) + 1


WEBP_DECODERS = {
    b"VP8X": (30, _webp_extended),
    b"VP8 ": (30, _webp_lossy),
    b"VP8L": (25, _webp_lossless),
}


def _webp_dimensions(data: bytes) -> tuple[int, int] | None:
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    variant = WEBP_DECODERS.get(data[12:16])
    return variant[1](data) if variant and len(data) >= variant[0] else None


def _jpeg_dimensions(data: bytes) -> tuple[int, int] | None:
    if not data.startswith(b"\xff\xd8"):
        return None
    pos = 2
    while pos + 4 <= len(data) and data[pos] == 0xff:
        marker = data[pos + 1]
        if marker in (0xd8, 0xd9, 0x01) or 0xd0 <= marker <= 0xd7:
            pos += 2
            continue
        length = int.from_bytes(data[pos + 2:pos + 4], "big")
        if length < 2 or pos + 2 + length > len(data):
            break
        if marker in range(0xc0, 0xd0) and marker not in (0xc4, 0xc8, 0xcc) and length >= 7:
            return int.from_bytes(data[pos + 7:pos + 9], "big"), int.from_bytes(data[pos + 5:pos + 7], "big")
        pos += 2 + length
    return None


DIMENSION_READERS = {
    ".png": lambda data: _fixed_dimensions(data, b"\x89PNG\r\n\x1a\n", 16, ">II"),
    ".gif": lambda data: _fixed_dimensions(data, data[:6], 6, "<HH") if data[:6] in (b"GIF87a", b"GIF89a") else None,
    ".bmp": lambda data: _fixed_dimensions(data, b"BM", 18, "<ii"),
    ".webp": _webp_dimensions,
    ".jpg": _jpeg_dimensions,
    ".jpeg": _jpeg_dimensions,
}


def _tracked_paths(repo: Path) -> set[str] | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), "ls-files", "--cached", "-z", "--full-name"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=15,
        )
        return {p.decode("utf-8", "surrogateescape") for p in result.stdout.split(b"\0") if p}
    except (OSError, subprocess.SubprocessError):
        return None


def _severity(size: int, thresholds: dict[str, int]) -> str | None:
    for level in ("critical", "major", "minor"):
        if size >= thresholds[level]:
            return level
    return None


def run(ctx) -> SkillResult:
    cfg = ctx.settings or {}
    thresholds = {key: int((cfg.get("thresholds_bytes") or {}).get(key, default))
                  for key, default in (("minor", 300000), ("major", 1000000), ("critical", 5000000))}
    if not 0 < thresholds["minor"] <= thresholds["major"] <= thresholds["critical"]:
        return SkillResult(status="failed", notes="Invalid thresholds_bytes: expected positive ascending values.")
    dimension_limit = int(cfg.get("oversized_dimension_px", 4096))
    legacy_min = int(cfg.get("legacy_format_min_bytes", thresholds["minor"]))
    header_limit = int(cfg.get("max_header_bytes", 262144))
    if min(dimension_limit, legacy_min, header_limit) <= 0:
        return SkillResult(status="failed", notes="Dimension, legacy size, and header limits must be positive.")

    repo = Path(ctx.repo).resolve()
    tracked = _tracked_paths(repo)
    findings: list[Finding] = []
    errors: list[str] = []
    stats = {"assets_scanned": 0, "asset_bytes": 0, "tracked_assets": 0,
             "dimensions_read": 0, "errors": 0, "findings": 0}

    def add(rule: str, title: str, rel: str, severity: str, evidence: str,
            explanation: str, remediation: str, confidence: float = 1.0) -> None:
        findings.append(Finding(
            id=make_id(ctx.name, rule, rel, 0), axis=ctx.axis, rule_id=rule,
            title=title, severity=severity, confidence=confidence, basis="measured",
            file=rel, line_start=0, line_end=0,
            evidence=ctx.tools.redact(evidence), explanation=explanation,
            remediation=remediation, remediation_source="template", status="candidate",
            produced_by=f"{ctx.name}:tool",
        ))

    for path in ctx.tools.iter_files(include=cfg.get("include", ["**/*"]),
                                     exclude=cfg.get("exclude", ["**/.git/**"])):
        rel = str(path)
        suffix = Path(rel).suffix.lower()
        kind = ASSET_TYPES.get(suffix)
        if kind is None:
            continue
        try:
            candidate = repo / rel
            if candidate.is_symlink() or not candidate.is_file() or not candidate.resolve().is_relative_to(repo):
                continue
            size = candidate.stat().st_size
            stats["assets_scanned"] += 1
            stats["asset_bytes"] += size
            is_tracked = tracked is not None and rel in tracked
            stats["tracked_assets"] += int(is_tracked)
            level = _severity(size, thresholds)
            if level:
                add("GREEN-ASSET-SIZE", f"Large {kind} asset", rel, level,
                    f"{rel}: {size} bytes ({kind})", "Asset size exceeds the configured threshold.",
                    "Compress or resize the asset for its actual use; retain the original only if required.")
                if is_tracked:
                    add("GREEN-TRACKED-ASSET", "Large asset committed to Git", rel, level,
                        f"{rel}: {size} bytes; tracked by Git", "This asset contributes to repository and clone size.",
                        "Consider an optimized asset or external artifact storage when the source file need not live in Git.")
            if suffix in DIMENSION_READERS:
                with candidate.open("rb") as stream:
                    header = stream.read(header_limit)
                dimensions = DIMENSION_READERS[suffix](header)
                if dimensions and all(0 < value <= 1_000_000 for value in dimensions):
                    stats["dimensions_read"] += 1
                    if max(dimensions) > dimension_limit:
                        add("GREEN-IMAGE-DIMENSIONS", "Oversized image dimensions", rel,
                            level or "minor", f"{rel}: {dimensions[0]} x {dimensions[1]} pixels; {size} bytes",
                            "Intrinsic dimensions exceed the configured limit; suitability depends on display use.",
                            "Check rendered dimensions and export an appropriately sized derivative.", 0.8)
                if suffix in LEGACY_IMAGES and size >= legacy_min:
                    add("GREEN-LEGACY-IMAGE", "Large PNG or JPEG asset", rel,
                        level or "minor", f"{rel}: {size} bytes; {suffix.lstrip('.').upper()} format",
                        "A modern format may reduce transfer size, depending on image content and browser support.",
                        "Compare a visually equivalent WebP or AVIF export and use the smaller suitable format.", 0.7)
        except (OSError, ValueError) as exc:
            errors.append(f"{rel}: {type(exc).__name__}: {exc}")

    stats["errors"] = len(errors)
    stats["findings"] = len(findings)
    return SkillResult(findings=findings, status="failed" if errors and not stats["assets_scanned"] else "ok",
                       notes="\n".join(errors[:20]), stats=stats)
