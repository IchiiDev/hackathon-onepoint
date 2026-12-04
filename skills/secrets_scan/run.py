"""secrets_scan: regex patterns (data in skill.yaml) plus sensitive file names. Deterministic, no model.

Git history is not scanned by this built-in scanner (planned: gitleaks wrapper); the result says so.
"""
import re

from core.schema import Finding, SkillResult, make_id

RANK = {"critical": 3, "major": 2, "minor": 1}


def run(ctx) -> SkillResult:
    cfg, t = ctx.settings, ctx.tools
    patterns = []
    for p in cfg["patterns"]:
        patterns.append((p, re.compile(p["regex"])))
    ignore_value = re.compile(cfg["ignore_value_regex"])
    best: dict = {}  # (file, line) -> Finding, keeps the strongest match per line
    files_scanned = 0

    for rel in t.iter_files(exclude=cfg["exclude"]):
        lines = t.read_lines(rel)
        if lines is None:
            continue
        files_scanned += 1
        low = t.match_any(rel, cfg["low_confidence_paths"])
        for lineno, line in enumerate(lines, start=1):
            if len(line) > cfg["max_line_chars"]:
                continue
            for p, rx in patterns:
                if p.get("files") and not t.match_any(rel, p["files"]):
                    continue
                m = rx.search(line)
                if not m:
                    continue
                if "value" in rx.groupindex and ignore_value.search(m.group("value")):
                    continue  # a reference or an obvious placeholder
                conf = p["confidence"] * (cfg["low_confidence_factor"] if low else 1.0)
                f = Finding(
                    id=make_id(ctx.name, p["rule_id"], str(rel), lineno), axis="security", rule_id=p["rule_id"],
                    title=p["title"], severity=p["severity"], confidence=round(conf, 2), basis="measured",
                    file=str(rel), line_start=lineno, line_end=lineno,
                    evidence=t.redact(line.strip())[: cfg["max_evidence_chars"]],
                    explanation="A value that looks like a secret is present in the repository. Anyone with read access to the code, "
                                "its history or its forks can use it." + (" Located in a test, doc or example path: may be a placeholder." if low else ""),
                    remediation=cfg["remediation"].strip(), remediation_source="template", status="candidate",
                    produced_by=f"{ctx.name}:tool",
                )
                key = (str(rel), lineno)
                old = best.get(key)
                if old is None or (RANK[f.severity], f.confidence) > (RANK[old.severity], old.confidence):
                    best[key] = f

    findings = list(best.values())
    findings += _sensitive_files(ctx, cfg)
    return SkillResult(
        findings=findings,
        notes="Git history is not scanned by this built-in scanner.",
        stats={"files_scanned": files_scanned, "findings": len(findings), "history_scanned": False},
    )


def _sensitive_files(ctx, cfg) -> list:
    t = ctx.tools
    tracked = t.git("ls-files")
    tracked_set = set(tracked.splitlines()) if tracked is not None else None
    out = []
    for rel in t.iter_files(ignore_scan_excludes=True, exclude=["**/node_modules/**", "**/.venv/**", "**/venv/**"]):
        p = str(rel)
        for rule in cfg["sensitive_files"]:
            if not t.match_any(p, [rule["glob"]]) or t.match_any(p, rule.get("not", [])):
                continue
            if tracked_set is not None and p not in tracked_set:
                break  # present on disk but git-ignored or untracked: not committed
            conf = 0.9 if tracked_set is not None else 0.6
            out.append(Finding(
                id=make_id(ctx.name, "sensitive-file", p), axis="security", rule_id="sensitive-file", title=rule["title"],
                severity=rule["severity"], confidence=conf, basis="measured", file=p, evidence=f"file: {p}",
                explanation="This file type usually holds credentials or keys and should not be committed."
                            + ("" if tracked_set is not None else " (No git metadata: could not confirm it is tracked.)"),
                remediation=cfg["remediation"].strip(), remediation_source="template", status="candidate",
                produced_by=f"{ctx.name}:tool"))
            break
    return out
