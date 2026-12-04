"""Report builder: findings + manifest + report settings -> Markdown and JSON.

Pure function of its inputs (no model calls). A later `report_writer` skill may add an LLM-written summary on top.
"""
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from ..repo_tools import redact
from ..schema import SEVERITY_ORDER, Finding

STRINGS = {
    "en": {
        "title": "Repository audit report", "target": "Target", "date": "Date", "run": "Run", "mode": "Run mode",
        "summary": "Summary", "axis": "Axis", "total": "Total", "verified": "verified by triage",
        "unverified": "reported by a scanner, not reviewed", "priorities": "Top priorities",
        "none": "No finding.", "not_assessed": "Not assessed: no skill of this axis completed in this run, so this absence of findings is not a clean result.", "not_impl": "Catalog skills not implemented yet", "location": "Location", "rule": "Rule", "confidence": "Confidence", "basis": "Basis",
        "measured": "measured", "estimated": "estimated", "evidence": "Evidence", "why": "Why it matters",
        "fix": "Suggested fix", "fix_template": "standard guidance", "fix_llm": "tailored by a model",
        "produced": "Produced by", "more": "Other occurrences of this rule", "dismissed": "Appendix: dismissed findings",
        "dismissed_note": "Reviewed by triage and judged not to be real issues. Listed for transparency.",
        "coverage": "Coverage and method", "skill": "Skill", "status": "Status", "notes": "Notes",
        "models": "Models used", "calls": "calls", "failed": "failed calls", "degraded": "Models not available in this run",
        "critical": "Critical", "major": "Major", "minor": "Minor", "confirmed": "confirmed", "candidate": "unverified",
        "method": ("Deterministic scanners find candidate issues with a file and line. Language models then triage each candidate "
                   "on a small code excerpt. Evidence is redacted: secrets never appear in this report. Findings marked "
                   "'estimated' are inferences, not measurements."),
        "axes": {"security": "Security", "green_it": "Green IT", "accessibility": "Accessibility",
                 "general_practices": "General practices"},
    },
}
AXIS_ORDER = ["security", "green_it", "accessibility", "general_practices"]


