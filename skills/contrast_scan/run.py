import re
from pathlib import Path

from core.schema import Finding, SkillResult, make_id


NAMED_COLORS = {
    "black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0),
    "green": (0, 128, 0), "blue": (0, 0, 255), "gray": (128, 128, 128),
    "grey": (128, 128, 128), "yellow": (255, 255, 0),
}


def _rgb(value: str) -> tuple[int, int, int] | None:
    value = value.strip().lower()
    if value in NAMED_COLORS:
        return NAMED_COLORS[value]
    match = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6})", value)
    if match:
        raw = match.group(1)
        if len(raw) == 3:
            raw = "".join(char * 2 for char in raw)
        return tuple(int(raw[i:i + 2], 16) for i in (0, 2, 4))
    match = re.fullmatch(r"rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})(?:\s*,[^)]*)?\)", value)
    if match:
        channels = tuple(int(part) for part in match.groups())
        return channels if all(0 <= channel <= 255 for channel in channels) else None
    return None


def _luminance(rgb: tuple[int, int, int]) -> float:
    channels = [v / 255 for v in rgb]
    linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(foreground, background) -> float:
    light, dark = sorted((_luminance(foreground), _luminance(background)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def run(ctx) -> SkillResult:
    cfg = ctx.settings or {}
    try:
        threshold = float(cfg.get("minimum_ratio", 4.5))
        if threshold <= 1:
            raise ValueError("minimum_ratio must be greater than 1")
    except (TypeError, ValueError) as exc:
        return SkillResult(status="failed", notes=f"Invalid settings: {exc}")

    findings: list[Finding] = []
    errors: list[str] = []
    files_scanned = 0
    for path in ctx.tools.iter_files(
        include=cfg.get("include", ["**/*.css", "**/*.scss"]),
        exclude=cfg.get("exclude", []),
    ):
        try:
            lines = ctx.tools.read_lines(path)
            if lines is None:
                continue
            files_scanned += 1
            text = "\n".join(lines)
            rel = str(Path(path).as_posix())
            blocks = list(re.finditer(r"([^{}]+)\{([^{}]*)\}", text, re.DOTALL))
            for block in blocks:
                selector, declarations_text = block.groups()
                declarations = {
                    key.lower(): value.strip()
                    for key, value in re.findall(r"([\w-]+)\s*:\s*([^;]+)", declarations_text)
                }
                foreground = _rgb(declarations.get("color", ""))
                background = _rgb(declarations.get("background-color", declarations.get("background", "")))
                if foreground is None or background is None:
                    continue
                ratio = _contrast(foreground, background)
                if ratio >= threshold:
                    continue
                line = text.count("\n", 0, block.start()) + 1
                evidence = lines[line - 1] if line <= len(lines) else selector.strip()
                findings.append(Finding(
                    id=make_id(ctx.name, "A11Y-CONTRAST-LOW", rel, line),
                    axis=ctx.axis, rule_id="A11Y-CONTRAST-LOW",
                    title="Text and background colors may have insufficient contrast",
                    severity="major", confidence=0.65, basis="estimated", file=rel,
                    line_start=line, line_end=line,
                    evidence=ctx.tools.redact(evidence.strip())[:200],
                    explanation=f"Declared colors have a contrast ratio of {ratio:.2f}:1, below {threshold:.1f}:1.",
                    remediation="Choose a foreground/background pair that meets WCAG contrast for the text size.",
                    remediation_source="template", status="candidate", produced_by=f"{ctx.name}:tool",
                ))
        except Exception as exc:
            errors.append(f"{path}: {type(exc).__name__}: {exc}")
    return SkillResult(findings=findings, status="failed" if errors and not findings else "ok",
                       notes="\n".join(errors[:20]),
                       stats={"files_scanned": files_scanned, "findings": len(findings), "errors": len(errors)})
