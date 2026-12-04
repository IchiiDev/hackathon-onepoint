import re
from pathlib import Path

from pydantic import BaseModel, Field

from core.schema import Finding, SkillResult, make_id


class EntryPointItem(BaseModel):
    line: int = Field(ge=1)
    name: str
    kind: str = "entry_point"
    summary: str


class EntryPointList(BaseModel):
    items: list[EntryPointItem] = Field(default_factory=list)


def _llm_discover_in_file(ctx, rel_str: str, lines: list[str]) -> list[EntryPointItem]:
    excerpt_lines = lines[:180]
    numbered = "\n".join(f"{i + 1}: {line}" for i, line in enumerate(excerpt_lines))
    prompt = ctx.render_prompt(
        "prompt.md",
        file_path=rel_str,
        code_excerpt=ctx.tools.redact(numbered),
        settings=ctx.settings,
    )
    resp = ctx.llm(prompt, schema=EntryPointList)
    data = getattr(resp, "data", None)
    if isinstance(data, EntryPointList):
        return data.items[:5]
    return []


def run(ctx) -> SkillResult:
    cfg = ctx.settings or {}
    include = cfg.get("include", ["**/*.py", "**/*.js", "**/*.ts"])
    exclude = cfg.get("exclude", [])
    max_files = int(cfg.get("max_files", 120))
    max_chars = int(cfg.get("max_evidence_chars", 200))
    use_llm = bool(cfg.get("use_llm_enrichment", False))
    route_pat = re.compile(
        cfg.get(
            "route_regex",
            r"(?i)(?:@(?:app|router|bp)\.(?:get|post|put|delete|patch|route)|\b(?:app|router)\.(?:get|post|put|delete|patch|use)\s*\(|\bdef\s+(?:post|get|put|delete|patch|handle|handler|main)\b)",
        )
    )

    findings: list[Finding] = []
    seen_ids: set[str] = set()
    files_scanned = 0
    errors: list[str] = []

    for rel_path in ctx.tools.iter_files(include=include, exclude=exclude):
        if files_scanned >= max_files:
            break
        try:
            lines = ctx.tools.read_lines(rel_path)
            if lines is None:
                continue
            files_scanned += 1
            rel_str = str(Path(rel_path).as_posix())
            matched_in_file = 0

            for lineno, line in enumerate(lines, start=1):
                if not route_pat.search(line):
                    continue
                fid = make_id(ctx.name, "SURF-ENTRY-001", rel_str, lineno)
                if fid in seen_ids:
                    continue
                seen_ids.add(fid)
                matched_in_file += 1

                findings.append(
                    Finding(
                        id=fid,
                        axis=ctx.axis,
                        rule_id="SURF-ENTRY-001",
                        title=f"Entry point or handler in {Path(rel_str).name}",
                        severity="minor",
                        confidence=0.75,
                        basis="measured",
                        file=rel_str,
                        line_start=lineno,
                        line_end=lineno,
                        evidence=ctx.tools.redact(line.strip())[:max_chars],
                        explanation=f"Detected route, handler, or entry point at {rel_str}:{lineno}.",
                        remediation="Ensure input validation, authentication, and authorization are enforced at this entry point.",
                        remediation_source="template",
                        status="candidate",
                        produced_by=f"{ctx.name}:tool",
                    )
                )

            if use_llm and matched_in_file == 0 and lines:
                try:
                    for ep in _llm_discover_in_file(ctx, rel_str, lines):
                        line_no = min(max(1, int(ep.line)), len(lines))
                        fid = make_id(ctx.name, "SURF-ENTRY-LLM", rel_str, line_no)
                        if fid in seen_ids:
                            continue
                        seen_ids.add(fid)
                        ev_line = lines[line_no - 1].strip() if line_no - 1 < len(lines) else ep.name
                        findings.append(
                            Finding(
                                id=fid,
                                axis=ctx.axis,
                                rule_id="SURF-ENTRY-LLM",
                                title=f"Entry point: {ep.name[:80]}",
                                severity="minor",
                                confidence=0.6,
                                basis="estimated",
                                file=rel_str,
                                line_start=line_no,
                                line_end=line_no,
                                evidence=ctx.tools.redact(ev_line)[:max_chars],
                                explanation=ctx.tools.redact(ep.summary)[:400],
                                remediation="Verify explicit schema/type validation on inputs handled by this entry point.",
                                remediation_source="template",
                                status="candidate",
                                produced_by=f"{ctx.name}:llm",
                            )
                        )
                except Exception as llm_exc:
                    errors.append(f"{rel_str} (llm): {type(llm_exc).__name__}: {llm_exc}")

        except Exception as exc:
            errors.append(f"{rel_path}: {type(exc).__name__}: {exc}")

    status = "failed" if errors and not findings else "ok"
    return SkillResult(
        findings=findings,
        status=status,
        notes="\n".join(errors[:20]),
        stats={
            "files_scanned": files_scanned,
            "entry_points": len(findings),
            "errors": len(errors),
        },
    )