def _cell(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _fence(text: str) -> str:
    return "```\n" + text.replace("```", "'''") + "\n```"


def _loc(f: Finding) -> str:
    if not f.file:
        return "-"
    if f.line_start and f.line_end and f.line_end != f.line_start:
        return f"{f.file}:{f.line_start}-{f.line_end}"
    return f"{f.file}:{f.line_start}" if f.line_start else f.file


def select_findings(findings: list, rcfg: dict) -> tuple:
    min_sev = SEVERITY_ORDER.get(rcfg.get("min_severity", "minor"), 1)
    statuses = set(rcfg.get("include_statuses") or ["confirmed", "candidate"])
    shown = [f for f in findings if f.status in statuses and SEVERITY_ORDER[f.severity] >= min_sev]
    dismissed = [f for f in findings if f.status == "dismissed"] if rcfg.get("dismissed_appendix") else []
    return shown, dismissed


def sort_key(f: Finding):
    return (-SEVERITY_ORDER[f.severity], -f.confidence, f.file or "", f.line_start or 0)


def render_markdown(findings: list, manifest: dict, pipe: dict) -> str:
    rcfg = pipe.get("report") or {}
    t = STRINGS["en"]
    clean = []
    for f in findings:  # defense in depth: redact again at report time
        clean.append(f.model_copy(update={"evidence": redact(f.evidence), "explanation": redact(f.explanation)}))
    shown, dismissed = select_findings(clean, rcfg)
    shown.sort(key=sort_key)
    max_detail = int(rcfg.get("max_detailed_per_rule", 5))
    unverified_tag = bool(rcfg.get("mark_unverified", True))
    out = [f"# {rcfg.get('title') or t['title']}", ""]
    out.append(f"- **{t['target']}**: `{manifest.get('target', '?')}`")
    out.append(f"- **{t['date']}**: {manifest.get('finished') or manifest.get('started', '')}")
    out.append(f"- **{t['run']}**: `{manifest.get('run_id', '')}`, {t['mode']}: `{manifest.get('mode', '')}`")
    out.append("")

    # summary
    out += [f"## {t['summary']}", ""]
    by = defaultdict(Counter)
    for f in shown:
        by[f.axis][f.severity] += 1
    out.append(f"| {t['axis']} | {t['critical']} | {t['major']} | {t['minor']} | {t['total']} |")
    out.append("|---|---:|---:|---:|---:|")
    for ax in AXIS_ORDER:
        if ax in by or (pipe.get("axes") or {}).get(ax, {}).get("enabled", True):
            c = by.get(ax, Counter())
            out.append(f"| {t['axes'][ax]} | {c['critical']} | {c['major']} | {c['minor']} | {sum(c.values())} |")
    ver = sum(1 for f in shown if f.status == "confirmed")
    out += ["", f"{len(shown)} finding(s): {ver} {t['verified']}, {len(shown) - ver} {t['unverified']}.", ""]

    # priorities
    crit = [f for f in shown if f.severity == "critical"][:10]
    if crit:
        out += [f"## {t['priorities']}", ""]
        for f in crit:
            out.append(f"- **{f.title}**: `{_loc(f)}` ({t['axes'][f.axis]})")
        out.append("")

    ran = {s.get("axis") for s in (manifest.get("skills") or {}).values() if s.get("status") == "ok"}
    # per axis
    for ax in AXIS_ORDER:
        items = [f for f in shown if f.axis == ax]
        if not items and not (pipe.get("axes") or {}).get(ax, {}).get("enabled", True):
            continue
        out += [f"## {t['axes'][ax]}", ""]
        if not items:
            out += [t["none"] if ax in ran else f"**{t['not_assessed']}**", ""]
            continue
        per_rule = Counter()
        overflow = defaultdict(list)
        for f in items:
            per_rule[f.rule_id] += 1
            if per_rule[f.rule_id] > max_detail:
                overflow[f.rule_id].append(f)
                continue
            tag = t[f.severity].upper()
            flag = "" if f.status == "confirmed" or not unverified_tag else f" ({t['candidate']})"
            out += [f"### [{tag}] {f.title}{flag}", ""]
            meta = [f"{t['location']}: `{_loc(f)}`", f"{t['rule']}: `{f.rule_id}`", f"{t['basis']}: {t[f.basis]}"]
            if rcfg.get("show_confidence", True):
                meta.append(f"{t['confidence']}: {f.confidence:.2f}")
            out += [" · ".join(meta), ""]
            if f.metrics:
                out += ["**Measured**: " + ", ".join(f"{k} = {v:g}" for k, v in sorted(f.metrics.items())), ""]
            if f.evidence:
                out += [f"**{t['evidence']}**", "", _fence(f.evidence), ""]
            if f.explanation:
                out += [f"**{t['why']}**: " + f.explanation.strip().replace("\n", "  \n"), ""]
            if f.remediation:
                src = t["fix_llm"] if f.remediation_source == "llm" else t["fix_template"]
                out += [f"**{t['fix']}** ({src}): {f.remediation.strip()}", ""]
            if rcfg.get("show_model_attribution", True) and f.produced_by:
                out += [f"_{t['produced']}: {f.produced_by}_", ""]
        for rule, rest in overflow.items():
            out += [f"**{t['more']} `{rule}`** ({len(rest)})", "", f"| {t['location']} | {t['status']} |", "|---|---|"]
            out += [f"| `{_cell(_loc(f))}` | {t[f.status] if f.status in t else f.status} |" for f in rest]
            out.append("")

    if dismissed:
        out += [f"## {t['dismissed']}", "", t["dismissed_note"], "", f"| {t['rule']} | {t['location']} | {t['why']} |", "|---|---|---|"]
        out += [f"| `{f.rule_id}` | `{_cell(_loc(f))}` | {_cell(f.explanation.splitlines()[-1] if f.explanation else '')} |"
                for f in sorted(dismissed, key=sort_key)]
        out.append("")

    # coverage
    out += [f"## {t['coverage']}", "", t["method"], ""]
    if rcfg.get("show_skipped_skills", True):
        out += [f"| {t['skill']} | {t['status']} | {t['notes']} |", "|---|---|---|"]
        not_impl = sorted(n for n, s in (manifest.get("skills") or {}).items() if s.get("status") == "not_implemented")
        for name, s in sorted((manifest.get("skills") or {}).items()):
            if s.get("status") in ("disabled", "not_selected", "not_implemented"):
                continue
            out.append(f"| `{name}` | {s.get('status')} | {_cell((s.get('notes') or '')[:140])} |")
        out.append("")
        if not_impl:
            out += [f"**{t['not_impl']}** ({len(not_impl)}): " + ", ".join(f"`{n}`" for n in not_impl), ""]
    usage = manifest.get("model_usage") or {}
    if usage:
        out += [f"**{t['models']}**", ""]
        for alias, u in sorted(usage.items()):
            out.append(f"- `{alias}`: {u['calls']} {t['calls']}, {u['failures']} {t['failed']}")
        out.append("")
    unavailable = manifest.get("models_unavailable") or {}
    if unavailable:
        out += [f"**{t['degraded']}**: " + ", ".join(f"`{a}` ({r})" for a, r in unavailable.items()), ""]
    return "\n".join(out).rstrip() + "\n"


def write_report(findings: list, manifest: dict, pipe: dict, run_report_dir: Path, results_dir: Path) -> dict:
    rcfg = pipe.get("report") or {}
    formats = rcfg.get("formats") or ["markdown", "json"]
    shown, _ = select_findings(findings, rcfg)
    shown.sort(key=sort_key)
    written = {}
    for target in (Path(run_report_dir), Path(results_dir)):
        target.mkdir(parents=True, exist_ok=True)
        if "markdown" in formats:
            (target / "report.md").write_text(render_markdown(findings, manifest, pipe), encoding="utf-8")
        if "json" in formats:
            payload = {"run_id": manifest.get("run_id"), "target": manifest.get("target"),
                       "generated": datetime.now().isoformat(timespec="seconds"),
                       "findings": [f.model_dump() for f in shown]}
            (target / "findings.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
        written[str(target)] = sorted(p.name for p in target.iterdir())
    return written
